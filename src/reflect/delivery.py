"""Read-only repository history and provider facts, distinct from captured actions."""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from reflect.application import ReflectApplication
from reflect.telemetry_facts import event_time


def git(root, *args):
    env = {
        "PATH": os.environ.get("PATH", os.defpath),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_ALLOW_PROTOCOL": "",
        "GIT_OPTIONAL_LOCKS": "0",
    }
    run = subprocess.run(
        ["git", "--no-pager", "-C", root, *args],
        env=env,
        capture_output=True,
        timeout=45,
        check=False,
    )
    if run.returncode:
        raise ValueError("Cannot read local Git history")
    return run.stdout.decode("utf8", "replace").strip()


def history(store, root, since):
    if not (Path(root) / ".git").exists() or Path(
        git(root, "rev-parse", "--show-toplevel")
    ).resolve() != Path(root):
        raise ValueError("Select a Git checkout root")
    refs = git(
        root,
        "for-each-ref",
        "--format=%(objectname) %(refname:short)",
        "refs/heads",
        "refs/remotes",
    )
    heads = {line.split(" ", 1)[0] for line in refs.splitlines()}
    if not heads:
        return []
    heads.add(git(root, "rev-parse", "HEAD"))
    if any(not re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}", h) for h in heads):
        raise ValueError("Invalid Git object")
    # A shallow checkout can deepen without changing any ref.
    shallow = git(root, "rev-parse", "--is-shallow-repository") == "true"
    with store.open() as db:
        row = db.execute(
            "SELECT cursor FROM checkpoints WHERE root=? AND source='history'", (root,)
        ).fetchone()
    previous = json.loads(row[0]) if row else {}
    cutoff = event_time(since)
    reuse = (
        not shallow
        and previous.get("heads") == sorted(heads)
        and cutoff >= event_time(previous["since"])
    )
    hashes = (
        previous["hashes"]
        if reuse
        else git(root, "rev-list", "--since-as-filter=" + since, *sorted(heads)).splitlines()
    )
    known = {}
    with store.open() as db:
        for pos in range(0, len(hashes), 500):
            batch = hashes[pos : pos + 500]
            slots = ",".join("?" for _ in batch)
            for sha, data in db.execute(
                f"SELECT sha,data FROM commits WHERE root=? AND sha IN ({slots})", (root, *batch)
            ):
                known[sha] = json.loads(data)
    missing = [h for h in hashes if h not in known]
    for pos in range(0, len(missing), 100):
        raw = git(
            root,
            "log",
            "--no-walk",
            "--no-ext-diff",
            "--no-textconv",
            "--no-renames",
            "--numstat",
            "--format=%x00%H %cI %P",
            *missing[pos : pos + 100],
        )
        with store.open() as db:
            for part in raw.split("\0")[1:]:
                header, *stats = part.strip().splitlines()
                sha, stamp, *parents = header.split()
                files = [line.split("\t", 2) for line in stats if line.count("\t") >= 2]
                data = {
                    "sha": sha,
                    "stamp": stamp,
                    "parents": parents,
                    "files": len(files),
                    "additions": sum(int(x) for x, _, _ in files if x.isdigit()),
                    "deletions": sum(int(x) for _, x, _ in files if x.isdigit()),
                }
                known[sha] = data
                db.execute(
                    "INSERT OR REPLACE INTO commits VALUES(?,?,?,?)",
                    (root, sha, stamp, json.dumps(data)),
                )
    if not reuse and not shallow:
        cursor = json.dumps({"heads": sorted(heads), "since": since, "hashes": hashes})
        with store.open() as db:
            db.execute(
                "INSERT OR REPLACE INTO checkpoints VALUES(?,?,?)", (root, "history", cursor)
            )
    for line in refs.splitlines():
        sha, branch = line.split(" ", 1)
        if sha in known:
            known[sha].setdefault("tips", []).append(branch)
    return [known[h] for h in hashes if event_time(known[h]["stamp"]) >= cutoff]


