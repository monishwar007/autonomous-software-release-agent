import json
import sqlite3
import threading
from typing import Dict, List, Optional

from app.config import settings
from app.models import AnalysisJob, JobStatus, ReleaseAnalysis


class ReleaseStore:
    """Thread-safe SQLite store for background jobs and release decision history."""

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path or settings.database_path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    repo TEXT NOT NULL,
                    branch TEXT NOT NULL,
                    commit_sha TEXT,
                    pr_number INTEGER,
                    created_at TEXT NOT NULL,
                    started_at TEXT,
                    completed_at TEXT,
                    result_json TEXT,
                    error TEXT
                );

                CREATE TABLE IF NOT EXISTS history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    commit_id TEXT NOT NULL,
                    author TEXT NOT NULL,
                    message TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    risk_score REAL NOT NULL,
                    reasoning TEXT NOT NULL,
                    recommendations_json TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    timestamp TEXT NOT NULL
                );
                """
            )
            self._conn.commit()

    def save_job(self, job: AnalysisJob) -> None:
        result_json = job.result.model_dump_json() if job.result else None
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO jobs (
                    job_id, status, repo, branch, commit_sha, pr_number,
                    created_at, started_at, completed_at, result_json, error
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    status=excluded.status,
                    started_at=excluded.started_at,
                    completed_at=excluded.completed_at,
                    result_json=excluded.result_json,
                    error=excluded.error
                """,
                (
                    job.job_id,
                    job.status.value,
                    job.repo,
                    job.branch,
                    job.commit_sha,
                    job.pr_number,
                    job.created_at,
                    job.started_at,
                    job.completed_at,
                    result_json,
                    job.error,
                ),
            )
            self._conn.commit()

    def get_job(self, job_id: str) -> Optional[AnalysisJob]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row is None:
            return None
        return self._row_to_job(row)

    def list_jobs(self, limit: int = 50) -> List[AnalysisJob]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row_to_job(r) for r in rows]

    def _row_to_job(self, row: sqlite3.Row) -> AnalysisJob:
        result = ReleaseAnalysis.model_validate_json(row["result_json"]) if row["result_json"] else None
        return AnalysisJob(
            job_id=row["job_id"],
            status=JobStatus(row["status"]),
            repo=row["repo"],
            branch=row["branch"],
            commit_sha=row["commit_sha"],
            pr_number=row["pr_number"],
            created_at=row["created_at"],
            started_at=row["started_at"],
            completed_at=row["completed_at"],
            result=result,
            error=row["error"],
        )

    def add_history(self, entry: Dict) -> int:
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO history (
                    commit_id, author, message, decision, risk_score,
                    reasoning, recommendations_json, payload_json, timestamp
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry["commit_id"],
                    entry["author"],
                    entry["message"],
                    entry["decision"],
                    entry["risk_score"],
                    entry["reasoning"],
                    json.dumps(entry.get("recommendations", [])),
                    json.dumps(entry),
                    entry["timestamp"],
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def get_history(self, limit: int = 100) -> List[Dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, payload_json FROM history ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        results = []
        for r in rows:
            data = json.loads(r["payload_json"])
            data["id"] = r["id"]
            results.append(data)
        return results

    def get_stats(self) -> Dict:
        history = self.get_history(limit=1000)
        total = len(history)
        approved = sum(1 for d in history if d["decision"] == "approve")
        rejected = sum(1 for d in history if d["decision"] == "reject")
        held = sum(1 for d in history if d["decision"] == "hold")
        avg_risk = round(sum(d["risk_score"] for d in history) / total, 2) if total else 0.0
        return {
            "total_analyses": total,
            "approved": approved,
            "rejected": rejected,
            "held": held,
            "average_risk_score": avg_risk,
            "latest_decision": history[0] if history else None,
        }

    def clear(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM jobs")
            self._conn.execute("DELETE FROM history")
            self._conn.commit()


store = ReleaseStore()
