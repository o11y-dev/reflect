"""Versioned action-store links for controlled trials and discovery receipts."""

from __future__ import annotations

from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from reflect.evaluation.models import AcquisitionReceipt
from reflect.store.sqlite import connect_sqlite, connect_sqlite_read_only


class EvaluationIndex:
    def __init__(self, path: Path):
        self.path = Path(path)

    def migrate(self) -> None:
        """Explicit startup/write migration also upgrades existing action stores."""
        with closing(connect_sqlite(self.path, strict_durability=True)) as conn:
            conn.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS user_state_metadata(key TEXT PRIMARY KEY,value INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS engineering_evaluations (
                    id TEXT PRIMARY KEY, root TEXT NOT NULL UNIQUE, plan_hash TEXT NOT NULL,
                    skill_id TEXT, version_id TEXT, candidate_id TEXT, catalog_root TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS engineering_pilots (
                    id TEXT PRIMARY KEY, root TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS discovery_receipts (
                    id TEXT PRIMARY KEY, record_json TEXT NOT NULL, private_directory TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS engineering_discovery_links (
                    candidate_id TEXT NOT NULL, receipt_id TEXT NOT NULL,
                    PRIMARY KEY(candidate_id,receipt_id)
                );
                CREATE TABLE IF NOT EXISTS ai_diagnostics (
                    id TEXT PRIMARY KEY, root TEXT NOT NULL UNIQUE, plan_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL, result_hash TEXT
                );
                INSERT OR IGNORE INTO user_state_metadata VALUES ('engineering_evaluation_schema',1);
                COMMIT;
            """)

    def _ready(self) -> bool:
        if not self.path.is_file():
            return False
        with closing(connect_sqlite_read_only(self.path, profile=None)) as conn:
            return (
                conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='engineering_evaluations'"
                ).fetchone()
                is not None
            )

    def register_diagnostic(self, identity: str, root: Path, plan_hash: str) -> None:
        with closing(connect_sqlite(self.path, strict_durability=True)) as conn:
            conn.execute('INSERT INTO ai_diagnostics VALUES (?,?,?,?,NULL)',
                         (identity, str(root.resolve()), plan_hash, datetime.now(UTC).isoformat()))
            conn.commit()

    def diagnostic(self, identity: str) -> tuple[Path, str, str | None]:
        with closing(connect_sqlite_read_only(self.path, profile=None)) as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='ai_diagnostics'").fetchone():
                raise KeyError('AI diagnosis not found')
            row = conn.execute('SELECT root,plan_hash,result_hash FROM ai_diagnostics WHERE id=?', (identity,)).fetchone()
            if row is None:
                raise KeyError('AI diagnosis not found')
            return Path(row[0]), row[1], row[2]

    def finish_diagnostic(self, identity: str, result_hash: str) -> None:
        with closing(connect_sqlite(self.path, strict_durability=True)) as conn:
            changed = conn.execute('UPDATE ai_diagnostics SET result_hash=? WHERE id=? AND result_hash IS NULL',
                                   (result_hash, identity)).rowcount
            if changed != 1:
                raise ValueError('Diagnostic result is missing or already immutable')
            conn.commit()

    def diagnostics(self, *, limit: int = 20) -> list[str]:
        if not 1 <= limit <= 100:
            raise ValueError('Use a bounded diagnostic page')
        if not self.path.exists():
            return []
        with closing(connect_sqlite_read_only(self.path, profile=None)) as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='ai_diagnostics'").fetchone():
                return []
            return [row[0] for row in conn.execute('SELECT id FROM ai_diagnostics ORDER BY created_at DESC,id LIMIT ?', (limit,))]

    def start_receipt(self, receipt: AcquisitionReceipt, directory: Path) -> None:
        if receipt.status != "started":
            raise ValueError("A receipt must start before its invocation")
        with closing(connect_sqlite(self.path, strict_durability=True)) as conn:
            conn.execute(
                "INSERT INTO discovery_receipts VALUES (?,?,?)",
                (receipt.id, receipt.model_dump_json(), str(directory)),
            )
            conn.commit()

    def receipt(self, receipt_id: str) -> AcquisitionReceipt:
        with closing(connect_sqlite_read_only(self.path, profile=None)) as conn:
            row = conn.execute(
                "SELECT record_json FROM discovery_receipts WHERE id=?", (receipt_id,)
            ).fetchone()
            if row is None:
                raise KeyError("Discovery receipt not found")
            return AcquisitionReceipt.model_validate_json(row[0])

    def finish_receipt(self, receipt: AcquisitionReceipt) -> None:
        if receipt.status == "started":
            raise ValueError("A finished receipt needs a terminal state")
        immutable = (
            "id",
            "kind",
            "invoked",
            "requested_model",
            "configuration_hash",
            "evidence_hash",
            "prompt_hash",
        )
        with closing(connect_sqlite(self.path, strict_durability=True)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT record_json FROM discovery_receipts WHERE id=?", (receipt.id,)
            ).fetchone()
            previous = AcquisitionReceipt.model_validate_json(row[0]) if row else None
            if previous is None or previous.status != "started":
                raise ValueError("Only a started receipt can be finished")
            if any(getattr(previous, key) != getattr(receipt, key) for key in immutable):
                raise ValueError("Receipt identity or original inputs changed")
            conn.execute(
                "UPDATE discovery_receipts SET record_json=? WHERE id=?",
                (receipt.model_dump_json(), receipt.id),
            )
            conn.commit()

    def link_discovery(self, candidate_ids: list[str], receipt_id: str) -> None:
        with closing(connect_sqlite(self.path, strict_durability=True)) as conn:
            conn.executemany(
                "INSERT OR IGNORE INTO engineering_discovery_links VALUES (?,?)",
                [(candidate, receipt_id) for candidate in candidate_ids],
            )
            conn.commit()

    def candidate_receipts(self, candidate_id: str) -> list[AcquisitionReceipt]:
        if not self._ready():
            return []
        with closing(connect_sqlite_read_only(self.path, profile=None)) as conn:
            rows = conn.execute(
                "SELECT r.record_json FROM discovery_receipts r JOIN engineering_discovery_links l ON l.receipt_id=r.id WHERE l.candidate_id=? ORDER BY r.rowid",
                (candidate_id,),
            ).fetchall()
            return [AcquisitionReceipt.model_validate_json(row[0]) for row in rows]

    def register(
        self,
        *,
        evaluation_id: str,
        root: Path,
        plan_hash: str,
        skill_id=None,
        version_id=None,
        candidate_id=None,
        catalog_root=None,
    ) -> None:
        with closing(connect_sqlite(self.path, strict_durability=True)) as conn:
            conn.execute(
                "INSERT INTO engineering_evaluations VALUES (?,?,?,?,?,?,?,?)",
                (
                    evaluation_id,
                    str(root.resolve()),
                    plan_hash,
                    skill_id,
                    version_id,
                    candidate_id,
                    str(catalog_root) if catalog_root else None,
                    datetime.now(UTC).isoformat(),
                ),
            )
            conn.commit()

    def list(self, *, skill_id=None, candidate_id=None, limit=20, offset=0) -> list[dict]:
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("Choose a bounded evaluation page")
        if not self._ready():
            return []
        with closing(connect_sqlite_read_only(self.path, profile=None)) as conn:
            cursor = conn.execute(
                "SELECT id,root,plan_hash,skill_id,version_id,candidate_id,catalog_root,created_at FROM engineering_evaluations WHERE (? IS NULL OR skill_id=?) AND (? IS NULL OR candidate_id=?) ORDER BY created_at DESC,id LIMIT ? OFFSET ?",
                (skill_id, skill_id, candidate_id, candidate_id, limit, offset),
            )
            keys = [item[0] for item in cursor.description]
            return [dict(zip(keys, row, strict=True)) for row in cursor]

    def get(self, evaluation_id: str) -> dict:
        if not self._ready():
            raise KeyError("Evaluation not found")
        with closing(connect_sqlite_read_only(self.path, profile=None)) as conn:
            cursor = conn.execute(
                "SELECT id,root,plan_hash,skill_id,version_id,candidate_id,catalog_root,created_at FROM engineering_evaluations WHERE id=?",
                (evaluation_id,),
            )
            keys = [item[0] for item in cursor.description]
            row = cursor.fetchone()
            if row is None:
                raise KeyError("Evaluation not found")
            return dict(zip(keys, row, strict=True))

    def register_pilot(self, identity: str, root: Path):
        with closing(connect_sqlite(self.path, strict_durability=True)) as conn:
            conn.execute('INSERT INTO engineering_pilots VALUES (?,?,?)',
                         (identity, str(root.resolve()), datetime.now(UTC).isoformat()))
            conn.commit()

    def pilot(self, identity: str) -> Path:
        with closing(connect_sqlite_read_only(self.path, profile=None)) as conn:
            row = conn.execute('SELECT root FROM engineering_pilots WHERE id=?', (identity,)).fetchone()
            if row is None:
                raise KeyError('Pilot not found')
            return Path(row[0])

    def pilots(self, *, limit=20, offset=0):
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError('Choose a bounded pilot page')
        if not self._ready():
            return []
        with closing(connect_sqlite_read_only(self.path, profile=None)) as conn:
            return [row[0] for row in conn.execute(
                'SELECT id FROM engineering_pilots ORDER BY created_at DESC,id LIMIT ? OFFSET ?',
                (limit, offset))]

    def mark_scoped_native(self):
        """Persist the dedicated pilot's no-global-history startup policy."""
        with closing(connect_sqlite(self.path, strict_durability=True)) as conn:
            conn.execute("INSERT OR REPLACE INTO user_state_metadata VALUES ('engineering_scoped_native',1)")
            conn.commit()

    def scoped_native(self) -> bool:
        if not self._ready():
            return False
        with closing(connect_sqlite_read_only(self.path, profile=None)) as conn:
            return conn.execute("SELECT value FROM user_state_metadata WHERE key='engineering_scoped_native'").fetchone() == (1,)
