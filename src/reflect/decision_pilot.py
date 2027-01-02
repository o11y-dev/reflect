"""Single-use Intent pilot. Holdouts never enter the discovery packet or its ranks."""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
from time import monotonic

from pydantic import BaseModel, ConfigDict, Field, SkipValidation

from reflect import intent_analysis as ia
from reflect.decision_discovery import (
    INSTRUCTIONS,
    BoundEvent,
    Observation,
    discover,
    validate_observations,
)
from reflect.improvements.procedures import (
    SIGNAL_LIMIT,
    ProcedureEvidenceRepository,
    independent_session,
    procedure_operations,
)
from reflect.improvements.workflow_roles import WorkflowEvidenceRepository

KIND = "decision_pilot"


class Proposals(BaseModel):
    model_config = ConfigDict(extra="forbid")
    observations: list[SkipValidation[Observation]] = Field(max_length=48)


PROMPT = (
    "Analyze these eight conversations together for recurring decisions. "
    "Use zero-based conversation and event indexes within each conversation. "
    "Each row is [event, role, excerpt, session, execution]. Labels restart in each conversation. "
    "Request, choice and rationale must share a session and execution. Only a later user correction "
    "may cross executions, never sessions. Omit an observation if the required evidence is missing. "
    "Use a shared task family for comparable work. Do not use tools. "
    + INSTRUCTIONS
    + "Return JSON matching "
    + json.dumps(Proposals.model_json_schema())
)


def lineage(conn, item):
    root = independent_session(conn, item["session"])
    if (
        root
        and conn.execute(
            "SELECT 1 FROM sessions WHERE id=? AND workspace_id=?", (root, item["workspace"])
        ).fetchone()
    ):
        return root


def signatures(conn, ids, reasons=None):
    signals = WorkflowEvidenceRepository(conn).signals_for_execution_units(
        ids, limit_per_execution=SIGNAL_LIMIT + 1
    )
    candidates = ProcedureEvidenceRepository(conn).signatures(ids, signals)
    for uid in ids:
        rows = signals.get(uid, [])
        reason = ia.procedure_gap(rows, procedure_operations(rows), candidates.get(uid))
        if reason:
            candidates.pop(uid, None)
            if reasons is not None:
                reasons[uid] = reason
    return candidates


def procedure_coverage(conn, packet, bindings):
    # Only a user event still visible in the packet can anchor a proposal.
    roots = {
        item["unit"]: item["root_session"]
        for events, refs in zip(packet, bindings, strict=True)
        for event, (item, _) in zip(events, refs, strict=True)
        if event[1] == "user"
    }
    reasons = {}
    sigs = signatures(conn, sorted(roots), reasons)
    support = defaultdict(set)
    for uid, sig in sigs.items():
        support[sig].add(roots[uid])
    return {
        "max_procedure_roots": max(map(len, support.values()), default=0),
        "procedure_exclusions": dict(Counter(reasons.values())),
        "request_units": len(roots),
    }, ia.digest([sigs, reasons])


def review_family(text):
    """Classify only an explicit opening request, never actions or later turns."""
    if text.lstrip().startswith("<") or not re.search(
        r"\b(review|inspect|assess|check|evaluate|investigate)\b", text, re.I
    ):
        return None
    if re.search(r"\b(?:pcrs?|production change requests?)\b", text, re.I):
        return "pcr_review"
    if re.search(
        r"\b(?:mrs?|prs?|merge requests?|pull requests?)\b|/(?:merge_requests|pull)/\d+|[\w.-]+!\d+",
        text,
        re.I,
    ):
        return "change_review"
    return None


def history_openings(db_path, root, ids):
    """Read only opted-in first requests, without shifting past expired or truncated rows."""
    from reflect.history.store import HistoryStore

    path = HistoryStore(db_path).path
    if not path.exists():
        return None
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute(
            """SELECT s.agent,s.native_id,m.timestamp,substr(m.content,1,2000),s.revision,m.ordinal
            FROM sessions s JOIN scopes p ON p.workspace=s.workspace AND p.include_content=1
            JOIN messages m ON m.session_id=s.id AND m.edition=s.edition AND m.ordinal=(
                SELECT min(ordinal) FROM messages WHERE session_id=s.id AND edition=s.edition AND role='user')
            WHERE s.workspace=? AND s.native_id IN (SELECT value FROM json_each(?))
              AND coalesce(s.parent_id,'')='' AND s.availability='native' AND m.truncated=0
              AND min(julianday(m.timestamp),julianday(m.indexed_at)) >= julianday('now')-p.retention_days""",
            (root, json.dumps(ids)),
        )
        return {
            (agent, sid): (ts, ia.redact(text), revision, ordinal)
            for agent, sid, ts, text, revision, ordinal in rows
        }


