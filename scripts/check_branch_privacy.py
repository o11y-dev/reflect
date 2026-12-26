"""Check new commit metadata and added text before publishing a branch.

Run python scripts/check_branch_privacy.py origin/main --project-identity
for branches published under the shared identity. Omit the flag for contributors.
"""

import argparse
import re
import subprocess

IDENTITY = b"ai-o11y-dev <ai@o11y.dev>"
PRIVATE = re.compile(
    rb"(?i)/(?:Users|home)/(?!Alex/Private\b|test/)[\w.-]+/|/private/var/folders/[\w-]+/"
    rb"|[a-z]:\\Users\\[\w.-]+\\|\b[\w.+-]+@(?:gmail|icloud|outlook|yahoo)\.com\b"
    rb"|\b(?:ghp_|glpat-|github_pat_|sk-proj-)[a-zA-Z0-9_-]{20,}"
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--project-identity", action="store_true")
    args = parser.parse_args()
    base = (
        subprocess.check_output(
            ["git", "rev-parse", "--verify", "--end-of-options", args.base + "^{commit}"]
        )
        .strip()
        .decode()
    )
    command = [
        "git",
        "log",
        "--no-ext-diff",
        "--no-textconv",
        "--diff-merges=first-parent",
        "--format=%x00%H%x00%an <%ae>%x00%cn <%ce>%x00%n%B",
        "-p",
        "-U0",
        base + "..HEAD",
        "--",
    ]
    findings = set()
    commit = "unknown"
    in_message = False
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        for line in process.stdout:
            if line.startswith(b"\0"):
                _, oid, author, committer, _ = line.split(b"\0")
                in_message = True
                commit = oid[:12].decode()
                if args.project_identity and (author != IDENTITY or committer != IDENTITY):
                    findings.add((commit, "unexpected project identity"))
                continue
            if line.startswith(b"diff --git "):
                in_message = False
            if (in_message or line.startswith((b"+", b"diff --git "))) and PRIVATE.search(line):
                findings.add((commit, "possible private data in message, path or added text"))
        if process.wait():
            raise SystemExit("Could not inspect Git history")
    for oid, reason in sorted(findings):
        print(oid, reason)
    return int(bool(findings))


if __name__ == "__main__":
    raise SystemExit(main())
