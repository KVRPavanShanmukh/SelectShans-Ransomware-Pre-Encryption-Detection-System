import React, { useState, useEffect } from 'react';
import { CheckCircle, AlertOctagon, RefreshCw, Radio, Info } from 'lucide-react';
import OtpGate from './OtpGate';

const SOAR = ({ userId, apiBase = '' }) => {
  const [soarVerified, setSoarVerified] = useState(false);
  const [actionToken, setActionToken] = useState('');
  const [alerts, setAlerts] = useState([]);
  const [loading, setLoading] = useState(false);
  const [activeIncident, setActiveIncident] = useState(null);
  const [message, setMessage] = useState('');

  const getToken = () => sessionStorage.getItem('jwtToken');

  const fetchAlerts = async () => {
    if (!actionToken) return;
    setLoading(true);
    try {
      const token = getToken();
      const headers = {
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        'X-Action-Token': actionToken,
      };
      const res = await fetch(`${apiBase}/api/alerts`, { headers });
      if (res.ok) {
        const data = await res.json();
        setAlerts(data);
        const critical = data.find((a) => a.severity === 'CRITICAL' && !a.resolved);
        setActiveIncident(critical || null);
      } else if (res.status === 403) {
        setSoarVerified(false);
      }
    } catch (err) {
      console.error('Failed to fetch alerts in SOAR:', err);
    }
    setLoading(false);
  };

  useEffect(() => {
    if (!soarVerified || !actionToken) return;
    fetchAlerts();
    const interval = setInterval(fetchAlerts, 5000);
    return () => clearInterval(interval);
  }, [soarVerified, actionToken]);

  const handleResolve = async (alertId) => {
    try {
      const token = getToken();
      const res = await fetch(`${apiBase}/api/alerts/${alertId}/resolve`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
          ...(actionToken ? { 'X-Action-Token': actionToken } : {}),
        },
      });
      if (res.ok) {
        setMessage('Incident marked as resolved in PostgreSQL. Security status updated.');
        fetchAlerts();
        setTimeout(() => setMessage(''), 4000);
      } else {
        const errData = await res.json();
        setMessage(`Error: ${errData.error || 'Failed to resolve incident'}`);
      }
    } catch {
      setMessage('Failed to reach backend server');
    }
  };

  if (!soarVerified) {
    return (
      <div className="dashboard-wrapper">
        <OtpGate
          actionType="soar_panel"
          title="SOAR Control Panel — Email OTP Required"
          description="Verify your identity via email OTP before accessing or modifying incident response playbooks."
          warningDetails="What happens in the SOAR Panel: Accessing or modifying items here lets you inspect live CRITICAL ransomware incidents, resolve or clear active security alerts in PostgreSQL, and review automated containment playbooks. Every action is recorded in the audit log."
          apiBase={apiBase}
          buttonLabel="Unlock SOAR Panel"
          onVerified={(_, actTok) => {
            setActionToken(actTok || '');
            setSoarVerified(true);
          }}
        />
      </div>
    );
  }

  return (
    <div style={{ padding: 28, display: 'flex', flexDirection: 'column', gap: 22 }}>
      {/* HEADER */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12 }}>
        <div>
          <h1 style={{ color: 'var(--primary-bright)', fontSize: '1.6rem', fontWeight: 800, textTransform: 'uppercase', letterSpacing: '1.5px', margin: 0 }}>
            SOAR Control Panel
          </h1>
          <p style={{ color: 'var(--text-secondary)', fontSize: '0.85rem', margin: '4px 0 0 0' }}>
            Security Orchestration, Automation, and Response Engine (OTP Verified Session)
          </p>
        </div>
        <button
          onClick={fetchAlerts}
          disabled={loading}
          style={{
            background: 'var(--bg-card)',
            border: '1px solid var(--primary)',
            color: 'var(--primary-bright)',
            padding: '8px 16px',
            borderRadius: 6,
            cursor: 'pointer',
            fontFamily: 'JetBrains Mono, monospace',
            fontSize: '0.78rem',
            fontWeight: 700,
            display: 'flex',
            alignItems: 'center',
            gap: 8,
          }}
        >
          <RefreshCw size={14} />
          {loading ? 'Refreshing...' : 'Refresh Status'}
        </button>
      </div>

      {/* CLEAR IMPACT NOTICE */}
      <div style={{
        background: 'rgba(37, 99, 235, 0.08)',
        border: '1px solid var(--primary)',
        color: 'var(--text-primary)',
        padding: '12px 16px',
        borderRadius: 6,
        fontSize: '0.82rem',
        display: 'flex',
        gap: 10,
        alignItems: 'flex-start',
      }}>
        <Info size={18} color="var(--primary)" style={{ flexShrink: 0, marginTop: 2 }} />
        <div>
          <strong>SOAR Impact Notice:</strong> Resolving an alert updates the live incident state in PostgreSQL, clears the active critical banner, and reduces the dashboard anomaly score. All changes are audited.
        </div>
      </div>

      {message && (
        <div style={{
          background: 'rgba(37, 99, 235, 0.1)',
          border: '1px solid var(--primary)',
          color: 'var(--primary-bright)',
          padding: '12px 18px',
          borderRadius: 6,
          fontSize: '0.85rem',
          fontWeight: 600,
        }}>
          {message}
        </div>
      )}

      {/* ACTIVE INCIDENT BANNER */}
      {activeIncident ? (
        <div style={{
          background: 'rgba(220, 38, 38, 0.08)',
          border: '2px solid var(--danger)',
          borderRadius: 8,
          padding: 24,
          display: 'flex',
          flexDirection: 'column',
          gap: 15,
        }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            <AlertOctagon color="var(--danger)" size={32} />
            <div>
              <h3 style={{ color: 'var(--danger)', margin: 0, textTransform: 'uppercase', fontWeight: 800 }}>
                Critical Threat Incident Auto-Triggered
              </h3>
              <p style={{ margin: '4px 0 0 0', fontSize: '0.85rem', color: 'var(--text-secondary)' }}>
                The FolderGuard endpoint agent or threat sandbox logged an unresolved critical alert.
              </p>
            </div>
          </div>

          <div style={{
            display: 'grid',
            gridTemplateColumns: '1fr 2fr',
            gap: 12,
            background: 'var(--bg-card)',
            border: '1px solid var(--card-border)',
            padding: 15,
            borderRadius: 6,
            fontSize: '0.83rem',
            fontFamily: 'JetBrains Mono, monospace',
            color: 'var(--text-primary)',
          }}>
            <div><strong>Threat Source:</strong> {activeIncident.process_name}</div>
            <div><strong>Description:</strong> {activeIncident.trigger_reason}</div>
            <div><strong>Automated Action:</strong> {activeIncident.action_taken}</div>
            <div><strong>Timestamp:</strong> {new Date(activeIncident.timestamp).toLocaleString()}</div>
          </div>

          <div style={{ display: 'flex', gap: 15, alignItems: 'center' }}>
            <button
              onClick={() => handleResolve(activeIncident.id)}
              style={{
                background: 'var(--danger)',
                border: 'none',
                color: '#ffffff',
                padding: '10px 20px',
                borderRadius: 6,
                fontWeight: 700,
                cursor: 'pointer',
                fontSize: '0.8rem',
                textTransform: 'uppercase',
              }}
            >
              Resolve &amp; Clear Incident
            </button>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: '0.8rem', color: 'var(--danger)', fontWeight: 700 }}>
              <Radio size={16} /> Live Mitigation Active
            </div>
          </div>
        </div>
      ) : (
        <div style={{
          background: 'var(--bg-card)',
          border: '1px dashed var(--primary)',
          borderRadius: 8,
          padding: 24,
          textAlign: 'center',
          color: 'var(--text-secondary)',
        }}>
          <CheckCircle size={36} color="var(--primary)" style={{ margin: '0 auto 10px auto' }} />
          <h3 style={{ color: 'var(--text-primary)', margin: '0 0 5px 0' }}>All Systems Operating Normally</h3>
          <p style={{ margin: 0, fontSize: '0.82rem' }}>No unresolved critical incidents. Endpoint monitoring continues normally.</p>
        </div>
      )}

      {/* PLAYBOOK & EXECUTION LOG */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(300px, 1fr))', gap: 20 }}>
        <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div className="section-label">Incident Playbooks</div>
          <h3 style={{ margin: 0, fontSize: '1rem', color: 'var(--text-primary)' }}>Ransomware Prevention Playbook (PR-01)</h3>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            {[
              ['1', 'Entropy & Extension Check', 'Monitor folders for high-entropy writes, canary tampering, or ransomware extension renames.'],
              ['2', 'Endpoint Isolation & Flagging', 'Mark critical incidents in PostgreSQL and enforce Manual Lockdown if triggered.'],
              ['3', 'Automated Email Alerting', 'Dispatch HTML/text security notifications directly to the user email via SMTP/HTTPS gateway.'],
            ].map(([num, heading, desc]) => (
              <div key={num} style={{ display: 'flex', gap: 10, alignItems: 'flex-start' }}>
                <div style={{
                  background: activeIncident ? 'var(--danger)' : 'var(--primary)',
                  color: '#ffffff',
                  width: 22,
                  height: 22,
                  borderRadius: '50%',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  fontSize: '0.75rem',
                  fontWeight: 'bold',
                  flexShrink: 0,
                }}>{num}</div>
                <div>
                  <strong style={{ fontSize: '0.85rem', color: 'var(--text-primary)' }}>{heading}</strong>
                  <p style={{ margin: '2px 0 0 0', fontSize: '0.76rem', color: 'var(--text-secondary)' }}>{desc}</p>
                </div>
              </div>
            ))}
          </div>
        </div>

        <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div className="section-label">Orchestration Audit Feed</div>
          <h3 style={{ margin: 0, fontSize: '1rem', color: 'var(--text-primary)' }}>Execution Log</h3>
          <div style={{ flex: 1, overflowY: 'auto', maxHeight: 220, display: 'flex', flexDirection: 'column', gap: 8, fontFamily: 'JetBrains Mono, monospace', fontSize: '0.75rem' }}>
            {alerts.length === 0 ? (
              <div style={{ color: 'var(--text-muted)', textAlign: 'center', padding: '20px 0' }}>No execution audits recorded yet.</div>
            ) : (
              alerts.map((alert) => (
                <div key={alert.id} style={{
                  padding: '8px 10px',
                  background: 'var(--bg-dark)',
                  borderLeft: `3px solid ${alert.severity === 'CRITICAL' ? 'var(--danger)' : 'var(--primary)'}`,
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  gap: 10,
                }}>
                  <div style={{ color: 'var(--text-primary)' }}>
                    <span style={{ color: alert.severity === 'CRITICAL' ? 'var(--danger)' : 'var(--primary-bright)', fontWeight: 'bold' }}>[{alert.severity}]</span>{' '}
                    <span>{alert.trigger_reason}</span>
                  </div>
                  <div style={{ fontSize: '0.68rem', color: alert.resolved ? 'var(--primary-bright)' : 'var(--danger)', fontWeight: 700, flexShrink: 0 }}>
                    {alert.resolved ? 'RESOLVED' : 'ACTIVE'}
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

export default SOAR;
