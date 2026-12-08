import React, { useState, useRef, useEffect } from 'react';
import { Settings as SettingsIcon, Shield, Bell, Eye, Database, Trash2, User, FileText, Key } from 'lucide-react';
import { PasswordResetFlow } from './PasswordResetModal';

const Settings = ({ apiBase = '', userId, onNavigate }) => {
  const [telemetry, setTelemetry] = useState(false);
  const [remoteSupport, setRemoteSupport] = useState(false);
  const [autoUpdate, setAutoUpdate] = useState(true);
  const [emailAlerts, setEmailAlerts] = useState(true);
  const [dataRetention, setDataRetention] = useState('30');
  const [showAdminMenu, setShowAdminMenu] = useState(false);
  const [loading, setLoading] = useState(false);
  const [passwordStatus, setPasswordStatus] = useState(null);
  const [showResetBox, setShowResetBox] = useState(false);
  const [message, setMessage] = useState('');
  const [messageType, setMessageType] = useState('success');
  const messageTimeoutRef = useRef(null);

  const getToken = () => sessionStorage.getItem('jwtToken') || localStorage.getItem('jwtToken');

  useEffect(() => {
    const loadInitial = async () => {
      try {
        const token = getToken();
        if (!token) return;
        const headers = { Authorization: `Bearer ${token}` };

        const retRes = await fetch(`${apiBase}/api/admin/log-retention`, { headers });
        if (retRes.ok) {
          const data = await retRes.json();
          if (data.days) setDataRetention(String(data.days));
        }

        const pwRes = await fetch(`${apiBase}/api/password/status`, { headers });
        if (pwRes.ok) {
          setPasswordStatus(await pwRes.json());
        }
      } catch { /* ignore */ }
    };
    loadInitial();
  }, [apiBase]);

  useEffect(() => {
    if (message) {
      if (messageTimeoutRef.current) clearTimeout(messageTimeoutRef.current);
      messageTimeoutRef.current = setTimeout(() => {
        setMessage('');
        setMessageType('success');
      }, 4000);
    }
    return () => {
      if (messageTimeoutRef.current) clearTimeout(messageTimeoutRef.current);
    };
  }, [message]);

  const handleLogRetentionChange = async (e) => {
    const days = e.target.value;
    setDataRetention(days);
    setLoading(true);
    try {
      const token = getToken();
      const response = await fetch(`${apiBase}/api/admin/log-retention`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({ user_id: userId, days: parseInt(days, 10) }),
      });

      if (response.ok) {
        setMessage('Log retention updated successfully');
        setMessageType('success');
      } else {
        const err = await response.json().catch(() => ({}));
        setMessage(err.error || 'Failed to update log retention');
        setMessageType('error');
      }
    } catch {
      setMessage('Error updating log retention');
      setMessageType('error');
    } finally {
      setLoading(false);
    }
  };

  const handleClearAllData = async () => {
    if (!window.confirm('Are you sure you want to permanently erase all event logs and alerts? This cannot be undone.')) {
      return;
    }
    setLoading(true);
    try {
      const token = getToken();
      const response = await fetch(`${apiBase}/api/admin/clear-data`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({ user_id: userId }),
      });

      if (response.ok) {
        setMessage('All data cleared successfully');
        setMessageType('success');
      } else {
        const err = await response.json().catch(() => ({}));
        setMessage(err.error || 'Failed to clear data');
        setMessageType('error');
      }
    } catch {
      setMessage('Error clearing data');
      setMessageType('error');
    } finally {
      setLoading(false);
    }
  };

  const renderToggle = (checked, onToggle, activeColor = 'var(--primary)') => (
    <button
      type="button"
      onClick={onToggle}
      style={{
        background: checked ? activeColor : 'var(--bg-section)',
        border: '1px solid var(--card-border)',
        borderRadius: 20,
        width: 44,
        height: 24,
        position: 'relative',
        cursor: 'pointer',
        transition: 'all 0.25s ease',
        flexShrink: 0,
      }}
    >
      <span style={{
        position: 'absolute',
        top: 2,
        left: checked ? 21 : 2,
        width: 18,
        height: 18,
        background: checked ? '#ffffff' : 'var(--text-muted)',
        borderRadius: '50%',
        transition: 'all 0.25s ease',
      }} />
    </button>
  );

  return (
    <div className="dashboard-wrapper">
      {message && (
        <div style={{
          position: 'fixed',
          top: 20,
          right: 20,
          background: messageType === 'success' ? 'var(--primary)' : 'var(--danger)',
          color: '#ffffff',
          padding: '12px 20px',
          borderRadius: 6,
          zIndex: 1000,
          fontWeight: 600,
          boxShadow: '0 4px 12px rgba(0,0,0,0.2)',
        }}>
          {message}
        </div>
      )}

      <div className="card" style={{ maxWidth: 820, margin: '0 auto', width: '100%' }}>
        <div className="header-flex" style={{ borderBottom: '1px solid var(--card-border)', paddingBottom: 16, marginBottom: 24 }}>
          <h2 style={{ display: 'flex', alignItems: 'center', gap: 12, fontSize: '1.2rem', color: 'var(--text-primary)' }}>
            <SettingsIcon size={22} color="var(--primary)" />
            System Preferences
          </h2>

          <div style={{ position: 'relative' }}>
            <button
              onClick={() => setShowAdminMenu(!showAdminMenu)}
              style={{
                background: 'var(--primary)',
                color: '#ffffff',
                border: 'none',
                padding: '8px 16px',
                borderRadius: 6,
                cursor: 'pointer',
                fontWeight: 700,
                display: 'flex',
                alignItems: 'center',
                gap: 8,
                fontSize: '0.82rem',
              }}
            >
              <Shield size={16} />
              QUICK LINKS
            </button>

            {showAdminMenu && (
              <div style={{
                position: 'absolute',
                top: '100%',
                right: 0,
                background: 'var(--bg-card)',
                border: '1px solid var(--card-border)',
                borderRadius: 6,
                marginTop: 8,
                minWidth: 210,
                zIndex: 1000,
                boxShadow: '0 10px 25px rgba(15, 23, 42, 0.15)',
                overflow: 'hidden',
              }}>
                <button
                  onClick={() => { if (onNavigate) onNavigate('profile-settings'); setShowAdminMenu(false); }}
                  style={{
                    width: '100%',
                    padding: '12px 16px',
                    color: 'var(--text-primary)',
                    textAlign: 'left',
                    display: 'flex',
                    alignItems: 'center',
                    gap: 8,
                    borderBottom: '1px solid var(--card-border)',
                    fontSize: '0.86rem',
                    fontWeight: 600,
                  }}
                >
                  <User size={16} color="var(--primary)" /> Profile Settings
                </button>
                <button
                  onClick={() => { if (onNavigate) onNavigate('audit-log'); setShowAdminMenu(false); }}
                  style={{
                    width: '100%',
                    padding: '12px 16px',
                    color: 'var(--text-primary)',
                    textAlign: 'left',
                    display: 'flex',
                    alignItems: 'center',
                    gap: 8,
                    fontSize: '0.86rem',
                    fontWeight: 600,
                  }}
                >
                  <FileText size={16} color="var(--primary)" /> View Audit Log
                </button>
              </div>
            )}
          </div>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 28 }}>
          {/* Account Security & Mandatory 6-Month Password Reset */}
          <section>
            <h3 style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: '0.92rem', color: 'var(--primary-bright)', marginBottom: 12 }}>
              <Key size={18} />
              Account Security &amp; Password Reset
            </h3>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 14, background: 'var(--bg-dark)', border: '1px solid var(--card-border)', padding: 18, borderRadius: 8 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12 }}>
                <div>
                  <h4 style={{ fontSize: '0.95rem', color: 'var(--text-primary)', marginBottom: 4 }}>Mandatory 6-Month Password Rotation</h4>
                  <p style={{ fontSize: '0.82rem', color: 'var(--text-secondary)', margin: 0 }}>
                    {passwordStatus
                      ? `Password age: ${passwordStatus.age_days} days (${passwordStatus.days_remaining} days remaining before mandatory reset).`
                      : 'Passwords must be reset at least once every 6 months (180 days).'}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setShowResetBox((v) => !v)}
                  style={{
                    background: 'var(--primary)',
                    color: '#ffffff',
                    border: 'none',
                    padding: '8px 16px',
                    borderRadius: 6,
                    cursor: 'pointer',
                    fontWeight: 700,
                    fontSize: '0.82rem',
                    display: 'flex',
                    alignItems: 'center',
                    gap: 8,
                  }}
                >
                  <Key size={15} /> {showResetBox ? 'Close Reset Form' : 'Reset Password'}
                </button>
              </div>

              {showResetBox && (
                <div style={{ borderTop: '1px solid var(--card-border)', paddingTop: 16 }}>
                  <PasswordResetFlow
                    mode="authenticated"
                    accentColor="var(--primary)"
                    onSuccess={() => {
                      setShowResetBox(false);
                      setMessage('Password updated successfully! 6-month timer reset.');
                      setMessageType('success');
                      setPasswordStatus((prev) => (prev ? { ...prev, age_days: 0, days_remaining: 180, expired: false } : prev));
                    }}
                    onCancel={() => setShowResetBox(false)}
                  />
                </div>
              )}
            </div>
          </section>

          {/* Privacy & Permissions */}
          <section>
            <h3 style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: '0.92rem', color: 'var(--primary-bright)', marginBottom: 12 }}>
              <Eye size={18} />
              Privacy &amp; Permissions
            </h3>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 16, background: 'var(--bg-dark)', border: '1px solid var(--card-border)', padding: 18, borderRadius: 8 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
                <div>
                  <h4 style={{ fontSize: '0.95rem', color: 'var(--text-primary)', marginBottom: 4 }}>Telemetry Data Sharing</h4>
                  <p style={{ fontSize: '0.82rem', color: 'var(--text-secondary)', margin: 0 }}>Share anonymized threat analytics with the SelectShans SOC engine.</p>
                </div>
                {renderToggle(telemetry, () => setTelemetry(!telemetry))}
              </div>

              <div style={{ height: 1, background: 'var(--card-border)' }} />

              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
                <div>
                  <h4 style={{ fontSize: '0.95rem', color: 'var(--text-primary)', marginBottom: 4 }}>Remote Support Access</h4>
                  <p style={{ fontSize: '0.82rem', color: 'var(--text-secondary)', margin: 0 }}>Allow authorized administrators to inspect endpoint status for troubleshooting.</p>
                </div>
                {renderToggle(remoteSupport, () => setRemoteSupport(!remoteSupport), 'var(--danger)')}
              </div>
            </div>
          </section>

          {/* Threat Intelligence & Notifications */}
          <section>
            <h3 style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: '0.92rem', color: 'var(--primary-bright)', marginBottom: 12 }}>
              <Bell size={18} />
              Threat Intelligence &amp; Notifications
            </h3>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 16, background: 'var(--bg-dark)', border: '1px solid var(--card-border)', padding: 18, borderRadius: 8 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
                <div>
                  <h4 style={{ fontSize: '0.95rem', color: 'var(--text-primary)', marginBottom: 4 }}>Auto-Update Signatures</h4>
                  <p style={{ fontSize: '0.82rem', color: 'var(--text-secondary)', margin: 0 }}>Automatically apply updated ransomware extension and heuristic rules.</p>
                </div>
                {renderToggle(autoUpdate, () => setAutoUpdate(!autoUpdate))}
              </div>

              <div style={{ height: 1, background: 'var(--card-border)' }} />

              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
                <div>
                  <h4 style={{ fontSize: '0.95rem', color: 'var(--text-primary)', marginBottom: 4 }}>Email Alerts</h4>
                  <p style={{ fontSize: '0.82rem', color: 'var(--text-secondary)', margin: 0 }}>Receive OTPs, decryption keys, and critical alert reports directly in your inbox.</p>
                </div>
                {renderToggle(emailAlerts, () => setEmailAlerts(!emailAlerts))}
              </div>
            </div>
          </section>

          {/* Data Management */}
          <section>
            <h3 style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: '0.92rem', color: 'var(--primary-bright)', marginBottom: 12 }}>
              <Database size={18} />
              Data Management (Admin)
            </h3>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 16, background: 'var(--bg-dark)', border: '1px solid var(--card-border)', padding: 18, borderRadius: 8 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
                <div>
                  <h4 style={{ fontSize: '0.95rem', color: 'var(--text-primary)', marginBottom: 4 }}>Log Retention Period</h4>
                  <p style={{ fontSize: '0.82rem', color: 'var(--text-secondary)', margin: 0 }}>Number of days to retain historical correlation logs.</p>
                </div>
                <select
                  value={dataRetention}
                  onChange={handleLogRetentionChange}
                  disabled={loading}
                  style={{
                    background: 'var(--bg-card)',
                    color: 'var(--text-primary)',
                    border: '1px solid var(--card-border)',
                    padding: '6px 12px',
                    borderRadius: 6,
                    cursor: loading ? 'not-allowed' : 'pointer',
                    fontWeight: 600,
                  }}
                >
                  <option value="7">7 Days</option>
                  <option value="14">14 Days</option>
                  <option value="30">30 Days</option>
                  <option value="90">90 Days</option>
                </select>
              </div>

              <div style={{ height: 1, background: 'var(--card-border)' }} />

              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
                <div>
                  <h4 style={{ fontSize: '0.95rem', color: 'var(--danger)', marginBottom: 4 }}>Clear All Data</h4>
                  <p style={{ fontSize: '0.82rem', color: 'var(--text-secondary)', margin: 0 }}>Permanently erase all event logs and alerts from PostgreSQL.</p>
                </div>
                <button
                  onClick={handleClearAllData}
                  disabled={loading}
                  style={{
                    background: 'transparent',
                    border: '1px solid var(--danger)',
                    color: 'var(--danger)',
                    padding: '7px 16px',
                    borderRadius: 6,
                    cursor: loading ? 'not-allowed' : 'pointer',
                    fontWeight: 700,
                    fontSize: '0.82rem',
                    display: 'flex',
                    alignItems: 'center',
                    gap: 8,
                  }}
                >
                  <Trash2 size={14} /> PURGE
                </button>
              </div>
            </div>
          </section>
        </div>
      </div>
    </div>
  );
};

export default Settings;