def bind_opening(conn, group, opening):
    """Overlapping turns require a unique observed event, not just an interval match."""
    ts, text, revision, ordinal = opening
    root = group[0]["root_session"]
    units = {t["unit"]: t for t in group if t["session"] == root}
    rows = conn.execute(
        """SELECT DISTINCT u.execution_unit_id FROM execution_unit_steps u
        JOIN steps s ON s.id=u.step_id WHERE u.execution_unit_id IN (SELECT value FROM json_each(?))
        AND s.session_id=? AND s.type='conversation_event' AND julianday(s.started_at)=julianday(?) LIMIT 2""",
        (json.dumps(list(units)), root, ts),
    ).fetchall()
    if len(rows) != 1:
        return False
    units[rows[0][0]]["opening"] = [f"history:{revision}:{ordinal}", "user", text]
    return True


def sample(conn, root, period, frozen=None, *, family=None, native=False, db_path=None):
    groups = defaultdict(list)
    counts = Counter()
    captured = set()
    in_period = {t["session"] for t in ia.units(conn, root, period)} if period != "all" else None
    for t in ia.units(conn, root, "all"):
        t = dict(t, repo=t.get("decision_repo", t["repo"]))
        counts["units"] += 1
        if (
            not t["repo"]
            or not t["workspace"]
            or t.get("session_workspace", t["workspace"]) != t["workspace"]
        ):
            counts["missing_scope"] += 1
            continue
        if t.get("replay") or t.get("retry"):
            counts["replay_or_retry"] += 1
            continue
        parent = lineage(conn, t)
        if frozen is not None and parent not in frozen:
            continue
        if not parent:
            counts["unresolved"] += 1
            continue
        t = dict(t, root_session=parent)
        groups[parent].append(t)
    eligible = []
    for parent, group in sorted(groups.items()):
        if in_period is not None and not any(t["session"] in in_period for t in group):
            continue
        if len({(t["workspace"], t["repo"]) for t in group}) != 1:
            counts["mixed_scope"] += 1
            continue
        if any(
            not ia.event_time(t["started"])
            or not ia.event_time(t["ended"])
            or ia.event_time(t["ended"]) < ia.event_time(t["started"])
            for t in group
        ):
            counts["invalid_time"] += 1
            continue
        group.sort(key=lambda t: (ia.event_time(t["started"]), t["unit"]))
        if not any(t["session"] == parent for t in group):
            counts["missing_parent"] += 1
            continue
        evidence = {t["evidence"] for t in group if t["evidence"]}
        if any(not t["evidence"] for t in group) or evidence & captured:
            counts["duplicate_or_missing_revision"] += 1
            continue
        captured.update(evidence)
        eligible.append(group)
    eligible.sort(key=lambda group: (ia.event_time(group[0]["started"]), group[0]["root_session"]))
    by_scope = defaultdict(list)
    if family:
        counts["candidate_roots"] = len(eligible)
        openings = (
            history_openings(db_path, root, [g[0]["root_session"] for g in eligible])
            if native and db_path
            else None
        )
        for group in eligible:
            first = next(t for t in group if t["session"] == t["root_session"])
            if openings is not None:
                history = openings.get((first["agent"], first["session"]))
                opening = history[1] if history else ""
                if review_family(opening) == family and not bind_opening(conn, group, history):
                    counts["unbound_opening"] += 1
                    continue
            else:
                chunk = next(ia.windows(conn, first, native), [])
                opening = next((text for _, role, text in chunk if role == "user"), "")
            if not opening:
                counts["missing_opening"] += 1
            elif review_family(opening) == family:
                by_scope[first["workspace"], first["repo"]].append(group)
                counts["family_matches"] += 1
    else:
        for group in eligible:
            by_scope[group[0]["workspace"], group[0]["repo"]].append(group)
    eligible = by_scope[min(by_scope, key=lambda k: (-len(by_scope[k]), k))] if by_scope else []
    counts["eligible_roots"] = len(eligible)
    held = eligible[-4:]
    earlier = eligible[:-4]
    if earlier:
        cutoff = ia.event_time(held[0][0]["started"])
        earlier = [g for g in earlier if all(ia.event_time(t["ended"]) < cutoff for t in g)]
    counts["overlap"] = max(0, len(eligible) - len(held) - len(earlier))
    # Frozen scopes must never be refilled. The caller rejects an overlapping
    # launch, while old review records retain their original evidence.
    chosen = eligible if frozen is not None else earlier[-8:] + held
    counts["shortfall"] = 12 - len(chosen)
    return chosen, dict(counts)


