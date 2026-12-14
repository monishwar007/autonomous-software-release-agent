import base64
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from typing import Dict, Optional, Tuple

import requests

from app.config import settings
from app.models import CommitData, PRContext
from app.utils.logger import logger

_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_REF_RE = re.compile(r"^[A-Za-z0-9_./@+-]+$")


def normalize_repo(repo: str) -> Optional[str]:
    """Normalize a GitHub URL or 'owner/repo' string into validated 'owner/repo'."""
    if not repo or not isinstance(repo, str):
        return None
    cleaned = repo.strip()
    for prefix in ("https://github.com/", "http://github.com/", "git@github.com:"):
        if cleaned.lower().startswith(prefix):
            cleaned = cleaned[len(prefix):]
            break
    cleaned = cleaned.rstrip("/")
    if cleaned.endswith(".git"):
        cleaned = cleaned[:-4]
    if not _REPO_RE.match(cleaned) or ".." in cleaned:
        return None
    return cleaned


def validate_git_ref(ref: str) -> Optional[str]:
    """Validate branch name or commit SHA to block git option injection."""
    if not ref or not isinstance(ref, str):
        return None
    cleaned = ref.strip()
    if cleaned.startswith("-") or ".." in cleaned or not _REF_RE.match(cleaned):
        return None
    return cleaned


def _auth_headers(token: str) -> Dict[str, str]:
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"token {token}"
    return headers


def _github_get(url: str) -> dict:
    """GET GitHub API with automatic unauthenticated retry on 401/403 for public repos."""
    headers = _auth_headers(settings.github_token)
    try:
        resp = requests.get(url, headers=headers, timeout=10)
        resp.raise_for_status()
        return resp.json()
    except requests.exceptions.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else None
        if settings.github_token and status in (401, 403):
            logger.warning(f"GITHUB_TOKEN rejected ({status}) for {url}; retrying unauthenticated")
            resp = requests.get(url, headers={"Accept": "application/vnd.github+json"}, timeout=10)
            resp.raise_for_status()
            return resp.json()
        raise


def get_commit_data(repo: str = "", branch: str = "main", commit_id: str = "") -> CommitData:
    """Fetch commit metadata AND actual unified diff patches from GitHub."""
    raw_repo = repo or settings.github_repo
    if not raw_repo:
        logger.warning("No GitHub repo configured; returning demo commit")
        return get_demo_commit()

    target_repo = normalize_repo(raw_repo)
    if not target_repo:
        logger.warning(f"Invalid GitHub repository identifier: {raw_repo!r}")
        return _unreachable_commit(raw_repo)

    ref = validate_git_ref(commit_id) if commit_id else validate_git_ref(branch or "main")
    if not ref:
        logger.warning(f"Invalid git ref/branch: {(commit_id or branch)!r}")
        return _unreachable_commit(target_repo)

    try:
        data = _github_get(f"https://api.github.com/repos/{target_repo}/commits/{ref}")
        commit = data.get("commit", {})
        files = data.get("files", []) or []
        patches = {f.get("filename", ""): f.get("patch", "") for f in files if f.get("filename") and f.get("patch")}
        return CommitData(
            commit_id=data.get("sha", "")[:8],
            author=(commit.get("author") or {}).get("name", "Unknown"),
            message=commit.get("message", ""),
            timestamp=(commit.get("author") or {}).get("date", ""),
            files_changed=[f.get("filename", "") for f in files if f.get("filename")],
            additions=sum(int(f.get("additions", 0) or 0) for f in files),
            deletions=sum(int(f.get("deletions", 0) or 0) for f in files),
            patches=patches,
        )
    except Exception as exc:
        logger.error(f"GitHub commit fetch error for {target_repo}@{ref}: {exc}")
        return _unreachable_commit(target_repo)


def get_pr_data(repo: str, pr_number: int) -> Tuple[Optional[CommitData], Optional[PRContext]]:
    """Fetch Pull Request metadata, actual file patches, draft status, and live CI check runs."""
    target_repo = normalize_repo(repo)
    if not target_repo or pr_number <= 0:
        return None, None

    try:
        pr = _github_get(f"https://api.github.com/repos/{target_repo}/pulls/{pr_number}")
        files = _github_get(f"https://api.github.com/repos/{target_repo}/pulls/{pr_number}/files")
        head_sha = ((pr.get("head") or {}).get("sha") or "").strip()

        ci_status = ""
        ci_failed = 0
        ci_pending = 0
        if head_sha:
            try:
                checks = _github_get(f"https://api.github.com/repos/{target_repo}/commits/{head_sha}/check-runs")
                runs = checks.get("check_runs", []) or []
                for run in runs:
                    if run.get("status") != "completed":
                        ci_pending += 1
                    elif run.get("conclusion") not in ("success", "skipped", "neutral"):
                        ci_failed += 1
                if ci_failed > 0:
                    ci_status = "failing"
                elif ci_pending > 0:
                    ci_status = "pending"
                elif runs:
                    ci_status = "passing"
            except Exception as exc:
                logger.warning(f"Could not fetch check-runs for {target_repo}#{pr_number}: {exc}")

        patches = {f.get("filename", ""): f.get("patch", "") for f in files if f.get("filename") and f.get("patch")}
        commit_data = CommitData(
            commit_id=head_sha[:8] if head_sha else f"pr-{pr_number}",
            author=((pr.get("user") or {}).get("login") or "Unknown"),
            message=pr.get("title", ""),
            timestamp=pr.get("updated_at") or pr.get("created_at") or datetime.now(timezone.utc).isoformat(),
            files_changed=[f.get("filename", "") for f in files if f.get("filename")],
            additions=sum(int(f.get("additions", 0) or 0) for f in files),
            deletions=sum(int(f.get("deletions", 0) or 0) for f in files),
            patches=patches,
        )
        pr_ctx = PRContext(
            pr_number=pr_number,
            title=pr.get("title", ""),
            is_draft=bool(pr.get("draft", False)),
            state=pr.get("state", ""),
            ci_status=ci_status,
            ci_failed_count=ci_failed,
            ci_pending_count=ci_pending,
        )
        return commit_data, pr_ctx
    except Exception as exc:
        logger.error(f"GitHub PR fetch error for {target_repo}#{pr_number}: {exc}")
        return None, None


