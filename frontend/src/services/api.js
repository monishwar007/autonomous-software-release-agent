const API_BASE = '/webhook';

export async function triggerAnalysis({ repoUrl = '', branch = 'main', commitId = '', prNumber = null } = {}, { signal } = {}) {
  const response = await fetch(`${API_BASE}/analyze`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      repo_url: repoUrl,
      branch,
      commit_id: commitId,
      pr_number: prNumber ? Number(prNumber) : null,
    }),
    signal,
  });
  if (!response.ok) throw new Error(`Failed to start analysis (HTTP ${response.status})`);
  const { job_id } = await response.json();
  return pollAnalysisJob(job_id, { signal });
}

export async function pollAnalysisJob(jobId, { intervalMs = 2000, timeoutMs = 180000, signal } = {}) {
  const start = Date.now();

  while (Date.now() - start < timeoutMs) {
    if (signal?.aborted) {
      throw new DOMException('Polling aborted', 'AbortError');
    }

    const response = await fetch(`${API_BASE}/analyze/${jobId}`, { signal });
    if (!response.ok) throw new Error(`Failed to fetch job status (HTTP ${response.status})`);
    const data = await response.json();

    if (data.status === 'completed' && data.analysis) {
      return {
        status: 'success',
        job_id: data.job_id,
        analysis: {
          ...data.analysis,
          decision: (data.analysis.decision || 'hold').toLowerCase(),
          recommendations: data.analysis.recommendations || [],
          code_findings: data.analysis.code_findings || [],
        },
      };
    }

    if (data.status === 'failed') {
      throw new Error(data.error || 'Analysis failed');
    }

    await new Promise((resolve, reject) => {
      const timer = setTimeout(resolve, intervalMs);
      if (signal) {
        signal.addEventListener(
          'abort',
          () => {
            clearTimeout(timer);
            reject(new DOMException('Polling aborted', 'AbortError'));
          },
          { once: true }
        );
      }
    });
  }

  throw new Error('Analysis timed out waiting for result');
}

export async function getHistory() {
  const response = await fetch(`${API_BASE}/history`);
  if (!response.ok) throw new Error('Failed to fetch history');
  return response.json();
}

export async function getStats() {
  const response = await fetch(`${API_BASE}/stats`);
  if (!response.ok) throw new Error('Failed to fetch stats');
  return response.json();
}
