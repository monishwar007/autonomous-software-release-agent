import json
import subprocess
import sys
import time
from typing import Optional

from app.config import settings
from app.models import SecuritySummary
from app.utils.logger import logger


def extract_bandit_json(stdout: str) -> Optional[dict]:
    """Decode Bandit's JSON object even if preceded by progress bars or '{...}' warnings."""
    decoder = json.JSONDecoder()
    idx = 0
    while True:
        pos = stdout.find("{", idx)
        if pos == -1:
            return None
        try:
            obj, _ = decoder.raw_decode(stdout, pos)
            if isinstance(obj, dict) and ("results" in obj or "metrics" in obj):
                return obj
        except json.JSONDecodeError:
            pass
        idx = pos + 1


def run_security_scan(target_dir: str = ".") -> SecuritySummary:
    start = time.time()
    try:
        result = subprocess.run(
            [sys.executable, "-m", "bandit", "-r", target_dir, "-f", "json"],
            capture_output=True,
            text=True,
            timeout=settings.scan_timeout_seconds,
        )

        if result.returncode != 0 and "no module named bandit" in (result.stderr or "").lower():
            return SecuritySummary(
                scanned_files=0,
                duration=round(time.time() - start, 2),
                scan_error="Bandit is not installed in the active Python environment.",
            )

        output = extract_bandit_json(result.stdout or "")
        if output is None:
            return SecuritySummary(
                scanned_files=0,
                duration=round(time.time() - start, 2),
                scan_error=f"Bandit produced unparseable output (exit code {result.returncode}).",
            )

        raw_issues = output.get("results", []) or []
        metrics = output.get("metrics", {}) or {}
        scanned_files = len([k for k in metrics.keys() if k != "_totals"]) if isinstance(metrics, dict) else 0

        counts = {"critical": 0, "high": 0, "medium": 0, "low": 0}
        parsed = []
        for issue in raw_issues:
            sev = str(issue.get("issue_severity", "")).lower()
            if sev in counts:
                counts[sev] += 1
            parsed.append({
                "issue_text": issue.get("issue_text", ""),
                "issue_severity": sev,
                "filename": issue.get("filename", ""),
                "line_number": str(issue.get("line_number", "")),
                "code": issue.get("code", ""),
                "test_id": issue.get("test_id", ""),
            })

        return SecuritySummary(
            **counts,
            issues=parsed,
            scanned_files=scanned_files or len({i.get("filename") for i in raw_issues if i.get("filename")}),
            duration=round(time.time() - start, 2),
        )
    except subprocess.TimeoutExpired:
        logger.error("Bandit scan timed out")
        return SecuritySummary(
            scanned_files=0,
            duration=round(time.time() - start, 2),
            scan_error=f"Security scan timed out after {settings.scan_timeout_seconds} seconds.",
        )
    except Exception as exc:
        logger.error(f"Bandit scan error: {exc}")
        return SecuritySummary(
            scanned_files=0,
            duration=round(time.time() - start, 2),
            scan_error=f"Security scan failed: {exc}",
        )


def get_demo_scan() -> SecuritySummary:
    return SecuritySummary(
        critical=0,
        high=1,
        medium=1,
        low=1,
        issues=[
            {
                "issue_text": "Possible hardcoded password found in configuration",
                "issue_severity": "high",
                "filename": "app/config.py",
                "line_number": "42",
                "code": "DB_PASSWORD = 'password123'",
                "test_id": "B105",
            }
        ],
        scanned_files=24,
        duration=1.4,
    )
