import React, { useState, useEffect } from 'react';
import { AreaChart, Area, XAxis, YAxis, Tooltip, ResponsiveContainer } from 'recharts';
import { Activity, ShieldAlert, Lock, Wifi, Printer, Terminal, Copy, Check, X, PowerOff, Folder } from 'lucide-react';
import HostActivityList from './HostActivityList';

const Dashboard = ({ userId, apiBase = '' }) => {
  const [detectorActive, setDetectorActive] = useState(false);
  const [agentEnabled, setAgentEnabled] = useState(true);
  const [monitoredFolder, setMonitoredFolder] = useState('');
  const [chartData, setChartData] = useState(Array.from({ length: 20 }, (_, i) => ({ name: i, cpu: 0 })));
  const [anomalyScore, setAnomalyScore] = useState(0);
  const [netConns, setNetConns] = useState(0);
  const [filesProtected, setFilesProtected] = useState(0);
  const [showAgentModal, setShowAgentModal] = useState(false);
  const [copied, setCopied] = useState(false);
  const [isGeneratingPDF, setIsGeneratingPDF] = useState(false);
  const [agentActionMsg, setAgentActionMsg] = useState('');

  const getToken = () => sessionStorage.getItem('jwtToken');

  const checkStatus = async () => {
    if (!userId) return;
    try {
      const token = getToken();
      const headers = token ? { Authorization: `Bearer ${token}` } : {};
      const res = await fetch(`${apiBase}/api/detector/status?user_id=${userId}`, { headers });
      if (res.ok) {
        const data = await res.json();
        setDetectorActive(Boolean(data.active));
        setAgentEnabled(data.agent_enabled !== false);
        setMonitoredFolder(data.monitored_folder || '');
      }
    } catch (err) {
      console.error('Error polling detector status:', err);
    }
  };

  useEffect(() => {
    checkStatus();
    const statusInterval = setInterval(checkStatus, 3000);
    return () => clearInterval(statusInterval);
  }, [userId]);

  useEffect(() => {
    if (!detectorActive) {
      setChartData(Array.from({ length: 20 }, (_, i) => ({ name: i, cpu: 0 })));
      setAnomalyScore(0);
      setNetConns(0);
      setFilesProtected(0);
      return;
    }

    const fetchRealtimeStats = async () => {
      try {
        const storedUserId = sessionStorage.getItem('userId') || userId;
        const token = getToken();
        const headers = token ? { Authorization: `Bearer ${token}` } : {};
        const res = await fetch(`${apiBase}/api/admin/realtime-stats?user_id=${storedUserId}`, { headers });
        if (res.ok) {
          const data = await res.json();
          if (Array.isArray(data.chart_data)) setChartData(data.chart_data);
          setAnomalyScore(data.anomaly_score);
          setNetConns(data.active_connections);
          setFilesProtected(data.files_protected);
        }
      } catch (err) {
        console.error('Error fetching realtime stats:', err);
      }
    };

    fetchRealtimeStats();
    const interval = setInterval(fetchRealtimeStats, 3000);
    return () => clearInterval(interval);
  }, [detectorActive, userId]);

  const detectorToken = sessionStorage.getItem('detector_token') || '';
  const defaultServerOrigin = apiBase
    ? apiBase
    : (window.location.origin.includes('5173') || window.location.origin.includes('5174') ? 'http://127.0.0.1:5000' : window.location.origin);

  const isSafeHttpUrl = (val) => /^https?:\/\/[a-zA-Z0-9.\-:]+(\/[a-zA-Z0-9/_\-.]*)?$/.test((val || '').trim());
  const [backendServerUrl, setBackendServerUrl] = useState(() => {
    const saved = sessionStorage.getItem('custom_backend_url');
    return (saved && isSafeHttpUrl(saved)) ? saved : defaultServerOrigin;
  });

  const handleServerUrlChange = (newVal) => {
    const trimmed = newVal.trim();
    setBackendServerUrl(trimmed);
    if (isSafeHttpUrl(trimmed)) {
      sessionStorage.setItem('custom_backend_url', trimmed);
    }
  };

  const effectiveServer = (isSafeHttpUrl(backendServerUrl) ? backendServerUrl : defaultServerOrigin).replace(/\/+$/, '');
  const agentCommand = `irm "${effectiveServer}/api/agent.ps1?token=${encodeURIComponent(detectorToken)}&server=${encodeURIComponent(effectiveServer)}" | iex`;

  const copyAgentCommand = () => {
    navigator.clipboard.writeText(agentCommand);
    setCopied(true);
    setTimeout(() => setCopied(false), 3000);
  };

  const handleStopAgent = async () => {
    try {
      const token = getToken();
      const res = await fetch(`${apiBase}/api/detector/stop-agent`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
      });
      if (res.ok) {
        setAgentEnabled(false);
        setDetectorActive(false);
        setAgentActionMsg('Agent permission revoked. Local endpoint agent will stop within 5 seconds.');
        setTimeout(() => setAgentActionMsg(''), 5000);
      }
    } catch {
      setAgentActionMsg('Failed to revoke agent permission.');
    }
  };

  const generatePDF = async () => {
    try {
      setIsGeneratingPDF(true);
      const storedUserId = sessionStorage.getItem('userId') || userId || '';
      const token = getToken();
      const headers = token ? { Authorization: `Bearer ${token}` } : {};
      const url = `${apiBase}/api/admin/security-report${storedUserId ? `?user_id=${storedUserId}` : ''}`;
      const res = await fetch(url, { headers });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.error || 'Failed to generate security report');
      }
      const blob = await res.blob();
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `SelectShans_Security_Report_${new Date().toISOString().slice(0, 10)}.pdf`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(a.href);
    } catch (err) {
      alert(err.message || 'Error generating security PDF report.');
    } finally {
      setIsGeneratingPDF(false);
    }
  };

  return (
    <div className="dashboard-wrapper">
      {!detectorActive ? (
        <div style={{
          background: 'rgba(220, 38, 38, 0.08)',
          border: '1px solid var(--danger)',
          color: 'var(--danger)',
          padding: '12px 18px',
          borderRadius: 6,
          fontSize: '0.82rem',
          fontFamily: 'JetBrains Mono, monospace',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: 10,
        }}>
          <span>
            <strong>ENDPOINT AGENT OFFLINE:</strong> Connect the folder-monitoring agent via terminal command to stream real-time ransomware telemetry.
          </span>
        </div>
      ) : (
        <div style={{
          background: 'rgba(37, 99, 235, 0.08)',
          border: '1px solid var(--primary)',
          color: 'var(--primary-bright)',
          padding: '12px 18px',
          borderRadius: 6,
          fontSize: '0.82rem',
          fontFamily: 'JetBrains Mono, monospace',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: 10,
        }}>
          <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Folder size={16} />
            <strong>AGENT MONITORING ACTIVE:</strong> {monitoredFolder || 'Configured Local Folder'}
          </span>
          <button
            onClick={handleStopAgent}
            style={{
              background: 'var(--danger)',
              color: '#ffffff',
              border: 'none',
              padding: '6px 12px',
              borderRadius: 4,
              cursor: 'pointer',
              fontWeight: 700,
              fontSize: '0.75rem',
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
            }}
          >
            <PowerOff size={14} /> Stop Agent Permission
          </button>
        </div>
      )}

      {agentActionMsg && (
        <div style={{
          background: 'rgba(37, 99, 235, 0.1)',
          border: '1px solid var(--primary)',
          color: 'var(--primary-bright)',
          padding: '10px 14px',
          borderRadius: 6,
          fontSize: '0.82rem',
        }}>
          {agentActionMsg}
        </div>
      )}

      {/* ACTION BAR */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12 }}>
        <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
          <button
            onClick={() => setShowAgentModal(true)}
            style={{
              background: 'var(--primary)',
              border: '1px solid var(--primary-bright)',
              color: '#ffffff',
              padding: '9px 18px',
              borderRadius: 6,
              cursor: 'pointer',
              fontWeight: 700,
              fontSize: '0.82rem',
              display: 'flex',
              alignItems: 'center',
              gap: 8,
            }}
          >
            <Terminal size={16} />
            <span>Connect Endpoint Agent</span>
          </button>

          {!agentEnabled && (
            <span style={{ fontSize: '0.78rem', color: 'var(--danger)', fontWeight: 600 }}>
              Permission revoked — re-run terminal command to authorize monitoring.
            </span>
          )}
        </div>

        <button
          onClick={generatePDF}
          disabled={isGeneratingPDF}
          style={{
            background: isGeneratingPDF ? 'var(--bg-section)' : 'var(--bg-card)',
            border: '1px solid var(--primary)',
            color: 'var(--primary-bright)',
            padding: '9px 18px',
            borderRadius: 6,
            cursor: isGeneratingPDF ? 'not-allowed' : 'pointer',
            display: 'flex',
            alignItems: 'center',
            gap: 8,
            fontSize: '0.82rem',
            fontWeight: 700,
          }}
        >
          <Printer size={16} /> {isGeneratingPDF ? 'Generating PDF...' : 'Generate PDF'}
        </button>
      </div>

      {/* TERMINAL AGENT CONNECTION MODAL */}
      {showAgentModal && (
        <div style={{
          position: 'fixed',
          inset: 0,
          background: 'rgba(15, 23, 42, 0.72)',
          backdropFilter: 'blur(6px)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          zIndex: 9999,
          padding: 20,
        }}>
          <div style={{
            background: 'var(--bg-card)',
            border: '1px solid var(--primary)',
            borderRadius: 10,
            maxWidth: 660,
            width: '100%',
            padding: 24,
            boxShadow: '0 20px 60px rgba(0, 0, 0, 0.35)',
            position: 'relative',
            color: 'var(--text-primary)',
          }}>
            <button
              onClick={() => setShowAgentModal(false)}
              style={{ position: 'absolute', top: 16, right: 16, color: 'var(--text-secondary)', cursor: 'pointer' }}
            >
              <X size={20} />
            </button>

            <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 16 }}>
              <div style={{ background: 'rgba(37, 99, 235, 0.1)', border: '1px solid var(--primary)', padding: 8, borderRadius: 6 }}>
                <Terminal size={22} color="var(--primary)" />
              </div>
              <div>
                <h3 style={{ margin: 0, color: 'var(--text-primary)', fontSize: '1.1rem' }}>
                  Connect Endpoint FolderGuard Agent
                </h3>
                <span style={{ fontSize: '0.78rem', color: 'var(--text-secondary)' }}>
                  Run in Windows PowerShell to continuously monitor your chosen folder.
                </span>
              </div>
            </div>

            <div style={{ background: 'var(--bg-dark)', border: '1px solid var(--card-border)', borderRadius: 6, padding: '12px 14px', marginBottom: 14 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                <label style={{ fontSize: '0.76rem', fontWeight: 700, color: 'var(--text-primary)' }}>
                  Backend API Endpoint:
                </label>
                <div style={{ display: 'flex', gap: 6 }}>
                  <button
                    type="button"
                    onClick={() => handleServerUrlChange('http://127.0.0.1:5000')}
                    style={{ border: '1px solid var(--card-border)', background: 'var(--bg-card)', color: 'var(--primary-bright)', fontSize: '0.7rem', padding: '2px 8px', borderRadius: 4, fontWeight: 600 }}
                  >
                    localhost:5000
                  </button>
                  <button
                    type="button"
                    onClick={() => handleServerUrlChange(window.location.origin)}
                    style={{ border: '1px solid var(--card-border)', background: 'var(--bg-card)', color: 'var(--primary-bright)', fontSize: '0.7rem', padding: '2px 8px', borderRadius: 4, fontWeight: 600 }}
                  >
                    Current Origin
                  </button>
                </div>
              </div>

              <input
                type="text"
                value={backendServerUrl}
                onChange={(e) => handleServerUrlChange(e.target.value)}
                style={{
                  width: '100%',
                  background: 'var(--bg-card)',
                  border: '1px solid var(--card-border)',
                  borderRadius: 4,
                  padding: '8px 10px',
                  color: 'var(--text-primary)',
                  fontSize: '0.8rem',
                  fontFamily: 'JetBrains Mono, monospace',
                }}
              />
            </div>

            <p style={{ fontSize: '0.82rem', color: 'var(--text-secondary)', marginBottom: 8 }}>
              Run this terminal command in <strong>PowerShell</strong> and select the folder to guard:
            </p>

            <div style={{
              background: '#0f172a',
              border: '1px solid var(--primary)',
              borderRadius: 6,
              padding: '12px 14px',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 12,
              marginBottom: 14,
            }}>
              <code style={{ color: '#93c5fd', fontSize: '0.76rem', fontFamily: 'JetBrains Mono, monospace', wordBreak: 'break-all' }}>
                {agentCommand}
              </code>

              <button
                onClick={copyAgentCommand}
                style={{
                  background: 'var(--primary)',
                  color: '#ffffff',
                  border: 'none',
                  padding: '6px 14px',
                  borderRadius: 4,
                  cursor: 'pointer',
                  fontWeight: 700,
                  fontSize: '0.75rem',
                  display: 'flex',
                  alignItems: 'center',
                  gap: 6,
                  flexShrink: 0,
                }}
              >
                {copied ? <Check size={14} /> : <Copy size={14} />}
                {copied ? 'Copied!' : 'Copy'}
              </button>
            </div>

            <div style={{ fontSize: '0.78rem', color: 'var(--text-secondary)', lineHeight: 1.6 }}>
              <div><strong>1.</strong> Open PowerShell on the endpoint machine and paste the command.</div>
              <div><strong>2.</strong> Choose the folder you want to protect (e.g., via folder picker or path).</div>
              <div><strong>3.</strong> The agent monitors all creations, renames, deletions, canary tampering, and entropy surges continuously until you revoke permission here.</div>
            </div>
          </div>
        </div>
      )}

      {/* STATS */}
      <div className="stats-grid">
        <div className="stat-card">
          <Activity size={24} color="var(--primary)" />
          <div>
            <h4>Anomaly Score</h4>
            <p>{anomalyScore}%</p>
          </div>
        </div>

        <div className="stat-card">
          <ShieldAlert size={24} color="var(--danger)" />
          <div>
            <h4>Threat Level</h4>
            <p style={{ color: anomalyScore > 40 ? 'var(--danger)' : 'var(--primary-bright)' }}>
              {anomalyScore > 70 ? 'HIGH' : anomalyScore > 40 ? 'MEDIUM' : 'LOW'}
            </p>
          </div>
        </div>

        <div className="stat-card">
          <Lock size={24} color="var(--primary)" />
          <div>
            <h4>Files Protected</h4>
            <p>{filesProtected}</p>
          </div>
        </div>

        <div className="stat-card">
          <Wifi size={24} color="var(--primary)" />
          <div>
            <h4>Active Connections</h4>
            <p>{netConns}</p>
          </div>
        </div>
      </div>

      {/* TELEMETRY CHART */}
      <div className="dashboard-grid-layout">
        <div className="chart-container" style={{ marginTop: 0 }}>
          <h3 style={{ margin: '0 0 16px 0', fontSize: '0.9rem', color: 'var(--text-primary)', display: 'flex', alignItems: 'center', gap: 8 }}>
            <Activity size={18} color="var(--primary)" /> Live System Anomaly Telemetry
          </h3>
          <ResponsiveContainer width="100%" height={320}>
            <AreaChart data={chartData}>
              <XAxis dataKey="name" hide />
              <YAxis />
              <Tooltip />
              <Area type="monotone" dataKey="cpu" stroke="var(--primary)" fill="var(--primary)" fillOpacity={0.2} />
            </AreaChart>
          </ResponsiveContainer>
        </div>
      </div>

      <HostActivityList userId={userId} apiBase={apiBase} />
    </div>
  );
};

export default Dashboard;