def clone_repository(repo: str, branch: str = "main", commit_id: str = "") -> Optional[str]:
    """Shallow-clone a validated repo without ever placing credentials in the URL."""
    target_repo = normalize_repo(repo)
    if not target_repo:
        logger.warning(f"Refusing to clone invalid repository: {repo!r}")
        return None

    safe_branch = validate_git_ref(branch or "main")
    if not safe_branch:
        logger.warning(f"Refusing to clone invalid branch: {branch!r}")
        return None

    safe_commit = validate_git_ref(commit_id) if commit_id else None
    if commit_id and not safe_commit:
        logger.warning(f"Refusing to clone invalid commit SHA: {commit_id!r}")
        return None

    if shutil.which("git") is None:
        logger.warning("git executable not found")
        return None

    repo_url = f"https://github.com/{target_repo}.git"
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}

    attempts = []
    if settings.github_token:
        basic = base64.b64encode(f"x-access-token:{settings.github_token}".encode("utf-8")).decode("ascii")
        attempts.append(["-c", f"http.extraHeader=AUTHORIZATION: basic {basic}"])
    attempts.append([])

    for extra_args in attempts:
        tmp_dir = tempfile.mkdtemp(prefix="release_agent_")
        try:
            cmd = ["git", *extra_args, "clone", "--depth", "1", "--branch", safe_branch, "--", repo_url, tmp_dir]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=60, env=env)
            if result.returncode == 0:
                if safe_commit:
                    fetch_cmd = ["git", *extra_args, "-C", tmp_dir, "fetch", "--depth", "1", "origin", safe_commit]
                    fetch = subprocess.run(fetch_cmd, capture_output=True, text=True, timeout=60, env=env)
                    if fetch.returncode == 0:
                        subprocess.run(
                            ["git", "-C", tmp_dir, "checkout", "--quiet", "FETCH_HEAD"],
                            capture_output=True, text=True, timeout=30, env=env,
                        )
                logger.info(f"Cloned {target_repo}@{safe_commit or safe_branch}")
                return tmp_dir

            logger.warning(f"git clone failed for {target_repo}@{safe_branch}: {result.stderr.strip()[:300]}")
            shutil.rmtree(tmp_dir, ignore_errors=True)
        except subprocess.TimeoutExpired:
            logger.error(f"git clone timed out for {target_repo}")
            shutil.rmtree(tmp_dir, ignore_errors=True)
            break
        except Exception as exc:
            logger.error(f"git clone error for {target_repo}: {exc}")
            shutil.rmtree(tmp_dir, ignore_errors=True)
            break

    return None


def cleanup_repository(path: Optional[str]) -> None:
    if not path or not os.path.isdir(path):
        return
    real_tmp = os.path.realpath(tempfile.gettempdir())
    real_path = os.path.realpath(path)
    if real_path.startswith(real_tmp + os.sep):
        shutil.rmtree(real_path, ignore_errors=True)


def post_commit_status(
    repo: str,
    sha: str,
    state: str,
    description: str = "",
    context: str = "release-agent/analysis",
) -> bool:
    if not settings.github_token:
        logger.warning(f"No GITHUB_TOKEN configured; skipping status post for {repo}@{sha}")
        return False

    target_repo = normalize_repo(repo)
    safe_sha = validate_git_ref(sha)
    if not target_repo or not safe_sha:
        logger.warning("Invalid repo or SHA for commit status; skipping")
        return False

    try:
        resp = requests.post(
            f"https://api.github.com/repos/{target_repo}/statuses/{safe_sha}",
            headers=_auth_headers(settings.github_token),
            json={"state": state, "description": description[:140], "context": context},
            timeout=10,
        )
        resp.raise_for_status()
        logger.info(f"Posted status '{state}' to {target_repo}@{safe_sha[:8]}")
        return True
    except Exception as exc:
        logger.error(f"Failed to post commit status to {target_repo}@{safe_sha[:8]}: {exc}")
        return False


def get_demo_commit() -> CommitData:
    return CommitData(
        commit_id="a1b2c3d4",
        author="DevOps Agent",
        message="feat: update authentication module with new security patches",
        timestamp=datetime.now(timezone.utc).isoformat(),
        files_changed=[
            "src/auth/login.py",
            "src/auth/middleware.py",
            "src/utils/validators.py",
            "tests/test_auth.py",
        ],
        additions=142,
        deletions=38,
        patches={
            "src/auth/login.py": "@@ -10,2 +10,3 @@\n def verify_token(tok):\n+    return hmac.compare_digest(tok, expected)\n",
        },
    )


def _unreachable_commit(target_repo: str) -> CommitData:
    return CommitData(
        commit_id="unknown",
        author="unknown",
        message=f"Could not fetch commit data for '{target_repo}'.",
        timestamp=datetime.now(timezone.utc).isoformat(),
        files_changed=[],
        additions=0,
        deletions=0,
        patches={},
    )