class Provider:
    def __init__(self, policy):
        self.github = policy.provider == "github"
        self.repo = policy.repository
        self.base = f"repos/{self.repo}" if self.github else "projects/" + quote(self.repo, safe="")
        self.path = self.base + ("/pulls" if self.github else "/merge_requests")

    def get(self, path):
        command = (
            ["gh", "api", "--hostname", "github.com"]
            if self.github
            else ["glab", "api", "--hostname", "gitlab.com"]
        )
        result = subprocess.run(
            [*command, path], capture_output=True, timeout=20, check=False, cwd=Path.home()
        )
        if result.returncode:
            raise ValueError("Provider read failed. Check CLI access and rate limits.")
        return json.loads(result.stdout)

    def pages(self, path):
        for page in range(1, 101):
            rows = self.get(path + ("&" if "?" in path else "?") + f"per_page=100&page={page}")
            if not isinstance(rows, list):
                raise ValueError("Incomplete provider response")
            yield from rows
            if len(rows) < 100:
                return
        raise ValueError("Provider pagination limit reached")

    def detail(self, row):
        number = int(row["number" if self.github else "iid"])
        path = f"{self.path}/{number}"
        info = self.get(path)
        if self.github:
            head = info["head"]["sha"]
            branch = info["head"]["ref"]
            author = info["user"]["login"]
            history = list(self.pages(path + "/reviews"))
            latest = {}
            for review in history:
                if review.get("user") and review["state"] in {
                    "APPROVED",
                    "CHANGES_REQUESTED",
                    "DISMISSED",
                }:
                    latest[review["user"]["login"]] = review["state"]
            approvals = sorted(k for k, v in latest.items() if v == "APPROVED")
            reviews = [
                r["user"]["login"] for r in history if r.get("user") and r["state"] != "PENDING"
            ]
            commits = [r["sha"] for r in self.pages(path + "/commits")]
            if len(commits) != info["commits"]:
                raise ValueError("Incomplete GitHub commit list")
            ci = self.get(f"{self.base}/commits/{head}/check-runs?per_page=100")
            checks = [x.get("conclusion") or x["status"] for x in ci["check_runs"]]
            if ci["total_count"] > len(checks):
                checks.append("partial")
        else:
            head = info["sha"]
            branch = info["source_branch"]
            author = info["author"]["username"]
            reviews = [r["user"]["username"] for r in self.get(path + "/approvals")["approved_by"]]
            approvals = list(reviews)
            commits = [r["id"] for r in self.pages(path + "/commits")]
            pipeline = info.get("head_pipeline") or {}
            checks = [pipeline["status"]] if head and pipeline.get("sha") == head else []
        return {
            "number": number,
            "url": info.get("web_url") or info.get("html_url"),
            "title": info["title"],
            "created": info["created_at"],
            "updated": info["updated_at"],
            "merged": info.get("merged_at"),
            "closed": info.get("closed_at"),
            "state": "merged" if info.get("merged_at") else info["state"],
            "author": author,
            "reviewers": sorted(set(reviews)),
            "approvals": approvals,
            "review_coverage": "submitted" if self.github else "approvals_only",
            "head": head,
            "branch": branch,
            "checks": checks,
            "commits": sorted(
                {
                    x
                    for x in [
                        *commits,
                        head,
                        info.get("merge_commit_sha") if info.get("merged_at") else None,
                        info.get("squash_commit_sha"),
                    ]
                    if x
                }
            ),
        }

    def sync(self, store, root, since, progress):
        key = self.path + "/"
        with store.open() as db:
            cached = {
                i: json.loads(d)
                for i, d in db.execute(
                    "SELECT identity,data FROM changes WHERE root=? AND instr(identity,?)=1",
                    (root, key),
                )
            }
        query = (
            "?state=all&sort=updated&direction=desc"
            if self.github
            else "?scope=all&state=all&order_by=updated_at&sort=desc"
        )
        result = []
        seen = set()
        for row in self.pages(self.path + query):
            if event_time(row["updated_at"]) < event_time(since):
                break
            identity = key + str(int(row["number" if self.github else "iid"]))
            if identity in seen:
                continue
            seen.add(identity)
            item = cached.get(identity)
            if (
                not item
                or row["updated_at"] != item["updated"]
                or item["state"] in ("open", "opened")
            ):
                progress(f"Reading change {len(result) + 1}")
                item = self.detail(row)
                with store.open() as db:
                    db.execute(
                        "INSERT OR REPLACE INTO changes VALUES(?,?,?,?)",
                        (root, identity, item["updated"], json.dumps(item)),
                    )
            result.append(item)
        return result


