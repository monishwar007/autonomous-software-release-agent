import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import venv
from typing import Optional, Tuple

from app.config import settings
from app.models import TestResult
from app.utils.logger import logger

_SUMMARY_TOKEN_RE = re.compile(r"\b(\d+)\s+(passed|failed|errors?|skipped|xfailed|xpassed)\b")
_SUMMARY_LINE_RE = re.compile(
    r"^\s*=*\s*(?:\d+\s+(?:passed|failed|errors?|skipped|xfailed|xpassed|warnings?|deselected)(?:,\s*)?)+\s+in\s+\d+(?:\.\d+)?s\b.*$",
    re.IGNORECASE,
)


def parse_pytest_summary(stdout: str) -> Optional[dict]:
    """Parse pytest counts strictly from pytest's own summary line (bottom-up)."""
    for line in reversed((stdout or "").splitlines()):
        if _SUMMARY_LINE_RE.match(line):
            counts = {"passed": 0, "failed": 0, "error": 0, "skipped": 0, "xfailed": 0, "xpassed": 0}
            for count_str, label in _SUMMARY_TOKEN_RE.findall(line.lower()):
                key = "error" if label.startswith("error") else label
                counts[key] += int(count_str)
            return counts
    return None


def _build_isolated_env(repo_dir: str) -> Tuple[Optional[str], Optional[str]]:
    venv_dir = tempfile.mkdtemp(prefix="release_agent_venv_")
    try:
        venv.EnvBuilder(with_pip=True).create(venv_dir)
        venv_python = os.path.join(venv_dir, "bin", "python")
        if not os.path.isfile(venv_python):
            venv_python = os.path.join(venv_dir, "Scripts", "python.exe")

        p_install = subprocess.run(
            [venv_python, "-m", "pip", "install", "--quiet", "pytest"],
            capture_output=True, text=True, timeout=120,
        )
        if p_install.returncode != 0:
            logger.warning(f"Failed to install pytest in isolated venv: {p_install.stderr[:250]}")
            shutil.rmtree(venv_dir, ignore_errors=True)
            return None, None

        req_file = os.path.join(repo_dir, "requirements.txt")
        if os.path.isfile(req_file):
            r_install = subprocess.run(
                [venv_python, "-m", "pip", "install", "--quiet", "-r", req_file],
                capture_output=True, text=True, timeout=180,
            )
            if r_install.returncode != 0:
                logger.warning(f"requirements.txt install failed: {r_install.stderr[:250]}")

        if os.path.isfile(os.path.join(repo_dir, "pyproject.toml")) or os.path.isfile(
            os.path.join(repo_dir, "setup.py")
        ):
            e_install = subprocess.run(
                [venv_python, "-m", "pip", "install", "--quiet", "-e", repo_dir],
                capture_output=True, text=True, timeout=180,
            )
            if e_install.returncode != 0:
                logger.warning(f"Editable install failed: {e_install.stderr[:250]}")

        return venv_dir, venv_python
    except Exception as exc:
        logger.warning(f"Could not build isolated venv: {exc}")
        shutil.rmtree(venv_dir, ignore_errors=True)
        return None, None


def run_tests(test_dir: str = ".") -> TestResult:
    """Run pytest cleanly against target directory without faking results on errors or timeouts."""
    venv_dir = None
    try:
        pytest_cmd = [sys.executable, "-m", "pytest"]
        if test_dir != ".":
            venv_dir, venv_python = _build_isolated_env(test_dir)
            if venv_python:
                pytest_cmd = [venv_python, "-m", "pytest"]

        result = subprocess.run(
            [*pytest_cmd, test_dir, "--maxfail=5", "--disable-warnings", "-q"],
            capture_output=True,
            text=True,
            timeout=settings.test_timeout_seconds,
        )
        raw_output = (result.stdout or "") + ("\n" + result.stderr if result.stderr else "")

        if result.returncode != 0 and "no module named pytest" in raw_output.lower():
            return TestResult(
                passed=False,
                raw_output="pytest is not installed in the active Python environment.",
                error="pytest_missing",
            )

        if result.returncode == 5 or "no tests ran" in raw_output.lower() or "collected 0 items" in raw_output.lower():
            return TestResult(
                passed=False,
                raw_output=(raw_output[:2000] or "No tests found in repository."),
                error="no_tests_collected",
            )

        if result.returncode in (2, 4):
            return TestResult(
                passed=False,
                raw_output="Tests could not be collected (import/syntax/config error):\n" + raw_output[:1800],
                error="collection_error",
            )

        counts = parse_pytest_summary(result.stdout or "")
        if counts is None:
            return TestResult(
                passed=(result.returncode == 0),
                raw_output=raw_output[:2000],
                error=None if result.returncode == 0 else "unparseable_output",
            )

        passed_count = counts["passed"] + counts["xpassed"]
        failed_count = counts["failed"] + counts["error"]
        skipped_count = counts["skipped"] + counts["xfailed"]
        total = passed_count + failed_count + skipped_count

        return TestResult(
            passed=(failed_count == 0 and result.returncode == 0),
            total_tests=total,
            passed_tests=passed_count,
            failed_tests=failed_count,
            skipped_tests=skipped_count,
            raw_output=raw_output[:2000],
        )
    except subprocess.TimeoutExpired:
        logger.error("Test execution timed out")
        return TestResult(
            passed=False,
            raw_output=f"Test execution timed out after {settings.test_timeout_seconds} seconds.",
            error="timeout",
        )
    except Exception as exc:
        logger.error(f"Test execution error: {exc}")
        return TestResult(
            passed=False,
            raw_output=f"Test execution failed: {exc}",
            error="runner_error",
        )
    finally:
        if venv_dir:
            shutil.rmtree(venv_dir, ignore_errors=True)


def get_demo_tests() -> TestResult:
    total = random.randint(15, 25)
    failed = random.randint(0, 2)
    passed = total - failed
    return TestResult(
        passed=(failed == 0),
        total_tests=total,
        passed_tests=passed,
        failed_tests=failed,
        raw_output=f"Demo mode: {passed}/{total} tests passed, {failed} failed",
    )
