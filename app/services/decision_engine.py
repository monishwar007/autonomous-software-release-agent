from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from app.config import settings
from app.models import (
    CodeReviewFinding,
    CommitData,
    PRContext,
    ReleaseAnalysis,
    ReleaseDecision,
    SecuritySummary,
    TestResult,
)
from app.services.ai_service import evaluate_release
from app.services.github_service import (
    cleanup_repository,
    clone_repository,
    get_commit_data,
    get_pr_data,
)
from app.services.security_service import get_demo_scan, run_security_scan
from app.services.static_code_analyzer import analyze_patches, analyze_python_tree
from app.services.test_service import get_demo_tests, run_tests
from app.storage import store
from app.utils.logger import logger


def _add_unique(items: List[str], item: str) -> None:
    if item and item not in items:
        items.append(item)


def _apply_hard_gates(
    decision_str: str,
    risk_score: float,
    reasoning: str,
    recommendations: List[str],
    test_results: TestResult,
    security_results: SecuritySummary,
    code_findings: List[CodeReviewFinding],
    pr_context: Optional[PRContext] = None,
) -> Tuple[str, float, str, List[str]]:
    """Deterministic post-LLM hard gates enforced on every evaluation path.

    Prevents the LLM from approving past hard safety boundaries:
    - Critical security findings or critical static AST/diff bugs force reject (risk >= 0.7).
    - Zero tests, failing tests, runner failures, security scan errors, Draft PRs, or
      pending/failing CI checks force at least hold (risk >= 0.4).
    - Stricter verdicts (e.g., an LLM reject) are never softened.
    """
    decision_str = (decision_str or "hold").strip().lower()
    if decision_str not in {"approve", "hold", "reject"}:
        decision_str = "hold"

    risk_score = max(0.0, min(1.0, float(risk_score)))
    recommendations = list(recommendations or [])
    gate_notes: List[str] = []

    crit_bugs = sum(1 for f in (code_findings or []) if f.severity == "critical")

    # 1. Hard REJECT gates
    if security_results.critical > 0:
        if decision_str != "reject":
            gate_notes.append(
                f"Hard gate: {security_results.critical} critical security issue(s) force reject, "
                "overriding the model decision."
            )
        decision_str = "reject"
        risk_score = max(risk_score, 0.7)
        _add_unique(recommendations, "Fix all critical security vulnerabilities immediately")

    if crit_bugs > 0:
        if decision_str != "reject":
            gate_notes.append(
                f"Hard gate: {crit_bugs} critical static/AST code bug(s) force reject, "
                "overriding the model decision."
            )
        decision_str = "reject"
        risk_score = max(risk_score, 0.7)
        _add_unique(recommendations, f"Fix {crit_bugs} critical syntax/code bug(s) found by static analysis")

    # 2. Hard HOLD gates (never soften an existing reject)
    hold_triggered = False

    if test_results.total_tests == 0 or test_results.failed_tests > 0 or not test_results.passed:
        hold_triggered = True
        if decision_str == "approve":
            if test_results.total_tests == 0:
                gate_notes.append(
                    "Hard gate: no tests were executed, so the release is held instead of approved."
                )
                _add_unique(
                    recommendations,
                    "No tests were executed for this release -- add or fix test execution before releasing",
                )
            elif test_results.failed_tests > 0:
                gate_notes.append(
                    f"Hard gate: {test_results.failed_tests} failing test(s) mean the release is held instead of approved."
                )
                _add_unique(
                    recommendations,
                    f"Fix {test_results.failed_tests} failing test(s) before release",
                )
            else:
                gate_notes.append(
                    "Hard gate: test suite did not pass (runner error or incomplete run), "
                    "so the release is held instead of approved."
                )
                _add_unique(
                    recommendations,
                    "Investigate and fix the test runner failure before release",
                )
            decision_str = "hold"

    if security_results.scan_error:
        hold_triggered = True
        if decision_str == "approve":
            gate_notes.append(
                f"Hard gate: security scan failed ({security_results.scan_error}), "
                "so the release is held instead of approved."
            )
            decision_str = "hold"
        _add_unique(recommendations, f"Resolve security scan failure: {security_results.scan_error}")

    if pr_context is not None:
        if pr_context.is_draft:
            hold_triggered = True
            if decision_str == "approve":
                gate_notes.append(
                    "Hard gate: PR is still marked as Draft, so the release is held instead of approved."
                )
                decision_str = "hold"
            _add_unique(recommendations, "PR is still marked as Draft -- mark ready for review before releasing")

        if pr_context.ci_status in ("pending", "failing"):
            hold_triggered = True
            if decision_str == "approve":
                gate_notes.append(
                    f"Hard gate: GitHub CI status is {pr_context.ci_status}, "
                    "so the release is held instead of approved."
                )
                decision_str = "hold"
            if pr_context.ci_status == "pending":
                _add_unique(
                    recommendations,
                    f"Wait for {pr_context.ci_pending_count or 1} pending CI check(s) to finish",
                )
            else:
                _add_unique(
                    recommendations,
                    f"Fix {pr_context.ci_failed_count or 1} failing GitHub CI check(s)",
                )

    if hold_triggered and decision_str == "hold":
        risk_score = max(risk_score, 0.4)

    if gate_notes:
        reasoning = (reasoning.rstrip() + " " if reasoning else "") + " ".join(gate_notes)

    return decision_str, round(risk_score, 2), reasoning, recommendations