def attribute(conn, root, changes, commits, since):
    by_sha = defaultdict(set)
    by_url = {}
    local = {item["sha"]: item for item in commits}
    branches = defaultdict(list)
    for i, item in enumerate(changes):
        if item.get("branch"):
            branches[item["branch"]].append(i)
        item["hints"] = []
        for h in item["commits"]:
            by_sha[h].add(i)
        if item["url"]:
            by_url[item["url"]] = i
        item.update(links=[], tokens=0, estimated_usd=0.0, priced_calls=0, calls=0)
    assignments = defaultdict(set)
    receipts = conn.execute(
        """SELECT e.session_id,us.execution_unit_id,e.raw_json,a.name FROM workspaces w
        JOIN sessions s ON s.workspace_id=w.id JOIN evidence e ON e.session_id=s.id
        LEFT JOIN execution_unit_steps us ON us.step_id=e.step_id LEFT JOIN agents a ON a.id=s.agent_id
        WHERE w.root_path=? AND e.kind='vcs_operation' AND julianday(json_extract(e.raw_json,'$.observed_at'))>=julianday(?)""",
        (root, since),
    )
    for sid, unit, raw, agent in receipts:
        op = json.loads(raw)
        if op.get("state") != "confirmed":
            continue
        sha = (op.get("artifact_key") or "").rsplit("@", 1)[-1]
        link = {
            "session": sid,
            "unit": unit,
            "agent": agent,
            "role": op["operation"],
            "basis": "receipt",
            "confidence": "confirmed",
        }
        if op["operation"] == "commit" and sha in local:
            local[sha].setdefault("links", []).append(link)
        direct = by_url.get(op.get("artifact_url"))
        matches = (
            {direct}
            if direct is not None
            else by_sha.get(sha, set())
            if op["operation"] == "commit"
            else set()
        )
        for idx in matches:
            changes[idx]["links"].append(
                {**link, "basis": "receipt" if direct is not None else "commit"}
            )
            if unit:
                assignments[unit].add(idx)
    # Branch observations are event-local. The checkout's current branch
    # cannot establish what a historical session worked on.
    if branches:
        for sid, unit, at, agent, branch in conn.execute(
            """
            SELECT eu.session_id,eu.id,min(st.started_at),a.name,
              json_extract(st.raw_attrs_json,'$."vcs.ref.head.name"')
            FROM workspaces w JOIN execution_units eu ON eu.workspace_id=w.id
            JOIN execution_unit_steps us ON us.execution_unit_id=eu.id
            JOIN steps st ON st.id=us.step_id LEFT JOIN agents a ON a.id=eu.agent_id
            WHERE w.root_path=? AND eu.ended_at>=? AND
              json_extract(st.raw_attrs_json,'$."vcs.ref.head.name"') IS NOT NULL
            GROUP BY eu.id,5""",
            (root, since),
        ):
            if unit in assignments or not event_time(at):
                continue
            matches = [
                i
                for i in branches.get(branch, ())
                if event_time(changes[i]["created"]) <= event_time(at)
                and (
                    not changes[i].get("closed")
                    or event_time(at) <= event_time(changes[i]["closed"])
                )
            ]
            for i in matches:
                changes[i]["hints"].append(
                    {
                        "unit": unit,
                        "session": sid,
                        "agent": agent,
                        "confidence": "strongly_inferred" if len(matches) == 1 else "possible",
                        "basis": "branch_window",
                    }
                )
    unallocated = 0
    for uid, indices in assignments.items():
        calls, tokens, cost, priced = conn.execute(
            """SELECT count(*),sum(input_tokens+output_tokens),sum(estimated_cost_usd),
            count(*) filter(where estimated_cost_usd>0) FROM execution_unit_steps u JOIN llm_calls l ON l.step_id=u.step_id
            WHERE u.execution_unit_id=?""",
            (uid,),
        ).fetchone()
        if len(indices) != 1:
            unallocated += tokens or 0
            continue
        item = changes[next(iter(indices))]
        item["tokens"] += tokens or 0
        item["calls"] += calls
        item["priced_calls"] += priced
        item["estimated_usd"] += cost or 0
    return unallocated


def sync(store, project_root, period="month", progress=lambda stage: None):
    root = project_root
    since = (
        datetime.now(UTC) - timedelta(days={"day": 1, "week": 7, "month": 30, "all": 36500}[period])
    ).isoformat()
    progress("Indexing local commits")
    commits = history(store, root, since)
    from reflect.enrichment import ProjectPolicy

    try:
        policy, _ = store.policy(root)
    except ValueError:
        policy = ProjectPolicy(project_root=root)
    changes = Provider(policy).sync(store, root, since, progress) if policy.provider else []
    for item in changes:
        item.update(links=[], hints=[], tokens=0, calls=0, priced_calls=0, estimated_usd=0.0)
    app = ReflectApplication(store.db_path)
    if app.publications.current():
        with app.read() as svc:
            shared = attribute(svc.conn, root, changes, commits, since)
    else:
        shared = None
    with store.open() as db:
        for item in changes:
            for link in item["links"]:
                task = db.execute(
                    "SELECT data FROM tasks WHERE root=? AND unit=?", (root, link["unit"])
                ).fetchone()
                if task:
                    details = json.loads(task[0])
                    link["family"] = details["family"]
                    link["objective"] = next((s["objective"] for s in details["segments"]), "")
    result = {
        "since": since,
        "provider": policy.provider,
        "repository": policy.repository,
        "changes": changes,
        "commits": commits,
        "shared_tokens": shared,
        "opened": sum(event_time(i["created"]) >= event_time(since) for i in changes),
        "merged": sum(
            bool(i["merged"]) and event_time(i["merged"]) >= event_time(since) for i in changes
        ),
    }
    store.save(root, "delivery", result)
    return {"commits": len(commits), "changes": len(changes), "provider": policy.provider}
