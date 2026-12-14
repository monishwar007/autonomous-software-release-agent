import ast
import os
import re
from typing import Dict, List, Optional

from app.models import CodeReviewFinding

# Patterns checked on added lines in unified diffs (works even without cloning)
_DIFF_RULES = [
    (
        "BUG001",
        "high",
        re.compile(r"\bimportlib\.import_module\s*\(\s*[^,)]+\s*\)"),
        "importlib.import_module() called without a 'package' argument; relative module paths (e.g. '.mod') raise TypeError.",
    ),
    (
        "BUG002",
        "high",
        re.compile(r"\b(?:eval|exec)\s*\("),
        "Dynamic code execution via eval()/exec() detected in diff.",
    ),
    (
        "BUG003",
        "high",
        re.compile(r"\bsubprocess\.\w+\([^)]*shell\s*=\s*True"),
        "subprocess called with shell=True (command injection risk).",
    ),
    (
        "BUG004",
        "medium",
        re.compile(r"^\s*except\s*:\s*(?:#.*)?$"),
        "Bare 'except:' catches SystemExit/KeyboardInterrupt and hides unexpected errors.",
    ),
    (
        "BUG005",
        "high",
        re.compile(r"(?:password|secret|api_key|token)\s*=\s*['\"][^'\"]{6,}['\"]", re.IGNORECASE),
        "Possible hardcoded secret or credential in added code.",
    ),
    (
        "BUG006",
        "medium",
        re.compile(r"\b(?:204|205|304)\b.*content-length|content-length.*\b(?:204|205|304)\b", re.IGNORECASE),
        "Response header/status interaction with no-body HTTP status (204/205/304) — verify Content-Length handling.",
    ),
]

_NATIVE_EXTS = (".c", ".cc", ".cpp", ".h", ".hpp", ".pyx", ".pxd", ".rs")


def analyze_patches(patches: Dict[str, str], files_changed: Optional[List[str]] = None) -> List[CodeReviewFinding]:
    """Inspect unified diff patches and changed file types for real code-level bugs."""
    findings: List[CodeReviewFinding] = []
    seen = set()

    for filename in (files_changed or []):
        if isinstance(filename, str) and filename.lower().endswith(_NATIVE_EXTS):
            key = ("NAT001", filename, 0)
            if key not in seen:
                seen.add(key)
                findings.append(
                    CodeReviewFinding(
                        rule_id="NAT001",
                        severity="medium",
                        filename=filename,
                        line_number=0,
                        message="Native C/C++/Cython/Rust extension modified; Python Bandit/pytest checks alone may miss memory or concurrency races.",
                    )
                )

    for filename, patch_text in (patches or {}).items():
        if not isinstance(patch_text, str):
            continue
        current_line = 0
        for raw_line in patch_text.splitlines():
            if raw_line.startswith("@@"):
                m = re.search(r"\+(\d+)", raw_line)
                if m:
                    current_line = int(m.group(1)) - 1
                continue
            if raw_line.startswith("+++") or raw_line.startswith("---"):
                continue
            if raw_line.startswith("+"):
                current_line += 1
                code_line = raw_line[1:]
                for rule_id, severity, pattern, message in _DIFF_RULES:
                    if pattern.search(code_line):
                        key = (rule_id, filename, current_line)
                        if key not in seen:
                            seen.add(key)
                            findings.append(
                                CodeReviewFinding(
                                    rule_id=rule_id,
                                    severity=severity,
                                    filename=filename,
                                    line_number=current_line,
                                    message=message,
                                    snippet=code_line.strip()[:160],
                                )
                            )
            elif not raw_line.startswith("-"):
                current_line += 1

    return findings


def analyze_python_tree(target_dir: str, max_files: int = 200) -> List[CodeReviewFinding]:
    """Run AST checks on Python files in a cloned repository (syntax errors, mutable defaults, bare except)."""
    findings: List[CodeReviewFinding] = []
    if not target_dir or not os.path.isdir(target_dir):
        return findings

    scanned = 0
    for root, dirs, files in os.walk(target_dir):
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build")]
        for fname in files:
            if not fname.endswith(".py"):
                continue
            scanned += 1
            if scanned > max_files:
                return findings
            full_path = os.path.join(root, fname)
            rel_path = os.path.relpath(full_path, target_dir)
            try:
                with open(full_path, "r", encoding="utf-8", errors="replace") as f:
                    source = f.read()
                tree = ast.parse(source, filename=rel_path)
            except SyntaxError as exc:
                findings.append(
                    CodeReviewFinding(
                        rule_id="AST001",
                        severity="critical",
                        filename=rel_path,
                        line_number=exc.lineno or 0,
                        message=f"Python SyntaxError: {exc.msg}",
                        snippet=(exc.text or "").strip()[:160],
                    )
                )
                continue
            except OSError:
                continue

            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for default in list(node.args.defaults) + [d for d in node.args.kw_defaults if d is not None]:
                        if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                            findings.append(
                                CodeReviewFinding(
                                    rule_id="AST002",
                                    severity="medium",
                                    filename=rel_path,
                                    line_number=node.lineno,
                                    message=f"Mutable default argument in function '{node.name}'.",
                                )
                            )
                elif isinstance(node, ast.ExceptHandler) and node.type is None:
                    findings.append(
                        CodeReviewFinding(
                            rule_id="AST003",
                            severity="low",
                            filename=rel_path,
                            line_number=node.lineno,
                            message="Bare 'except:' handler swallows SystemExit and KeyboardInterrupt.",
                        )
                    )

    return findings
