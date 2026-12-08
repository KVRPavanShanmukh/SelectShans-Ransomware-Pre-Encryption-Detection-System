import React, { useState, useEffect } from 'react';
import { ShieldCheck, ShieldAlert, Zap, Lock, Eye, RefreshCw } from 'lucide-react';
import { API_URL } from '../config';
import OtpGate from './OtpGate';

const ActiveShield = ({ apiBase = API_URL }) => {
  const [shieldVerified, setShieldVerified] = useState(false);
  const [actionToken, setActionToken] = useState('');
  const [showLockdownOtp, setShowLockdownOtp] = useState(false);
  const [pendingLockdownState, setPendingLockdownState] = useState(true);

  const [statusData, setStatusData] = useState({
    agent_online: false,
    agent_enabled: true,
    lockdown_active: false,
    monitored_folder: '',
    honeypots_active: 0,
    threats_flagged: 0,
    unresolved_alerts: 0,
    honeypots: [],
  });
  const [autoIsolate, setAutoIsolate] = useState(true);
  const [killEntropy, setKillEntropy] = useState(true);
  const [statusMsg, setStatusMsg] = useState('');

  const getToken = () => sessionStorage.getItem('jwtToken');

  const fetchShieldStatus = async () => {
    try {
      const token = getToken();
      if (!token || !actionToken) return;
      const res = await fetch(`${apiBase}/api/shield/status`, {
        headers: {
          Authorization: `Bearer ${token}`,
          'X-Action-Token': actionToken,
        },
      });
      if (res.ok) {
        setStatusData(await res.json());
      } else if (res.status === 403) {
        setShieldVerified(false);
      }
    } catch (err) {
      console.error('Error fetching shield status:', err);
    }
  };

  useEffect(() => {
    if (!shieldVerified || !actionToken) return;
    fetchShieldStatus();
    const interval = setInterval(fetchShieldStatus, 3000);
    return () => clearInterval(interval);
  }, [shieldVerified, actionToken]);

  const executeLockdownWithOtp = async (otpCode) => {
    try {
      const token = getToken();
      const res = await fetch(`${apiBase}/api/shield/lockdown`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ activate: pendingLockdownState, otp: otpCode }),
      });
      if (res.ok) {
        setShowLockdownOtp(false);
        setStatusMsg(
          pendingLockdownState
            ? 'Manual System Lockdown ACTIVATED: endpoint agent stopped, incident logged, alert emailed.'
            : 'System Lockdown RELEASED: endpoint monitoring re-authorized.'
        );
        fetchShieldStatus();
      }
    } catch {
      setStatusMsg('Failed to execute lockdown command.');
    }
  };

  if (!shieldVerified) {
    return (
      <div className="dashboard-wrapper">
        <OtpGate
          actionType="active_shield"
          title="Active Shield — Email OTP Required"
          description="Verify your identity via email OTP before accessing live honeypot telemetry and containment controls."
          apiBase={apiBase}
          buttonLabel="Unlock Active Shield"
          onVerified={(_, actTok) => {
            setActionToken(actTok || '');
            setShieldVerified(true);
          }}
        />
      </div>
    );
  }

  if (showLockdownOtp) {
    return (
      <div className="dashboard-wrapper">
        <OtpGate
          actionType="manual_lockdown"
          title={pendingLockdownState ? 'Confirm Manual System Lockdown (OTP)' : 'Release System Lockdown (OTP)'}
          description="This critical containment action requires a fresh Email OTP."
          warningDetails={
            pendingLockdownState
              ? 'What happens on Manual System Lockdown: (1) Revokes endpoint agent permission & halts telemetry stream, (2) Marks host isolated in SOC database, (3) Logs a CRITICAL incident in Alerts & Audit Log, (4) Emails an emergency lockdown notice.'
              : 'Releasing lockdown restores endpoint agent authorization and records the action in the audit log.'
          }
          apiBase={apiBase}
          buttonLabel={pendingLockdownState ? 'Confirm & Activate Lockdown' : 'Confirm & Release Lockdown'}
          onVerified={(otpCode) => executeLockdownWithOtp(otpCode)}
          onCancel={() => setShowLockdownOtp(false)}
        />
      </div>
    );
  }

  const lockdownActive = Boolean(statusData.lockdown_active);

  return (
    <div className="dashboard-wrapper">
      {statusMsg && (
        <div style={{
          background: 'rgba(37, 99, 235, 0.1)',
          border: '1px solid var(--primary)',
          color: 'var(--primary-bright)',
          padding: '12px 16px',
          borderRadius: 6,
          fontSize: '0.84rem',
          fontWeight: 600,
        }}>
          {statusMsg}
        </div>
      )}

      {lockdownActive && (
        <div style={{
          background: 'rgba(220, 38, 38, 0.1)',
          border: '1px solid var(--danger)',
          padding: '16px 24px',
          display: 'flex',
          alignItems: 'center',
          gap: 16,
          fontSize: '0.82rem',
          fontWeight: 700,
          color: 'var(--danger)',
          borderRadius: 6,
        }}>
          <ShieldAlert size={20} />
          LOCKDOWN ACTIVE — ENDPOINT AGENT ISOLATED &amp; CRITICAL INCIDENT LOGGED
          <button
            style={{
              marginLeft: 'auto',
              background: 'var(--bg-card)',
              border: '1px solid var(--danger)',
              color: 'var(--danger)',
              padding: '6px 14px',
              borderRadius: 4,
              cursor: 'pointer',
              fontSize: '0.75rem',
              fontWeight: 700,
            }}
            onClick={() => { setPendingLockdownState(false); setShowLockdownOtp(true); }}
          >
            DEACTIVATE (OTP)
          </button>
        </div>
      )}

      <div className="active-shield-grid">
        {/* Main Real-Time Status */}
        <div className="card shield-main">
          <div className="shield-header">
            {lockdownActive ? <ShieldAlert size={40} color="var(--danger)" /> : <ShieldCheck size={40} color="var(--primary)" />}
            <div>
              <h2 style={{ color: lockdownActive ? 'var(--danger)' : 'var(--primary-bright)', display: 'flex', alignItems: 'center', gap: 10 }}>
                {lockdownActive ? 'LOCKDOWN ACTIVE' : statusData.agent_online ? 'Active Shield: ONLINE' : 'Active Shield: STANDBY'}
                <button
                  onClick={fetchShieldStatus}
                  title="Refresh real-time status"
                  style={{ color: 'var(--primary)', display: 'inline-flex', alignItems: 'center' }}
                >
                  <RefreshCw size={15} />
                </button>
              </h2>
              <p className="subtext">
                {statusData.monitored_folder
                  ? `Real-time protection monitoring: ${statusData.monitored_folder}`
                  : 'Real-time protection metrics synced directly from PostgreSQL and your endpoint agent.'}
              </p>
            </div>
          </div>

          <div className="shield-stats">
            <div className="stat-box">
              <Eye size={18} color="var(--primary)" />
              <span>Honeypots Active</span>
              <span style={{ fontSize: '1.4rem', fontWeight: 800, color: 'var(--primary-bright)' }}>{statusData.honeypots_active}</span>
            </div>
            <div className="stat-box">
              <Lock size={18} color="var(--danger)" />
              <span>Threats Flagged</span>
              <span style={{ fontSize: '1.4rem', fontWeight: 800, color: 'var(--danger)' }}>{statusData.threats_flagged}</span>
            </div>
          </div>
        </div>

        {/* Real-Time Honeypot Feed */}
        <div className="card glass-effect">
          <p className="section-label"><Eye size={12} /> Real-Time Honeypot Status</p>
          <p className="subtext">Live canary decoys deployed inside your active monitored folder.</p>
          <div className="honeypot-list">
            {statusData.honeypots.length === 0 ? (
              <div style={{ padding: 14, background: 'var(--bg-dark)', borderRadius: 6, color: 'var(--text-secondary)', fontSize: '0.8rem' }}>
                No canary decoys active yet. Connect the endpoint agent to arm canary traps in your target folder.
              </div>
            ) : (
              statusData.honeypots.map((h, i) => (
                <div key={i} className={`honey-item ${h.secure ? 'secure' : 'alert'}`}>
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{h.path}</span>
                  <span className="status" style={{ fontSize: '0.68rem', color: h.secure ? 'var(--primary-bright)' : 'var(--danger)', borderColor: h.secure ? 'var(--primary)' : 'var(--danger)' }}>
                    {h.status}
                  </span>
                </div>
              ))
            )}
          </div>
        </div>

        {/* Containment & Manual System Lockdown */}
        <div className="card glass-effect">
          <p className="section-label"><Zap size={12} /> Containment Controls</p>
          <div className="toggle-group" style={{ marginTop: 12 }}>
            <div className="toggle-item">
              <span>Auto-Isolate Host on Anomaly</span>
              <input type="checkbox" checked={autoIsolate} onChange={() => setAutoIsolate((v) => !v)} />
            </div>
            <div className="toggle-item">
              <span>Flag High-Entropy Modifications</span>
              <input type="checkbox" checked={killEntropy} onChange={() => setKillEntropy((v) => !v)} />
            </div>
          </div>

          <div style={{
            marginTop: 14,
            padding: '10px 12px',
            background: 'var(--bg-dark)',
            border: '1px solid var(--card-border)',
            borderRadius: 6,
            fontSize: '0.76rem',
            color: 'var(--text-secondary)',
            lineHeight: 1.5,
          }}>
            <strong style={{ color: 'var(--danger)' }}>What Manual System Lockdown does:</strong> Immediately revokes agent permission to isolate the host stream, records a CRITICAL security incident &amp; audit trail in PostgreSQL, and sends an emergency lockdown email (requires Email OTP).
          </div>

          <button
            className="btn-danger-large"
            onClick={() => { setPendingLockdownState(!lockdownActive); setShowLockdownOtp(true); }}
          >
            <span>{lockdownActive ? 'Deactivate Lockdown (OTP Required)' : 'Manual System Lockdown (OTP Required)'}</span>
          </button>
        </div>
      </div>
    </div>
  );
};

export default ActiveShield;
