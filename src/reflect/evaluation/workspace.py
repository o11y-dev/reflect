"""Reset one owned task snapshot without exposing reference history or user files."""

from __future__ import annotations

import io
import json
import os
import posixpath
import shutil
import subprocess
import tarfile
from contextlib import suppress
from pathlib import Path

from reflect.evaluation.models import RepositorySpec, Scenario, relative_path


class RepositoryWorkspace:
    def __init__(self, spec: RepositorySpec):
        self.spec = spec
        self.source = Path(spec.source_root).expanduser().resolve()
        raw = Path(spec.project_root).expanduser().absolute()
        if raw.is_symlink():
            raise ValueError("The isolated project root cannot be a symbolic link")
        self.root = raw.parent.resolve() / raw.name
        self.marker = self.root.with_name(
            f".{self.root.name}.reflect-evaluation-{spec.owner_id}.json"
        )
        self._archive: bytes | None = None

    def prepare(self, case: Scenario) -> Path:
        if (
            self.root.is_symlink()
            or self.root == self.source
            or self.root.is_relative_to(self.source)
            or self.source.is_relative_to(self.root)
        ):
            raise ValueError("Choose an isolated owned checkout outside the source project")
        identity = {
            "owner": self.spec.owner_id,
            "source": str(self.source),
            "revision": self.spec.revision,
            "root": str(self.root),
        }
        marker_exists = self.marker.exists() or self.marker.is_symlink()
        marker_conflict = marker_exists and (
            self.marker.is_symlink()
            or not self.marker.is_file()
            or json.loads(self.marker.read_text()) != identity
        )
        if marker_conflict or (self.root.exists() and not marker_exists):
            raise ValueError("Refusing to reset a checkout not owned by this evaluation")
        self.root.mkdir(parents=True, exist_ok=marker_exists)
        if not marker_exists:
            try:
                descriptor = os.open(self.marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError as exc:
                with suppress(OSError):
                    self.root.rmdir()
                raise ValueError("Refusing to replace an existing evaluation marker") from exc
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(identity, stream)
        for path in self.root.iterdir():
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
        if self._archive is None:
            self._archive = subprocess.run(
                ["git", "-C", str(self.source), "archive", "--format=tar", self.spec.revision],
                capture_output=True,
                check=True,
            ).stdout
        with tarfile.open(fileobj=io.BytesIO(self._archive)) as archive:
            entries, total = 0, 0
            members = {member.name.removesuffix("/"): member for member in archive.getmembers()}
            aliases = []
            for member in members.values():
                name = relative_path(member.name.removesuffix("/"))
                entries += 1
                total += member.size
                if (
                    entries > 25000
                    or member.size > 32 * 1024 * 1024
                    or total > 512 * 1024 * 1024
                    or not (member.isdir() or member.isfile() or member.issym())
                ):
                    raise ValueError("The repository archive exceeds safe regular-file bounds")
                path = self.root / name
                if member.issym():
                    aliases.append(member)
                    continue
                if member.isdir():
                    path.mkdir(parents=True, exist_ok=True)
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with archive.extractfile(member) as stream:
                        path.write_bytes(stream.read())
                    path.chmod(member.mode & 0o777)
            for alias in aliases:
                target = alias
                seen = set()
                while target.issym():
                    if target.name in seen or target.linkname.startswith("/"):
                        raise ValueError("Repository alias escapes or cycles")
                    seen.add(target.name)
                    name = relative_path(
                        posixpath.normpath(
                            posixpath.join(posixpath.dirname(target.name), target.linkname)
                        )
                    )
                    target = members.get(name)
                    if target is None:
                        raise ValueError("Repository alias target is outside the recorded tree")
                if not target.isfile():
                    raise ValueError("Only aliases to regular internal files are supported")
                total += target.size
                if total > 512 * 1024 * 1024:
                    raise ValueError("Materialized repository aliases exceed the size bound")
                path = self.root / relative_path(alias.name)
                path.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(target) as stream:
                    path.write_bytes(stream.read())
                path.chmod(target.mode & 0o777)
        for name, text in case.files.items():
            path = self.root / name
            if path.is_symlink() or not path.resolve().is_relative_to(self.root):
                raise ValueError("Scenario overlay escapes the owned checkout")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        # Commit only the task inputs. Source/reference commits and remotes are absent.
        env = {
            **os.environ,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z",
            "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z",
        }

        def git(*args):
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(self.root),
                    "-c",
                    "user.name=Reflect evaluation",
                    "-c",
                    "user.email=local@invalid",
                    "-c",
                    "core.hooksPath=/dev/null",
                    *args,
                ],
                env=env,
                check=True,
                capture_output=True,
            )

        git("init")
        git("add", "--all")
        git("commit", "--no-gpg-sign", "--allow-empty", "-m", "Evaluation task inputs")
        return self.root

    def inspect(self):
        from reflect.evaluation.runner import _snapshot

        return _snapshot(self.root, repository=True)
