"""Resolve Cursor's encoded project directory only when the filesystem is unique.

The source format replaces path separators and punctuation with hyphens. The
encoding is not reversible: verify real directory components and abstain when
two paths match or a bounded passive inspection cannot finish.
"""
from __future__ import annotations

import os
from pathlib import Path
from time import monotonic


def _tokens(value):
    return tuple(part for part in value.replace('.', '-').replace('_', '-').split('-') if part)


class CursorWorkspaceResolver:
    def __init__(self, *, root=Path('/'), max_entries=4096, timeout=0.05):
        self.root = Path(root)
        self.max_entries = max_entries
        self.timeout = timeout

    def resolve(self, encoded):
        tokens = tuple(part for part in encoded.split('-') if part)
        if not tokens or len(tokens) > 100 or any('/' in token or '\\' in token for token in tokens):
            return None
        deadline = monotonic() + self.timeout
        remaining, matches, queue = self.max_entries, set(), [(self.root, 0)]
        try:
            while queue:
                current, offset = queue.pop()
                if offset == len(tokens):
                    matches.add(current.resolve(strict=True))
                    if len(matches) > 1:
                        return None
                    continue
                # Avoid pseudo-filesystems and common network automount roots.
                if current in {Path('/proc'), Path('/sys'), Path('/dev'), Path('/net'), Path('/Volumes')}:
                    return None
                with os.scandir(current) as entries:
                    for entry in entries:
                        remaining -= 1
                        if remaining < 0 or monotonic() > deadline:
                            return None
                        parts = _tokens(entry.name)
                        if parts and tokens[offset:offset + len(parts)] == parts and entry.is_dir(follow_symlinks=False):
                            queue.append((Path(entry.path), offset + len(parts)))
        except (OSError, ValueError):
            return None
        return next(iter(matches)) if len(matches) == 1 else None