def packet_for(conn, groups, native, opening=False):
    packets, bindings = [], []
    omitted = Counter()
    for group in groups:
        events, refs = [], []
        seen = set()
        bound = next((t for t in group if t.get("opening")), None)
        if bound:
            group = [bound] + [t for t in group if t is not bound]
        if not opening and len(group) > 12:
            omitted["units"] += len(group) - 12
            group = group[:6] + group[-6:]
        for item in group:
            if opening and item["session"] != item["root_session"]:
                continue
            from itertools import chain

            initial = [[item["opening"]]] if item.get("opening") else []
            for chunk in chain(initial, ia.windows(conn, item, native)):
                for ref, role, text in chunk:
                    if (
                        bound
                        and role == "user"
                        and (
                            text.startswith(
                                ("# AGENTS.md", "<environment_context>", "<subagent_notification>")
                            )
                            or (text == bound["opening"][2] and ref != bound["opening"][0])
                        )
                    ):
                        continue
                    if role == "prior request" or (item["unit"], ref, role) in seen:
                        continue
                    seen.add((item["unit"], ref, role))
                    if opening and role != "user":
                        continue
                    if len(events) >= 36:
                        # Keep both ends and prefer dialogue over a long run of tools.
                        omitted["events"] += 1
                        drop = next((j for j in range(6, 30) if events[j][1] == "tool"), 18)
                        del events[drop], refs[drop]
                    clean = ia.redact(text)
                    if ia._PRIVATE.search(clean) or str(Path.home()) in clean:
                        raise ValueError("Private content withheld")
                    if len(clean) >= 480 or len(clean) < len(text):
                        omitted["shortened"] += 1
                    events.append([len(events), role, clean])
                    refs.append((item, ref))
                    if opening:
                        break
                if opening and events:
                    break
            if opening:
                break
        if not events:
            omitted["empty_conversations"] += 1
        sessions, executions = {}, {}
        for i, event in enumerate(events):
            event[0] = i
            item = refs[i][0]
            session = sessions.setdefault(item["session"], len(sessions))
            execution = executions.setdefault(item["unit"], len(executions))
            event.extend([f"session {session}", f"execution {execution}"])
        packets.append(events)
        bindings.append(refs)
    return packets, bindings, dict(omitted)


def bind_packet(packet, bindings):
    return {
        i: [
            BoundEvent(ref, row[1], row[2], item)
            for row, (item, ref) in zip(rows, refs, strict=True)
        ]
        for i, (rows, refs) in enumerate(zip(packet, bindings, strict=True))
    }


def score(conn, proposals, packet, bindings, *, batch=None):
    if batch is None:
        batch = validate_observations(proposals.observations, bind_packet(packet, bindings))
    tasks = {}
    ids = sorted({item["unit"] for item, _, _ in batch.accepted})
    reasons = {}
    sigs = signatures(conn, ids, reasons)
    for item, family, claim in batch.accepted:
        uid = item["unit"]
        task = tasks.setdefault(
            uid,
            dict(
                item,
                family=family,
                signature=sigs.get(uid),
                procedure_gap=reasons.get(uid),
                segments=[],
            ),
        )
        if task["family"] != family:
            task["family"] = "mixed"
        task["segments"].append({"observations": [claim]})
    result = discover(list(tasks.values()), validation=batch.summary())
    coverage = result["decision_coverage"]
    coverage["proposed_units"] = coverage["examined"]
    coverage["examined"] = len(packet)
    coverage["examined_unit"] = "conversations"
    coverage["without_proposals"] = len(packet) - len(
        {o["conversation"] for _, _, o in batch.accepted}
    )
    return result


