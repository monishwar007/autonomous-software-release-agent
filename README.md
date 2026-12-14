# Autonomous Software Release Agent v3.0

A ground-up rewrite of the Autonomous Software Release Agent with diff/AST bug detection, Pull Request webhook support, SQLite persistence, and hardened security.

## New in v3.0 (Hardened LLM Safety & Deterministic Post-LLM Gates)
- **Prompt-Injection Defense (`app/services/ai_service.py`):** Excludes untrusted `author`, commit `message`, and free-text PR title/body from the Groq LLM prompt; frames unified diffs inside explicit `<untrusted_diff>` tags as untrusted data; simplifies JSON instructions.
- **Post-LLM Deterministic Hard Gates (`app/services/decision_engine.py`):** Runs `_apply_hard_gates()` unconditionally after every LLM evaluation so the model can never approve past safety boundaries:
  - Forces `reject` (`risk_score >= 0.7`) on critical Bandit security issues or critical AST/diff code bugs.
  - Forces at least `hold` (`risk_score >= 0.4`) on zero tests, failing tests, test runner crashes (`passed=False` with `failed_tests=0`), security scan errors, Draft PRs, or pending/failing GitHub CI checks.
  - Preserves stricter LLM verdicts (never softens an LLM `reject`).

## Key Upgrades Carried Forward from v2.0
- **Real Code & Diff Inspection (`app/services/static_code_analyzer.py` + `ai_service.py`):** Fetches actual unified diffs (`patch`) from GitHub commits/PRs, runs AST & diff bug checks (SyntaxErrors, relative `importlib.import_module` TypeErrors, HTTP 204/205 `Content-Length` traps, native C/C++ extension flags, `eval`/`exec`/`shell=True`, mutable defaults, bare `except:`), and passes the real diff to Groq LLM.
- **Full Pull Request Support:** Handles `pull_request` webhooks (`opened`, `synchronize`, `reopened`, `ready_for_review`), detects Draft PRs, and inspects live GitHub Check Runs (pending/failing CI).
- **Hardened Security:** Configurable `CORS_ORIGINS` (no wildcard+credentials), automatic secret redaction in logs, `http.extraHeader` git auth (no token in URLs), strict `normalize_repo()` & `validate_git_ref()` (blocks SSRF, path traversal, and git flag injection), fail-closed HMAC-SHA256 webhooks.
- **Thread-Safe SQLite Persistence (`app/storage.py`):** Jobs and decision history survive restarts and handle concurrent workers safely.
- **Honest Failure Handling:** Unreachable repos, timeouts, missing Bandit/pytest, and collection errors never return fake simulated data or false `passed=True` verdicts.

## Quick Start

### Backend
```bash
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

### Frontend
```bash
cd frontend
npm install
npm run dev
```

### Run Full Test Suite
```bash
PYTHONPATH=. python3 tests/test_release_agent_v2.py
```
