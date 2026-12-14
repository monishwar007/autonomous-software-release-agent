import uuid
from datetime import datetime, timezone
from typing import List, Optional

from app.models import AnalysisJob, JobStatus
from app.services.decision_engine import analyze_release
from app.services.github_service import post_commit_status
from app.storage import store
from app.utils.logger import logger

DECISION_TO_GITHUB_STATE = {
    "approve": "success",
    "hold": "failure",
    "reject": "failure",
}


def create_job(
    repo: str,
    branch: str,
    commit_sha: Optional[str] = None,
    pr_number: Optional[int] = None,
) -> AnalysisJob:
    job = AnalysisJob(
        job_id=str(uuid.uuid4()),
        status=JobStatus.PENDING,
        repo=repo,
        branch=branch,
        commit_sha=commit_sha,
        pr_number=pr_number,
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    store.save_job(job)
    return job


def get_job(job_id: str) -> Optional[AnalysisJob]:
    return store.get_job(job_id)


def list_jobs() -> List[AnalysisJob]:
    return store.list_jobs()


def run_analysis_job(
    job_id: str,
    repo: str,
    branch: str,
    commit_sha: Optional[str] = None,
    pr_number: Optional[int] = None,
    post_status: bool = False,
) -> None:
    job = store.get_job(job_id)
    if job is None:
        logger.error(f"Job {job_id} not found")
        return

    job.status = JobStatus.RUNNING
    job.started_at = datetime.now(timezone.utc).isoformat()
    store.save_job(job)

    try:
        analysis = analyze_release(
            repo=repo,
            commit_id=commit_sha or "",
            branch=branch,
            pr_number=pr_number,
        )
        job.status = JobStatus.COMPLETED
        job.completed_at = datetime.now(timezone.utc).isoformat()
        job.result = analysis
        store.save_job(job)

        if post_status and commit_sha and repo:
            state = DECISION_TO_GITHUB_STATE.get(analysis.decision.value, "failure")
            desc = f"{analysis.decision.value.upper()} - risk {analysis.risk_score:.2f}"
            post_commit_status(repo=repo, sha=commit_sha, state=state, description=desc)
    except Exception as exc:
        logger.error(f"Job {job_id} failed: {exc}")
        job.status = JobStatus.FAILED
        job.completed_at = datetime.now(timezone.utc).isoformat()
        job.error = str(exc)
        store.save_job(job)

        if post_status and commit_sha and repo:
            post_commit_status(
                repo=repo,
                sha=commit_sha,
                state="error",
                description=f"Release agent error: {exc}",
            )
