from enum import Enum
from typing import Dict, List, Optional
from pydantic import BaseModel, Field


class ReleaseDecision(str, Enum):
    APPROVE = "approve"
    HOLD = "hold"
    REJECT = "reject"


class JobStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class CodeReviewFinding(BaseModel):
    rule_id: str
    severity: str  # "critical" | "high" | "medium" | "low"
    filename: str
    line_number: int = 0
    message: str
    snippet: str = ""


class SecurityIssue(BaseModel):
    issue_text: str
    issue_severity: str
    filename: str
    line_number: str
    code: str
    test_id: str


class SecuritySummary(BaseModel):
    critical: int = 0
    high: int = 0
    medium: int = 0
    low: int = 0
    issues: List[SecurityIssue] = Field(default_factory=list)
    scanned_files: int = 0
    duration: float = 0.0
    scan_error: Optional[str] = None


class TestResult(BaseModel):
    __test__ = False
    passed: bool
    total_tests: int = 0
    passed_tests: int = 0
    failed_tests: int = 0
    skipped_tests: int = 0
    raw_output: str = ""
    error: Optional[str] = None


class PRContext(BaseModel):
    pr_number: Optional[int] = None
    title: str = ""
    is_draft: bool = False
    state: str = ""
    ci_status: str = ""  # "passing" | "failing" | "pending" | ""
    ci_failed_count: int = 0
    ci_pending_count: int = 0


class CommitData(BaseModel):
    commit_id: str
    author: str
    message: str
    timestamp: str
    files_changed: List[str] = Field(default_factory=list)
    additions: int = 0
    deletions: int = 0
    patches: Dict[str, str] = Field(default_factory=dict)


class ReleaseAnalysis(BaseModel):
    commit_data: CommitData
    pr_context: Optional[PRContext] = None
    test_results: TestResult
    security_results: SecuritySummary
    code_findings: List[CodeReviewFinding] = Field(default_factory=list)
    risk_score: float = 0.0
    decision: ReleaseDecision = ReleaseDecision.HOLD
    ai_reasoning: str = ""
    recommendations: List[str] = Field(default_factory=list)
    timestamp: str = ""


class AnalysisRequest(BaseModel):
    repo_url: Optional[str] = ""
    branch: Optional[str] = "main"
    commit_id: Optional[str] = ""
    pr_number: Optional[int] = None


class AnalysisJob(BaseModel):
    job_id: str
    status: JobStatus = JobStatus.PENDING
    repo: str = ""
    branch: str = "main"
    commit_sha: Optional[str] = None
    pr_number: Optional[int] = None
    created_at: str
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    result: Optional[ReleaseAnalysis] = None
    error: Optional[str] = None
