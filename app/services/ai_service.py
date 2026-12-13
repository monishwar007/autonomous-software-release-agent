import json
import re
from app.utils.logger import logger
from app.config import GROQ_API_KEY, GROQ_MODEL

try:
    from groq import Groq
    HAS_GROQ = True
except ImportError:
    HAS_GROQ = False


def get_ai_evaluation(commit_data: dict, test_results: dict, security_results: dict) -> str:
    """Use Groq LLM to evaluate release readiness."""
    if not HAS_GROQ or not GROQ_API_KEY:
        logger.warning("Groq not available, using rule-based evaluation")
        return _rule_based_evaluation(commit_data, test_results, security_results)

    try:
        client = Groq(api_key=GROQ_API_KEY)

        # Commit author/message are untrusted input and are deliberately
        # not interpolated into the prompt: a crafted commit message must
        # not be able to instruct the deciding model. Counts and scan
        # results carry the signal; the rule-based path still scores
        # message risk keywords deterministically.
        prompt = f"""Analyze the following release data and provide a release readiness assessment.

Commit Data:
- Files Changed: {len(commit_data.get('files_changed', []))}
- Lines Added: {commit_data.get('additions', 0)}
- Lines Deleted: {commit_data.get('deletions', 0)}

Test Results:
- All Passed: {test_results.get('passed', False)}
- Total Tests: {test_results.get('total_tests', 0)}
- Passed: {test_results.get('passed_tests', 0)}
- Failed: {test_results.get('failed_tests', 0)}

Security Scan:
- Critical Issues: {security_results.get('critical', 0)}
- High Issues: {security_results.get('high', 0)}
- Medium Issues: {security_results.get('medium', 0)}
- Low Issues: {security_results.get('low', 0)}

Respond with a JSON object with exactly these fields:
- "decision": one of "approve", "reject", or "hold"
- "risk_score": a number from 0.0 to 1.0
- "reasoning": a detailed explanation string
- "recommendations": an array of action item strings
"""

        response = client.chat.completions.create(
            model=GROQ_MODEL,
            messages=[
                {"role": "system", "content": "You are a DevOps release assessment AI."},
                {"role": "user", "content": prompt},
            ],
            temperature=0,
            max_tokens=1024,
        )

        content = response.choices[0].message.content
        if not content:
            logger.warning("Empty response from AI")
            return _rule_based_evaluation(commit_data, test_results, security_results)
            
        raw = content.strip()

        # Strip markdown code fences if present
        if raw.startswith("```"):
            lines = raw.split("\n")
            lines = [l for l in lines if not l.strip().startswith("```")]
            raw = "\n".join(lines).strip()

        # Validate it's valid JSON
        json.loads(raw)
        logger.info(f"Groq AI evaluation successful using {GROQ_MODEL}")
        return raw

    except Exception as e:
        logger.error(f"Groq API error: {e}")
        return _rule_based_evaluation(commit_data, test_results, security_results)


def _rule_based_evaluation(commit_data: dict, test_results: dict, security_results: dict) -> str:
    """Fallback rule-based evaluation when AI is unavailable."""
    risk_score = 0.0

    # Test results: a release with no tests at all is unknown risk and must
    # never be rubber-stamped as safe -- treat it like a test failure
    # (at minimum a hold) rather than scoring 0.0 -> approve.
    passed = test_results.get("passed", False)
    failed_tests = test_results.get("failed_tests", 0)
    total_tests = test_results.get("total_tests", 0)
    if total_tests == 0:
        risk_score += 0.4
    else:
        if not passed:
            risk_score += 0.4
        # 100% failure must be able to reach reject on its own:
        # 0.4 (flat) + 1.0 (ratio) * 0.3 = 0.7 -> reject threshold.
        risk_score += (failed_tests / total_tests) * 0.3

    # Security issues increase risk (lows count too -- previously ignored,
    # so 50 low findings scored 0.0 and approved).
    critical = security_results.get("critical", 0)
    high = security_results.get("high", 0)
    medium = security_results.get("medium", 0)
    low = security_results.get("low", 0)

    risk_score += critical * 0.15
    risk_score += high * 0.08
    risk_score += medium * 0.03
    risk_score += low * 0.01

    # Change size: file count AND diff churn (additions+deletions). The old
    # code only looked at file count, so a 100k-line single-file diff
    # scored 0.0.
    files_changed = commit_data.get("files_changed", [])
    n_files = len(files_changed)
    if n_files > 10:
        risk_score += 0.1
    elif n_files > 5:
        risk_score += 0.05

    churn = (commit_data.get("additions") or 0) + (commit_data.get("deletions") or 0)
    if churn > 1000:
        risk_score += 0.1
    elif churn > 100:
        risk_score += 0.05

    # Sensitive modules: token-based matching, at most one hit per file.
    # The old substring check double-counted ("auth_security.py" -> +0.10)
    # and false-positived ("author.py" contains "auth" -> +0.05).
    sensitive_modules = {"auth", "payment", "security", "database", "migration"}
    for f in files_changed:
        if not isinstance(f, str):
            continue
        hit = False
        for part in f.lower().replace("\\", "/").split("/"):
            stem = part.rsplit(".", 1)[0]
            if set(re.split(r"[_\-\.]", stem)) & sensitive_modules:
                hit = True
                break
        if hit:
            risk_score += 0.05

    # Commit-message risk keywords (previously a dead input even though the
    # LLM prompt advertises the message as an input).
    message = (commit_data.get("message") or "").lower()
    risk_keywords = (
        "hotfix", "urgent", "breaking", "cve", "vulnerability",
        "security fix", "rollback", "revert",
    )
    if any(kw in message for kw in risk_keywords):
        risk_score += 0.05

    # Round BEFORE deciding: the stored score and the decision are derived
    # from the same value, so the dashboard can never show a risk bucket
    # that contradicts the recorded verdict (previously raw 0.395 ->
    # "approve" was stored as 0.4, which reads as "hold").
    risk_score = round(min(risk_score, 1.0), 2)

    # Make decision
    if risk_score >= 0.7 or critical > 0:
        decision = "reject"
        reasoning = "High risk detected. Critical security issues or significant test failures require attention before release."
    elif risk_score >= 0.4:
        decision = "hold"
        reasoning = "Moderate risk detected. Some concerns need review before proceeding with the release."
    else:
        decision = "approve"
        reasoning = "Low risk. All tests pass and no critical security issues found. Safe to proceed with release."

    recommendations = []
    if critical > 0:
        recommendations.append("Fix all critical security vulnerabilities immediately")
    if high > 0:
        recommendations.append(f"Address {high} high-severity security issues")
    if total_tests == 0:
        recommendations.append("No tests were executed for this release -- add test coverage before releasing")
    elif failed_tests > 0:
        recommendations.append(f"Fix {failed_tests} failing tests before release")
    if n_files > 10 or churn > 1000:
        recommendations.append("Consider breaking this into smaller releases due to large changeset")
    if not recommendations:
        recommendations.append("No immediate action required. Proceed with standard release process.")

    result = {
        "decision": decision,
        "risk_score": round(risk_score, 2),
        "reasoning": reasoning,
        "recommendations": recommendations,
    }

    return json.dumps(result, indent=2)