class Pilot:
    def __init__(self, store, root):
        self.store, self.root = store, root

    def _state(self, db):
        row = db.execute(
            "SELECT data FROM reports WHERE root=? AND kind=?", (self.root, KIND)
        ).fetchone()
        return json.loads(row[0]) if row else {}

    def _save(self, db, state):
        db.execute(
            "INSERT OR REPLACE INTO reports VALUES(?,?,?,?)",
            (self.root, KIND, ia.now(), json.dumps(state)),
        )

    @staticmethod
    def _launch_id(state):
        # Keep the packet identity stable for the cost ledger and saved reviews.
        # Approval also covers the procedure evidence shown to this caller.
        return ia.digest([state["preview_id"], state["procedure_seal"]])

    def _prepare(self, conn, period, policy, enabled, frozen=None, family=None, *, reviewing=False):
        groups, coverage = sample(
            conn,
            self.root,
            "all" if frozen else period,
            frozen,
            family=family,
            native=policy.native,
            db_path=self.store.db_path,
        )
        if len(groups) != 12 or (coverage["overlap"] and frozen is not None and not reviewing):
            return (
                {
                    "coverage": coverage,
                    "reason": f"Need {coverage['shortfall']} more independent conversations for a non-overlapping split.",
                },
                [],
                [],
            )
        packet, bindings, omissions = packet_for(conn, groups[:8], policy.native)
        readiness, procedure_seal = procedure_coverage(conn, packet, bindings)
        coverage.update(readiness)
        if not reviewing and (
            omissions.get("empty_conversations") or readiness["max_procedure_roots"] < 3
        ):
            reason = (
                "Some conversations have no retained evidence."
                if omissions.get("empty_conversations")
                else "No procedure is shared by three independent conversations."
            )
            return {"coverage": coverage, "reason": reason}, [], []
        # Hash omitted source rows and holdouts locally, without adding them to discovery.
        unseen = [group[6:-6] for group in groups[:8] if len(group) > 12] + groups[8:]
        revisions = [
            [ia.digest(chunk) for chunk in ia.windows(conn, item, policy.native)]
            for group in unseen
            for item in group
        ]
        revisions.extend([ia.digest(t) for t in group] for group in groups)
        if policy.native:
            for sid, item in sorted({t["session"]: t for group in groups for t in group}.items()):
                path = ia.native_path(conn, item)
                if path and path.resolve().is_relative_to(Path.home()):
                    stat = path.stat()
                    revisions.append(
                        [sid, ia.digest([str(path), stat.st_ino, stat.st_size, stat.st_mtime_ns])]
                    )
        seal = ia.digest(
            [revisions, packet, omissions, ia.source_hash(bind_packet(packet, bindings))]
        )
        token = ia.digest([self.root, period, policy.model_dump(), enabled, seal, PROMPT, family])
        return (
            {
                "family": family,
                "preview_id": token,
                "source_seal": seal,
                "procedure_seal": procedure_seal,
                "agent": policy.agent,
                "model": policy.model,
                "packet": packet,
                "instructions": PROMPT,
                "coverage": coverage,
                "omissions": omissions,
                "paused": not policy.agent or not policy.daily_budget or policy.expired(enabled),
            },
            groups,
            bindings,
        )

    def preview(self, period="all", *, family=None):
        start = monotonic()
        policy, enabled = self.store.policy(self.root)
        with ia.ReflectApplication(self.store.db_path).read() as svc:
            preview, groups, _ = self._prepare(svc.conn, period, policy, enabled, family=family)
        preview["preparation_seconds"] = round(monotonic() - start, 3)
        if not groups:
            return preview
        launch_id = self._launch_id(preview)
        with self.store.open() as db:
            db.execute("BEGIN IMMEDIATE")
            old = self._state(db)
            if old and old["stage"] != "preview":
                raise ValueError("Pilot already reserved")
            self._save(
                db,
                {
                    "stage": "preview",
                    "family": family,
                    "period": period,
                    "preview_id": preview["preview_id"],
                    "source_seal": preview.pop("source_seal"),
                    "procedure_seal": preview.pop("procedure_seal"),
                    "roots": [g[0]["root_session"] for g in groups],
                    "preparation_seconds": preview["preparation_seconds"],
                },
            )
        return dict(preview, preview_id=launch_id)

    def _check(self, conn, state, policy, enabled):
        # Older samples remain sealed. Only the latest twelve belong to this preview.
        preview, groups, bindings = self._prepare(
            conn,
            state["period"],
            policy,
            enabled,
            state["roots"][-12:],
            family=state.get("family"),
            reviewing=state["stage"] not in ("preview", "reserved"),
        )
        procedure_changed = preview.get("procedure_seal") != state.get("procedure_seal") and (
            "procedure_seal" in state or state["stage"] == "preview"
        )
        if preview.get("preview_id") != state["preview_id"] or procedure_changed:
            if state.get("source_seal") and (
                preview.get("source_seal") != state["source_seal"] or procedure_changed
            ):
                with self.store.open() as db:
                    db.execute("BEGIN IMMEDIATE")
                    old = self._state(db)
                    if old.get("preview_id") == state["preview_id"] and old["stage"] in (
                        "unaided",
                        "assisted",
                        "compare",
                        "complete",
                    ):
                        self.store.revoke_pilot(db, self.root)
            raise ValueError("Sources or permissions changed. Preview required.")
        return preview, groups, bindings

    def analyze(self, token):
        policy, enabled = self.store.policy(self.root)
        state = self.store.read(self.root, KIND)
        state.pop("updated", None)
        if (
            state.get("stage") != "preview"
            or not state.get("procedure_seal")
            or token != self._launch_id(state)
        ):
            raise ValueError("Missing or consumed preview")
        with ia.ReflectApplication(self.store.db_path).read() as svc:
            preview, _, bindings = self._check(svc.conn, state, policy, enabled)
            if preview["paused"] or preview["omissions"].get("empty_conversations"):
                raise ValueError("Paused or incomplete pilot")
        with self.store.open() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self._state(db)
            if (
                current.get("stage") != "preview"
                or current.get("preview_id") != state["preview_id"]
                or current.get("procedure_seal") != state["procedure_seal"]
            ):
                raise ValueError("Preview already consumed")
            packet_id = state["preview_id"]
            day = ia.now()[:10]
            if not self.store.authorized(db, policy, enabled) or not ia.reserve(
                db, policy, day, packet_id, pilot=True
            ):
                raise ValueError("Budget or permission unavailable")
            state.update(stage="reserved", day=day)
            self._save(db, state)
        start = monotonic()
        usage = metrics = None
        try:
            try:
                proposals, usage = ia.invoke(
                    policy, preview["packet"], prompt=PROMPT, schema=Proposals
                )
            except ia.IntentFailure:
                raise
            except (ValueError, OSError):
                raise ia.IntentFailure() from None
            events = bind_packet(preview["packet"], bindings)
            batch = validate_observations(proposals.observations, events)
            metrics = ia.attempt_metrics(self.store, policy, usage, monotonic() - start)
            state["audit"] = ia.audit_record(
                policy, proposals.observations, events, batch, packet_id, metrics
            )
            with ia.ReflectApplication(self.store.db_path).read() as latest:
                try:
                    self._check(latest.conn, state, policy, enabled)
                except (ValueError, OSError):
                    raise ia.IntentFailure(usage) from None
                result = score(latest.conn, proposals, preview["packet"], bindings, batch=batch)
            result["decision_coverage"].update(preview["coverage"])
            result["decision_coverage"]["discovery_omissions"] = preview["omissions"]
            if self.store.policy(self.root) != (policy, enabled):
                raise ia.IntentFailure(usage)
            if result["decision_suggestions"]:
                state.update(stage="unaided", result=result, review_started=ia.now())
            else:
                state.update(stage="complete", result=result, abstained=True)
        except ia.IntentFailure as exc:
            usage = exc.usage
            state.update(stage="failed")
            raise ValueError("Pilot failed. No retry.") from None
        finally:
            if state["stage"] == "reserved":
                state.update(stage="interrupted")
            if state["stage"] not in ("unaided", "complete"):
                state.pop("audit", None)
            elapsed = monotonic() - start
            metrics = metrics or ia.attempt_metrics(self.store, policy, usage, elapsed)
            state.update(
                analysis_seconds=round(elapsed, 3),
                usage=usage,
                estimated_usd=metrics["estimated_usd"],
            )
            with self.store.open() as db:
                db.execute("BEGIN IMMEDIATE")
                if state["stage"] in ("unaided", "complete") and not self.store.authorized(
                    db, policy, enabled, reservation=(day, packet_id)
                ):
                    state.update(stage="failed")
                    state.pop("audit", None)
                    state.pop("result", None)
                db.execute(
                    "UPDATE calls SET status=?,usage=? WHERE root=? AND day=? AND digest=?",
                    (
                        "complete" if state["stage"] in ("unaided", "complete") else state["stage"],
                        json.dumps(dict(metrics, kind="pilot")),
                        self.root,
                        day,
                        packet_id,
                    ),
                )
                if self._state(db).get("preview_id") == packet_id:
                    self._save(db, state)
        if state["stage"] not in ("unaided", "complete"):
            raise ValueError("Pilot failed. No retry.")
        return {
            "stage": state["stage"],
            "usage": usage,
            "analysis_seconds": state["analysis_seconds"],
            "estimated_usd": state["estimated_usd"],
        }

    def review(self, stage=None, answers=None):
        policy, enabled = self.store.policy(self.root)
        state = self.store.read(self.root, KIND)
        state.pop("updated", None)
        if state.get("stage") not in ("unaided", "assisted", "compare", "complete"):
            return {
                k: state.get(k)
                for k in (
                    "stage",
                    "usage",
                    "estimated_usd",
                    "analysis_seconds",
                    "preparation_seconds",
                )
            }
        if not policy.agent or policy.expired(enabled):
            raise ValueError("Pilot permissions expired")
        with ia.ReflectApplication(self.store.db_path).read() as svc:
            preview, groups, bindings = self._check(svc.conn, state, policy, enabled)
            if preview["coverage"]["overlap"]:
                return {
                    "stage": "inconclusive",
                    "reason": "Discovery overlapped the evaluation period.",
                }
            if stage:
                if (
                    stage != state["stage"]
                    or stage == "complete"
                    or not answers
                    or len(answers) != 4
                    or any(not a.strip() or len(a) > 2000 for a in answers)
                ):
                    raise ValueError("Lock four answers for the current stage")
                with self.store.open() as db:
                    db.execute("BEGIN IMMEDIATE")
                    old = self._state(db)
                    if (
                        not self.store.authorized(db, policy, enabled)
                        or old.get("stage") != stage
                        or old["preview_id"] != state["preview_id"]
                    ):
                        raise ValueError("Review already locked")
                    state[stage] = answers
                    state["stage"] = {
                        "unaided": "assisted",
                        "assisted": "compare",
                        "compare": "complete",
                    }[stage]
                    state["review_seconds"] = (
                        ia.event_time(ia.now()) - ia.event_time(state["review_started"])
                    ).total_seconds()
                    self._save(db, state)
            visible = {
                k: v
                for k, v in state.items()
                if k
                not in ("roots", "result", "preview_id", "audit", "source_seal", "procedure_seal")
            }
            if state.get("abstained"):
                return dict(visible, **state["result"], validation=[])
            if state["stage"] != "unaided":
                visible.update(state["result"])
                audit = state.get("audit")
                if audit and audit["validator"] != ia.decisions.VALIDATOR_VERSION:
                    if (
                        audit["source_hash"]
                        != ia.source_hash(bind_packet(preview["packet"], bindings))
                        or audit["packet_hash"] != state["preview_id"]
                    ):
                        raise ValueError("Frozen evidence changed")
                    visible["recheck"] = score(
                        svc.conn,
                        Proposals(observations=audit["proposals"]),
                        preview["packet"],
                        bindings,
                    )
            packet, _, omitted = packet_for(
                svc.conn,
                groups[8:],
                policy.native,
                opening=state["stage"] in ("unaided", "assisted"),
            )
            return dict(visible, validation=packet, omissions=omitted)
