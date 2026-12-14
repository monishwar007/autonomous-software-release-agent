import React, { useEffect, useRef, useState } from 'react';
import { getHistory, getStats, triggerAnalysis } from '../services/api';

export default function Dashboard() {
  const [repoUrl, setRepoUrl] = useState('');
  const [branch, setBranch] = useState('main');
  const [commitId, setCommitId] = useState('');
  const [prNumber, setPrNumber] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [analysis, setAnalysis] = useState(null);
  const [history, setHistory] = useState([]);
  const [stats, setStats] = useState(null);
  const abortRef = useRef(null);

  const refreshSidebar = async () => {
    try {
      const [h, s] = await Promise.all([getHistory(), getStats()]);
      setHistory(h.history || []);
      setStats(s.stats || null);
    } catch {
      // Backend may not be running during static preview
    }
  };

  useEffect(() => {
    refreshSidebar();
    return () => abortRef.current?.abort();
  }, []);

  const handleAnalyze = async (e) => {
    e.preventDefault();
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setLoading(true);
    setError('');
    try {
      const res = await triggerAnalysis(
        { repoUrl, branch, commitId, prNumber: prNumber || null },
        { signal: controller.signal }
      );
      setAnalysis(res.analysis);
      await refreshSidebar();
    } catch (err) {
      if (err.name !== 'AbortError') {
        setError(err.message || 'Analysis failed');
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="container">
      <header style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 20 }}>
        <div>
          <h1 style={{ margin: 0, fontSize: 22 }}>Autonomous Release Agent v3.0</h1>
          <p style={{ margin: '4px 0 0', color: 'var(--muted)', fontSize: 13 }}>
            Diff + AST Bug Detection • Pytest • Bandit • PR CI Guard
          </p>
        </div>
      </header>

      <form onSubmit={handleAnalyze} className="panel" style={{ display: 'flex', flexWrap: 'wrap', gap: 10, marginBottom: 18 }}>
        <input value={repoUrl} onChange={(e) => setRepoUrl(e.target.value)} placeholder="owner/repo or GitHub URL (blank = demo)" style={{ flex: '2 1 240px' }} />
        <input value={branch} onChange={(e) => setBranch(e.target.value)} placeholder="branch" style={{ flex: '1 1 110px' }} />
        <input value={commitId} onChange={(e) => setCommitId(e.target.value)} placeholder="commit SHA (optional)" style={{ flex: '1 1 130px' }} />
        <input value={prNumber} onChange={(e) => setPrNumber(e.target.value)} placeholder="PR # (optional)" type="number" min="1" style={{ flex: '0 1 110px' }} />
        <button type="submit" disabled={loading}>{loading ? 'Analyzing...' : 'Run Analysis'}</button>
      </form>

      {error && (
        <div className="panel" style={{ borderColor: '#f43f5e', color: '#fda4af', marginBottom: 16 }}>
          {error}
        </div>
      )}

      {stats && (
        <div className="grid grid-4" style={{ marginBottom: 18 }}>
          <div className="panel"><small style={{ color: 'var(--muted)' }}>Total</small><div style={{ fontSize: 24, fontWeight: 700 }}>{stats.total_analyses}</div></div>
          <div className="panel"><small style={{ color: 'var(--muted)' }}>Approved</small><div style={{ fontSize: 24, fontWeight: 700, color: '#34d399' }}>{stats.approved}</div></div>
          <div className="panel"><small style={{ color: 'var(--muted)' }}>Held</small><div style={{ fontSize: 24, fontWeight: 700, color: '#fbbf24' }}>{stats.held}</div></div>
          <div className="panel"><small style={{ color: 'var(--muted)' }}>Rejected</small><div style={{ fontSize: 24, fontWeight: 700, color: '#fb7185' }}>{stats.rejected}</div></div>
        </div>
      )}

      {analysis && (
        <div className="grid grid-2" style={{ marginBottom: 18 }}>
          <div className="panel">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <span className={`badge badge-${analysis.decision}`}>{analysis.decision}</span>
              <strong>Risk: {Number(analysis.risk_score).toFixed(2)}</strong>
            </div>
            <p style={{ marginTop: 12 }}>{analysis.reasoning}</p>
            <h4>Recommendations</h4>
            <ul>
              {(analysis.recommendations || []).map((r, i) => <li key={i}>{r}</li>)}
            </ul>
          </div>

          <div className="panel">
            <h4 style={{ marginTop: 0 }}>Code &amp; Security Findings</h4>
            {analysis.security?.scan_error && (
              <div style={{ color: '#fbbf24', marginBottom: 8 }}>Scanner Error: {analysis.security.scan_error}</div>
            )}
            <div style={{ fontSize: 13, color: 'var(--muted)', marginBottom: 8 }}>
              Tests: {analysis.tests?.passed_tests}/{analysis.tests?.total_tests} | Bandit: H={analysis.security?.high} M={analysis.security?.medium} L={analysis.security?.low}
            </div>
            {(analysis.code_findings || []).length > 0 ? (
              <ul>
                {analysis.code_findings.map((f, i) => (
                  <li key={i}>
                    <strong>[{f.severity.toUpperCase()} {f.rule_id}]</strong> {f.filename}:{f.line_number} — {f.message}
                  </li>
                ))}
              </ul>
            ) : (
              <p style={{ color: 'var(--muted)' }}>No static AST/diff code bugs detected.</p>
            )}
          </div>
        </div>
      )}

      <div className="panel">
        <h3 style={{ marginTop: 0 }}>Recent Decision History ({history.length})</h3>
        {history.length === 0 ? (
          <p style={{ color: 'var(--muted)' }}>No analyses yet. Click Run Analysis above to start.</p>
        ) : (
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
            <thead>
              <tr style={{ textAlign: 'left', color: 'var(--muted)', borderBottom: '1px solid var(--border)' }}>
                <th style={{ padding: '6px 8px' }}>Commit</th>
                <th style={{ padding: '6px 8px' }}>Message</th>
                <th style={{ padding: '6px 8px' }}>Risk</th>
                <th style={{ padding: '6px 8px' }}>Decision</th>
              </tr>
            </thead>
            <tbody>
              {history.slice(0, 15).map((item) => (
                <tr key={item.id} style={{ borderBottom: '1px solid var(--border)' }}>
                  <td style={{ padding: '8px', fontFamily: 'monospace' }}>{item.commit_id}</td>
                  <td style={{ padding: '8px' }}>{item.message}</td>
                  <td style={{ padding: '8px', fontFamily: 'monospace' }}>{Number(item.risk_score).toFixed(2)}</td>
                  <td style={{ padding: '8px' }}><span className={`badge badge-${item.decision}`}>{item.decision}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
