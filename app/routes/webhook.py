import json
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request

from app.models import AnalysisRequest, JobStatus
from app.services import job_store
from app.services.decision_engine import get_dashboard_stats, get_decision_history
from app.utils.logger import logger
from app.utils.webhook_security import verify_github_signature

router = APIRouter()

HANDLED_EVENTS = {"push", "pull_request"}
PR_ACTIONS = {"opened", "synchronize", "reopened", "ready_for_review"}
ZERO_SHA = "0" * 40


@router.post("/github")
async def github_webhook(request: Request, background_tasks: BackgroundTasks):
    raw_body = await request.body()
    signature = request.headers.get("X-Hub-Signature-256", "")
    event = request.headers.get("X-GitHub-Event", "")

    if not verify_github_signature(raw_body, signature):
        logger.warning("Rejected webhook delivery: invalid signature")
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    try:
        payload = json.loads(raw_body) if raw_body else {}
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    if event == "ping":
        return {"status": "pong"}

    if event not in HANDLED_EVENTS:
        return {"status": "ignored", "event": event}

    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Payload must be a JSON object")

    repository = payload.get("repository") or {}
    if not isinstance(repository, dict) or not isinstance(repository.get("full_name"), str) or not repository["full_name"]:
        raise HTTPException(status_code=400, detail="Payload missing valid repository.full_name")
    repo_name = repository["full_name"]

    if event == "pull_request":
        action = payload.get("action", "")
        if action not in PR_ACTIONS:
            return {"status": "ignored", "reason": f"pull_request action '{action}'"}
        pr = payload.get("pull_request") or {}
        if not isinstance(pr, dict):
            raise HTTPException(status_code=400, detail="Invalid pull_request payload")
        pr_number = pr.get("number")
        head = pr.get("head") or {}
        branch = head.get("ref") or "main"
        commit_sha = head.get("sha")
        job = job_store.create_job(repo=repo_name, branch=branch, commit_sha=commit_sha, pr_number=pr_number)
        background_tasks.add_task(
            job_store.run_analysis_job,
            job_id=job.job_id,
            repo=repo_name,
            branch=branch,
            commit_sha=commit_sha,
            pr_number=pr_number,
            post_status=True,
        )
        return {"status": "accepted", "job_id": job.job_id, "pr_number": pr_number}

    # Handle push event
    ref = payload.get("ref") or ""
    if not isinstance(ref, str):
        raise HTTPException(status_code=400, detail="Invalid ref field")
    if ref.startswith("refs/tags/"):
        return {"status": "ignored", "reason": "tag push", "ref": ref}

    branch = ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else (ref or "main")
    head_commit = payload.get("head_commit") or {}
    if not isinstance(head_commit, dict):
        raise HTTPException(status_code=400, detail="Invalid head_commit field")
    commit_sha = payload.get("after") or head_commit.get("id")
    if commit_sha is not None and not isinstance(commit_sha, str):
        raise HTTPException(status_code=400, detail="Invalid commit SHA")

    if payload.get("deleted") is True or commit_sha == ZERO_SHA:
        return {"status": "ignored", "reason": "branch deleted", "branch": branch}

    job = job_store.create_job(repo=repo_name, branch=branch, commit_sha=commit_sha)
    background_tasks.add_task(
        job_store.run_analysis_job,
        job_id=job.job_id,
        repo=repo_name,
        branch=branch,
        commit_sha=commit_sha,
        post_status=True,
    )
    return {"status": "accepted", "job_id": job.job_id}


@router.post("/analyze")
async def trigger_analysis(request: AnalysisRequest, background_tasks: BackgroundTasks):
    repo = (request.repo_url or "").strip()
    branch = (request.branch or "main").strip() or "main"
    commit_sha = (request.commit_id or "").strip() or None
    pr_number = request.pr_number

    job = job_store.create_job(repo=repo, branch=branch, commit_sha=commit_sha, pr_number=pr_number)
    background_tasks.add_task(
        job_store.run_analysis_job,
        job_id=job.job_id,
        repo=repo,
        branch=branch,
        commit_sha=commit_sha,
        pr_number=pr_number,
        post_status=False,
    )
    return {"status": "accepted", "job_id": job.job_id}


@router.get("/analyze/{job_id}")
async def get_analysis_result(job_id: str):
    job = job_store.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    response = {
        "job_id": job.job_id,
        "status": job.status.value,
        "repo": job.repo,
        "branch": job.branch,
        "commit_sha": job.commit_sha,
        "pr_number": job.pr_number,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "completed_at": job.completed_at,
    }

    if job.status == JobStatus.COMPLETED and job.result:
        response["analysis"] = {
            "commit": job.result.commit_data.model_dump(),
            "pr_context": job.result.pr_context.model_dump() if job.result.pr_context else None,
            "tests": job.result.test_results.model_dump(),
            "security": job.result.security_results.model_dump(),
            "code_findings": [f.model_dump() for f in job.result.code_findings],
            "risk_score": job.result.risk_score,
            "decision": job.result.decision.value,
            "reasoning": job.result.ai_reasoning,
            "recommendations": job.result.recommendations,
            "timestamp": job.result.timestamp,
        }
    elif job.status == JobStatus.FAILED:
        response["error"] = job.error

    return response


@router.get("/history")
async def history():
    return {"history": get_decision_history()}


@router.get("/stats")
async def stats():
    return {"stats": get_dashboard_stats()}


@router.get("/jobs")
async def jobs():
    return {"jobs": [j.model_dump(exclude={"result"}) for j in job_store.list_jobs()]}
