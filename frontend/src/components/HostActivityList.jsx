import React, { useState, useEffect } from 'react';
import { RefreshCw, Mail, Activity, Folder, CheckCircle } from 'lucide-react';

const HostActivityList = ({ userId, apiBase = '' }) => {
  const [activities, setActivities] = useState([]);
  const [loading, setLoading] = useState(true);
  const [detectorActive, setDetectorActive] = useState(false);

  const getToken = () => sessionStorage.getItem('jwtToken') || localStorage.getItem('jwtToken');

  const fetchActivities = async () => {
    try {
      const storedUserId = sessionStorage.getItem('userId') || localStorage.getItem('userId') || userId || '';
      const token = getToken();
      const headers = token ? { Authorization: `Bearer ${token}` } : {};
      const response = await fetch(`${apiBase}/api/detector/activities?user_id=${storedUserId}`, { headers });
      if (response.ok) {
        const data = await response.json();
        setActivities(Array.isArray(data) ? data : []);
      }
    } catch (error) {
      console.error('Error fetching detector activities:', error);
    } finally {
      setLoading(false);
    }
  };

  const checkStatus = async () => {
    try {
      const storedUserId = sessionStorage.getItem('userId') || localStorage.getItem('userId') || userId || '';
      const token = getToken();
      const headers = token ? { Authorization: `Bearer ${token}` } : {};
      const res = await fetch(`${apiBase}/api/detector/status?user_id=${storedUserId}`, { headers });
      if (res.ok) {
        const data = await res.json();
        setDetectorActive(Boolean(data.active));
      }
    } catch (err) {
      console.error('Error checking detector status:', err);
    }
  };

  useEffect(() => {
    fetchActivities();
    checkStatus();
    const interval = setInterval(() => {
      fetchActivities();
      checkStatus();
    }, 3000);
    return () => clearInterval(interval);
  }, [userId, apiBase]);

  const getSeverityBadge = (sev) => {
    const s = (sev || 'MEDIUM').toUpperCase();
    if (s === 'CRITICAL' || s === 'HIGH') {
      return (
        <span style={{
          background: 'rgba(220, 38, 38, 0.14)',
          border: '1px solid var(--danger)',
          color: 'var(--danger)',
          padding: '2px 8px',
          borderRadius: 4,
          fontWeight: 700,
          fontSize: '0.7rem',
        }}>
          {s}
        </span>
      );
    }
    return (
      <span style={{
        background: 'rgba(37, 99, 235, 0.12)',
        border: '1px solid var(--primary)',
        color: 'var(--primary-bright)',
        padding: '2px 8px',
        borderRadius: 4,
        fontWeight: 700,
        fontSize: '0.7rem',
      }}>
        {s}
      </span>
    );
  };

  const formatEventName = (str) => (!str ? 'Anomalous Event' : str.replace(/_/g, ' ').replace(/\b\w/g, (l) => l.toUpperCase()));

  const formatTime = (ts) => {
    if (!ts) return 'N/A';
    try {
      const d = new Date(ts);
      return `${d.toISOString().slice(0, 10)} ${d.toTimeString().slice(0, 8)}`;
    } catch {
      return String(ts);
    }
  };

  return (
    <div className="card" style={{ background: 'var(--bg-card)', border: '1px solid var(--card-border)', marginTop: 8 }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 16, paddingBottom: 12, borderBottom: '1px solid var(--card-border)' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <Activity size={20} color="var(--primary)" />
          <h3 style={{ margin: 0, fontSize: '0.98rem', color: 'var(--text-primary)', fontFamily: 'JetBrains Mono, monospace' }}>
            Endpoint Agent — Live Activity Stream
          </h3>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <span style={{
            padding: '3px 10px',
            borderRadius: 12,
            fontSize: '0.72rem',
            fontFamily: 'JetBrains Mono, monospace',
            background: detectorActive ? 'rgba(37, 99, 235, 0.12)' : 'rgba(220, 38, 38, 0.1)',
            border: detectorActive ? '1px solid var(--primary)' : '1px solid var(--danger)',
            color: detectorActive ? 'var(--primary-bright)' : 'var(--danger)',
            display: 'flex',
            alignItems: 'center',
            gap: 6,
            fontWeight: 700,
          }}>
            <span style={{ width: 6, height: 6, borderRadius: '50%', background: detectorActive ? 'var(--primary-bright)' : 'var(--danger)' }} />
            {detectorActive ? 'Agent Connected' : 'Agent Offline'}
          </span>

          <button
            onClick={fetchActivities}
            style={{
              background: 'transparent',
              border: '1px solid var(--primary)',
              color: 'var(--primary-bright)',
              padding: '4px 10px',
              borderRadius: 4,
              cursor: 'pointer',
              display: 'flex',
              alignItems: 'center',
              gap: 6,
              fontSize: '0.75rem',
              fontFamily: 'JetBrains Mono, monospace',
              fontWeight: 600,
            }}
          >
            <RefreshCw size={13} /> Refresh
          </button>
        </div>
      </div>

      <p style={{ color: 'var(--text-secondary)', fontSize: '0.82rem', marginBottom: 16, marginTop: 0 }}>
        Real-time pre-encryption telemetry streamed from the FolderGuard endpoint agent protecting your selected folder.
      </p>

      {loading ? (
        <p style={{ color: 'var(--text-muted)', textAlign: 'center', padding: '24px 0' }}>Loading host activities...</p>
      ) : activities.length === 0 ? (
        <div style={{ padding: '24px', textAlign: 'center', background: 'var(--bg-dark)', borderRadius: 6, border: '1px solid var(--card-border)' }}>
          <CheckCircle size={32} color="var(--primary)" style={{ margin: '0 auto 8px auto' }} />
          <p style={{ margin: 0, color: 'var(--text-primary)', fontSize: '0.88rem', fontWeight: 600 }}>No Anomalous Behavior Flagged Yet</p>
          <p style={{ margin: '4px 0 0 0', color: 'var(--text-secondary)', fontSize: '0.78rem' }}>Connect the endpoint agent above to begin continuous folder monitoring.</p>
        </div>
      ) : (
        <div style={{ overflowX: 'auto' }}>
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '0.78rem', fontFamily: 'JetBrains Mono, monospace' }}>
            <thead>
              <tr style={{ background: 'var(--bg-section)', color: 'var(--primary-bright)', textAlign: 'left', borderBottom: '1px solid var(--card-border)' }}>
                <th style={{ padding: '8px 10px' }}>Timestamp</th>
                <th style={{ padding: '8px 10px' }}>Anomalous Event</th>
                <th style={{ padding: '8px 10px' }}>Monitored Directory / File</th>
                <th style={{ padding: '8px 10px' }}>Severity</th>
                <th style={{ padding: '8px 10px' }}>Action Executed</th>
                <th style={{ padding: '8px 10px' }}>Email Alert</th>
              </tr>
            </thead>
            <tbody>
              {activities.map((act, idx) => {
                const isCritical = ['CRITICAL', 'HIGH'].includes((act.severity || '').toUpperCase());
                return (
                  <tr key={act.id || idx} style={{ borderBottom: '1px solid var(--card-border)', background: idx % 2 === 0 ? 'transparent' : 'var(--bg-dark)' }}>
                    <td style={{ padding: '8px 10px', color: 'var(--text-secondary)', whiteSpace: 'nowrap' }}>{formatTime(act.created_at)}</td>
                    <td style={{ padding: '8px 10px' }}>
                      <div style={{ color: isCritical ? 'var(--danger)' : 'var(--primary-bright)', fontWeight: 700 }}>{formatEventName(act.event_type)}</div>
                      <div style={{ color: 'var(--text-muted)', fontSize: '0.7rem' }}>Proc: {act.process_name || 'unknown'}</div>
                    </td>
                    <td style={{ padding: '8px 10px', color: 'var(--text-primary)' }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                        <Folder size={14} color="var(--primary)" style={{ flexShrink: 0 }} />
                        <span>{act.directory} {act.target_file ? `(${act.target_file})` : ''}</span>
                      </div>
                      {act.details && (
                        <div style={{ fontSize: '0.7rem', color: 'var(--text-secondary)', marginTop: 4, maxWidth: 360, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={act.details}>
                          {act.details}
                        </div>
                      )}
                    </td>
                    <td style={{ padding: '8px 10px' }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                        {getSeverityBadge(act.severity)}
                        <span style={{ fontSize: '0.72rem', color: 'var(--text-secondary)', fontWeight: 600 }}>{act.score || 0}/100</span>
                      </div>
                    </td>
                    <td style={{ padding: '8px 10px', color: 'var(--text-primary)' }}>{act.action_taken || 'Flagged by Agent'}</td>
                    <td style={{ padding: '8px 10px' }}>
                      {isCritical ? (
                        <span style={{ color: 'var(--primary-bright)', display: 'inline-flex', alignItems: 'center', gap: 4, fontWeight: 600 }}>
                          <Mail size={14} /> Dispatched
                        </span>
                      ) : (
                        <span style={{ color: 'var(--text-muted)' }}>Logged</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};

export default HostActivityList;
