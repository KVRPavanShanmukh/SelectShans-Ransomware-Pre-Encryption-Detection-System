import React, { useState, useEffect } from 'react';
import { Database, Search, Radio } from 'lucide-react';
import { API_URL } from '../config';

const SYSMON_TEMPLATES = [
  { id: 11, type: 'FileRename', process: 'unknown.exe', target: 'C:/Users/Docs/finances.locked', alert: 'CRITICAL' },
  { id: 1, type: 'ProcessCreate', process: 'cmd.exe', target: 'N/A', alert: 'medium' },
  { id: 13, type: 'RegistrySet', process: 'svchost.exe', target: 'HKLM/Run/Malware', alert: 'high' },
  { id: 3, type: 'NetworkConn', process: 'powershell.exe', target: '185.220.101.47:443', alert: 'high' },
  { id: 17, type: 'PipeCreated', process: 'unknown.exe', target: '\\pipe\\ransomware', alert: 'CRITICAL' },
  { id: 1, type: 'ProcessCreate', process: 'notepad.exe', target: 'N/A', alert: 'medium' },
];

const generateDemoLog = () => {
  const template = SYSMON_TEMPLATES[Math.floor(Math.random() * SYSMON_TEMPLATES.length)];
  const now = new Date();
  return {
    ...template,
    time: `${now.getHours().toString().padStart(2, '0')}:${now.getMinutes().toString().padStart(2, '0')}:${now.getSeconds().toString().padStart(2, '0')}.${Math.floor(Math.random() * 999)}`,
    idCounter: Math.random(),
  };
};

const mapActivityToSysmon = (act) => {
  const ev = (act.event_type || '').toLowerCase();
  let sysmonId = 11;
  if (ev.includes('delete')) sysmonId = 23;
  else if (ev.includes('rename') || ev.includes('canary')) sysmonId = 2;
  else if (ev.includes('entropy') || ev.includes('modif')) sysmonId = 11;

  const ts = act.created_at ? new Date(act.created_at).toTimeString().slice(0, 8) : 'Live';
  return {
    idCounter: act.id || Math.random(),
    time: ts,
    id: sysmonId,
    type: act.event_type || 'FileEvent',
    process: act.process_name || 'FolderGuard-Agent',
    target: `${act.directory || ''}${act.target_file ? `/${act.target_file}` : ''}`,
    alert: (act.severity || 'MEDIUM').toUpperCase(),
  };
};

