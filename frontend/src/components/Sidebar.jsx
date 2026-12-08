import React from 'react';
import { LayoutDashboard, UploadCloud, ShieldCheck, Settings, LogOut, Database, Lock, Zap, Terminal, Mail } from 'lucide-react';

const Sidebar = ({ activeTab, setActiveTab, onLogout, onRequestShikikan }) => {
  const menuItems = [
    { id: 'dashboard', label: 'Threat Dashboard', icon: <LayoutDashboard size={18} /> },
    { id: 'upload', label: 'Analysis Lab', icon: <UploadCloud size={18} /> },
    { id: 'logs', label: 'Sysmon Logs', icon: <Database size={18} /> },
    { id: 'protection', label: 'Active Shield', icon: <ShieldCheck size={18} /> },
    { id: 'encryption', label: 'Encryption Lab', icon: <Lock size={18} /> },
    { id: 'soar', label: 'SOAR Panel', icon: <Zap size={18} /> },
  ];

  return (
    <aside className="sidebar">
      <div className="sidebar-logo">
        <ShieldCheck color="var(--primary-bright)" size={28} />
        <h2>SelectShans</h2>
      </div>

      <nav className="sidebar-nav">
        {menuItems.map((item) => (
          <div
            key={item.id}
            className={`nav-item ${activeTab === item.id ? 'active' : ''}`}
            onClick={() => setActiveTab(item.id)}
          >
            {item.icon}
            <span>{item.label}</span>
            {item.id === 'encryption' && (
              <span style={{
                marginLeft: 'auto',
                fontSize: '0.55rem',
                fontWeight: 700,
                letterSpacing: 1,
                color: 'var(--danger)',
                border: '1px solid var(--danger)',
                padding: '1px 5px',
                borderRadius: 3,
                fontFamily: 'JetBrains Mono, monospace',
              }}>LAB</span>
            )}
          </div>
        ))}
      </nav>

      <div className="sidebar-footer">
        <div style={{ padding: '10px 20px', fontSize: '0.65rem', textTransform: 'uppercase', color: 'var(--text-muted)', letterSpacing: 1, marginTop: 10 }}>
          Advanced Access
        </div>
        <div
          className={`nav-item ${activeTab === 'beta' ? 'active' : ''}`}
          onClick={() => setActiveTab('beta')}
          style={{ borderLeft: '3px solid var(--danger)' }}
        >
          <Terminal size={18} color="var(--danger)" />
          <span style={{ color: 'var(--danger)' }}>GHOST - Shiki-kan</span>
        </div>
        
        <div
          className="nav-item"
          onClick={onRequestShikikan}
          style={{
            borderLeft: '3px solid var(--request-orange)',
            paddingLeft: 18,
            marginTop: 4,
            marginBottom: 10,
            background: 'rgba(234, 88, 12, 0.1)',
            borderRadius: '4px',
          }}
        >
          <Mail size={14} color="#ea580c" />
          <span style={{ color: '#ea580c', fontSize: '0.78rem', fontWeight: 700, textTransform: 'uppercase' }}>Request Access</span>
        </div>
        
        <div
          className={`nav-item ${activeTab === 'settings' ? 'active' : ''}`}
          onClick={() => setActiveTab('settings')}
        >
          <Settings size={18} />
          <span>Settings</span>
        </div>
        <div className="nav-item logout" onClick={onLogout}>
          <LogOut size={18} />
          <span>Logout</span>
        </div>
      </div>
    </aside>
  );
};

export default Sidebar;