def analyze_release(
    repo: str = "",
    commit_id: str = "",
    branch: str = "main",
    pr_number: Optional[int] = None,
) -> ReleaseAnalysis:
    """Run full v3.0 release analysis pipeline (commit/PR diff + AST + pytest + Bandit + AI + hard gates)."""
    target_repo = (repo or settings.github_repo).strip()
    pr_context: Optional[PRContext] = None
    commit_data: Optional[CommitData] = None

    if target_repo and pr_number:
        commit_data, pr_context = get_pr_data(target_repo, pr_number)

    if commit_data is None:
        commit_data = get_commit_data(repo=target_repo, branch=branch, commit_id=commit_id)

    clone_path = clone_repository(target_repo, branch=branch, commit_id=commit_id) if target_repo else None
    code_findings = analyze_patches(commit_data.patches, commit_data.files_changed)

    try:
        if clone_path:
            code_findings.extend(analyze_python_tree(clone_path))
            test_results = run_tests(clone_path)
            security_results = run_security_scan(clone_path)
        elif not target_repo:
            logger.warning("Running in demo mode (no repository configured)")
            test_results = get_demo_tests()
            security_results = get_demo_scan()
        else:
            logger.error(f"Could not clone requested repo '{target_repo}@{commit_id or branch}'")
            test_results = TestResult(
                passed=False,
                total_tests=0,
                raw_output=f"Could not clone repository '{target_repo}' (branch '{branch}').",
                error="clone_failed",
            )
            security_results = SecuritySummary(
                scanned_files=0,
                duration=0.0,
                scan_error=f"Could not clone repository '{target_repo}' for security scanning.",
            )
    finally:
        cleanup_repository(clone_path)

    verdict = evaluate_release(
        commit_data=commit_data.model_dump(),
        test_results=test_results.model_dump(),
        security_results=security_results.model_dump(),
        code_findings=[f.model_dump() for f in code_findings],
        pr_context=pr_context.model_dump() if pr_context else None,
    )

    # Post-LLM deterministic hard gates: the model cannot override critical
    # security/AST issues, zero/failing tests, scan errors, Draft PRs, or CI failures.
    decision_str, risk_score, reasoning, recommendations = _apply_hard_gates(
        verdict["decision"],
        verdict["risk_score"],
        verdict["reasoning"],
        verdict["recommendations"],
        test_results,
        security_results,
        code_findings,
        pr_context,
    )

    decision_map = {
        "approve": ReleaseDecision.APPROVE,
        "hold": ReleaseDecision.HOLD,
        "reject": ReleaseDecision.REJECT,
    }
    decision = decision_map.get(decision_str, ReleaseDecision.HOLD)
    now = datetime.now(timezone.utc).isoformat()

    analysis = ReleaseAnalysis(
        commit_data=commit_data,
        pr_context=pr_context,
        test_results=test_results,
        security_results=security_results,
        code_findings=code_findings,
        risk_score=risk_score,
        decision=decision,
        ai_reasoning=reasoning,
        recommendations=recommendations,
        timestamp=now,
    )

    store.add_history({
        "commit_id": commit_data.commit_id,
        "author": commit_data.author,
        "message": commit_data.message,
        "decision": decision.value,
        "risk_score": analysis.risk_score,
        "reasoning": analysis.ai_reasoning,
        "recommendations": analysis.recommendations,
        "test_passed": test_results.passed,
        "total_tests": test_results.total_tests,
        "passed_tests": test_results.passed_tests,
        "failed_tests": test_results.failed_tests,
        "security_critical": security_results.critical,
        "security_high": security_results.high,
        "security_medium": security_results.medium,
        "security_low": security_results.low,
        "scan_error": security_results.scan_error,
        "code_findings_count": len(code_findings),
        "pr_number": pr_context.pr_number if pr_context else None,
        "additions": commit_data.additions,
        "deletions": commit_data.deletions,
        "files_changed": commit_data.files_changed,
        "timestamp": now,
    })

    logger.info(f"Release decision for {target_repo or 'demo'}: {decision.value} (risk={analysis.risk_score})")
    return analysis


def get_decision_history() -> List[Dict]:
    return store.get_history()


def get_dashboard_stats() -> Dict:
    return store.get_stats()