const SysmonLogs = ({ userId, apiBase = API_URL }) => {
  const [filter, setFilter] = useState('');
  const [agentActive, setAgentActive] = useState(false);
  const [activeLogs, setActiveLogs] = useState([]);
  const [demoEnabled, setDemoEnabled] = useState(true);
  const [demoLogs, setDemoLogs] = useState(() => Array.from({ length: 6 }, generateDemoLog));

  const getToken = () => sessionStorage.getItem('jwtToken') || localStorage.getItem('jwtToken');

  useEffect(() => {
    const pollActive = async () => {
      try {
        const uid = sessionStorage.getItem('userId') || localStorage.getItem('userId') || userId || '';
        const token = getToken();
        if (!token) return;
        const headers = { Authorization: `Bearer ${token}` };

        const statusRes = await fetch(`${apiBase}/api/detector/status?user_id=${uid}`, { headers });
        if (statusRes.ok) {
          const st = await statusRes.json();
          setAgentActive(Boolean(st.active));
        }

        const actRes = await fetch(`${apiBase}/api/detector/activities?user_id=${uid}`, { headers });
        if (actRes.ok) {
          const rows = await actRes.json();
          if (Array.isArray(rows)) {
            setActiveLogs(rows.map(mapActivityToSysmon));
          }
        }
      } catch { /* ignore polling error */ }
    };

    pollActive();
    const interval = setInterval(pollActive, 3000);
    return () => clearInterval(interval);
  }, [userId, apiBase]);

  useEffect(() => {
    if (!demoEnabled) return;
    const interval = setInterval(() => {
      setDemoLogs((prev) => [generateDemoLog(), ...prev].slice(0, 25));
    }, 3000);
    return () => clearInterval(interval);
  }, [demoEnabled]);

  const filterFn = (log) =>
    filter === '' ||
    String(log.id).includes(filter) ||
    log.process.toLowerCase().includes(filter.toLowerCase()) ||
    log.type.toLowerCase().includes(filter.toLowerCase()) ||
    log.target.toLowerCase().includes(filter.toLowerCase());

  const filteredActive = activeLogs.filter(filterFn);
  const filteredDemo = demoLogs.filter(filterFn);

  return (
    <div className="dashboard-wrapper">
      {/* PART 1: ACTIVE MODE (REAL-TIME AGENT CORRELATION) */}
      <div className="card log-card">
        <div className="header-flex" style={{ flexWrap: 'wrap', gap: 12 }}>
          <h3 style={{ display: 'flex', alignItems: 'center', gap: 10, fontSize: '0.85rem', fontWeight: 700, letterSpacing: '1.5px', textTransform: 'uppercase' }}>
            <Database size={18} color="var(--primary)" />
            Sysmon Correlation Engine — Active Mode
            <span style={{
              fontSize: '0.68rem',
              color: agentActive ? '#ffffff' : 'var(--danger)',
              background: agentActive ? 'var(--primary)' : 'rgba(220, 38, 38, 0.1)',
              border: agentActive ? '1px solid var(--primary)' : '1px solid var(--danger)',
              padding: '2px 8px',
              borderRadius: 4,
              display: 'inline-flex',
              alignItems: 'center',
              gap: 5,
            }}>
              <Radio size={11} />
              {agentActive ? 'ACTIVE MODE ENABLED (LOCAL AGENT)' : 'STANDBY (START LOCAL AGENT)'}
            </span>
          </h3>

          <div className="search-bar">
            <Search size={14} color="var(--text-secondary)" />
            <input
              type="text"
              placeholder="Filter Active & Demo logs..."
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            />
          </div>
        </div>

        <table className="log-table">
          <thead>
            <tr>
              <th>Time</th>
              <th>Event ID</th>
              <th>Type</th>
              <th>Source Process</th>
              <th>Target Path</th>
              <th>Risk Level</th>
            </tr>
          </thead>
          <tbody>
            {!agentActive && filteredActive.length === 0 ? (
              <tr>
                <td colSpan={6} style={{ textAlign: 'center', color: 'var(--text-secondary)', padding: 32, fontSize: '0.82rem' }}>
                  Active Mode activates automatically once your local FolderGuard endpoint agent is connected.
                </td>
              </tr>
            ) : filteredActive.length === 0 ? (
              <tr>
                <td colSpan={6} style={{ textAlign: 'center', color: 'var(--text-secondary)', padding: 32, fontSize: '0.82rem' }}>
                  Agent connected — awaiting file system anomalies in the monitored folder.
                </td>
              </tr>
            ) : (
              filteredActive.map((log) => (
                <tr key={log.idCounter} className={log.alert === 'CRITICAL' ? 'danger-row' : ''}>
                  <td className="mono">{log.time}</td>
                  <td style={{ fontWeight: 700 }}>{log.id}</td>
                  <td>{log.type}</td>
                  <td style={{ fontWeight: 600 }}>{log.process}</td>
                  <td className="mono">{log.target}</td>
                  <td>
                    <span className={`badge ${log.alert.toLowerCase()}`}>{log.alert}</span>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {/* PART 2: DEMO MODE (BOTTOM SIMULATION SECTION) */}
      <div className="card log-card">
        <div className="header-flex" style={{ flexWrap: 'wrap', gap: 12 }}>
          <h3 style={{ display: 'flex', alignItems: 'center', gap: 10, fontSize: '0.85rem', fontWeight: 700, letterSpacing: '1.5px', textTransform: 'uppercase' }}>
            <Database size={18} color="var(--primary)" />
            Sysmon Correlation Engine — Demo Mode
            <span style={{
              fontSize: '0.68rem',
              color: 'var(--primary-bright)',
              background: 'rgba(37, 99, 235, 0.1)',
              border: '1px solid var(--primary)',
              padding: '2px 8px',
              borderRadius: 4,
            }}>
              DEMO STREAM
            </span>
          </h3>

          <button
            type="button"
            onClick={() => setDemoEnabled((v) => !v)}
            style={{
              background: demoEnabled ? 'var(--primary)' : 'var(--bg-dark)',
              color: demoEnabled ? '#ffffff' : 'var(--text-primary)',
              border: '1px solid var(--primary)',
              padding: '5px 12px',
              borderRadius: 4,
              fontSize: '0.75rem',
              fontWeight: 700,
              cursor: 'pointer',
            }}
          >
            {demoEnabled ? 'Pause Demo Stream' : 'Resume Demo Stream'}
          </button>
        </div>

        <table className="log-table">
          <thead>
            <tr>
              <th>Time</th>
              <th>Event ID</th>
              <th>Type</th>
              <th>Source Process</th>
              <th>Target Path</th>
              <th>Risk Level</th>
            </tr>
          </thead>
          <tbody>
            {filteredDemo.length === 0 ? (
              <tr>
                <td colSpan={6} style={{ textAlign: 'center', color: 'var(--text-secondary)', padding: 32, fontSize: '0.8rem' }}>
                  NO MATCHING DEMO LOG ENTRIES
                </td>
              </tr>
            ) : (
              filteredDemo.map((log) => (
                <tr key={log.idCounter} className={log.alert === 'CRITICAL' ? 'danger-row' : ''}>
                  <td className="mono">{log.time}</td>
                  <td style={{ fontWeight: 700 }}>{log.id}</td>
                  <td>{log.type}</td>
                  <td style={{ fontWeight: 600 }}>{log.process}</td>
                  <td className="mono">{log.target}</td>
                  <td>
                    <span className={`badge ${log.alert.toLowerCase()}`}>{log.alert}</span>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};

export default SysmonLogs;
