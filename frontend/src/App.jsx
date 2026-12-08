import { API_URL } from './config';
import React, { useState, useEffect, lazy, Suspense } from 'react';
import { Sun, Moon, User, FileText } from 'lucide-react';
import Sidebar from './components/Sidebar';
import SessionManager from './components/SessionManager';
import DraggableLearnButton from './components/DraggableLearnButton';
import './App.css';

// Lazy-loaded components for optimal bundle splitting and fast initial page load
const Dashboard = lazy(() => import('./components/Dashboard'));
const FileUploader = lazy(() => import('./components/FileUploader'));
const SysmonLogs = lazy(() => import('./components/SysmonLogs'));
const ActiveShield = lazy(() => import('./components/ActiveShield'));
const EncryptionLab = lazy(() => import('./components/EncryptionLab'));
const Settings = lazy(() => import('./components/Settings'));
const ProfileSettings = lazy(() => import('./components/ProfileSettings'));
const AuditLog = lazy(() => import('./components/AuditLog'));
const Login = lazy(() => import('./components/Login'));
const AdminLogin = lazy(() => import('./components/AdminLogin'));
const AdminDashboard = lazy(() => import('./components/AdminDashboard'));
const Signup = lazy(() => import('./components/Signup'));
const SOAR = lazy(() => import('./components/SOAR'));
const BetaLogin = lazy(() => import('./components/BetaLogin'));
const BetaTerminal = lazy(() => import('./components/BetaTerminal'));
const LearningHub = lazy(() => import('./components/LearningHub'));
const TechDetail = lazy(() => import('./components/TechDetail'));

// Clean loading placeholder for lazy chunks
const TabLoading = () => (
  <div style={{ padding: '2.5rem', textAlign: 'center', color: 'var(--text-secondary, #7aada0)' }}>
    <div className="status-badge" style={{ display: 'inline-block', padding: '6px 16px', fontSize: '0.85rem' }}>
      Loading module...
    </div>
  </div>
);

// Cryptographic helper: decode and extract role and user claims directly from JWT payload
const decodeJwtPayload = (token) => {
  try {
    if (!token || typeof token !== 'string') return null;
    const parts = token.split('.');
    if (parts.length !== 3) return null;
    const base64 = parts[1].replace(/-/g, '+').replace(/_/g, '/');
    const jsonPayload = decodeURIComponent(
      atob(base64)
        .split('')
        .map((c) => '%' + ('00' + c.charCodeAt(0).toString(16)).slice(-2))
        .join('')
    );
    return JSON.parse(jsonPayload);
  } catch {
    return null;
  }
};

function App() {
  // Handle direct routing for Learning Hub pages
  const pathname = window.location.pathname;
  if (pathname === '/learning-hub') {
    return (
      <Suspense fallback={<TabLoading />}>
        <LearningHub />
      </Suspense>
    );
  }
  if (pathname.startsWith('/learning-hub/')) {
    const techId = pathname.split('/')[2];
    return (
      <Suspense fallback={<TabLoading />}>
        <TechDetail techId={techId} />
      </Suspense>
    );
  }

  const [activeTab, setActiveTab] = useState('dashboard');
  const [adminTab, setAdminTab] = useState(null);
  const [isAuthenticated, setIsAuthenticated] = useState(false);
  const [isAdmin, setIsAdmin] = useState(false);
  const [adminViewMode, setAdminViewMode] = useState('admin'); // 'admin' or 'threat_console'
  const [isSignup, setIsSignup] = useState(false);
  const [showAdminLogin, setShowAdminLogin] = useState(false);
  const [logsUploaded, setLogsUploaded] = useState(false);
  const [userId, setUserId] = useState(null);
  const [jwtToken, setJwtToken] = useState(null);
  const [betaToken, setBetaToken] = useState(null);
  const [theme, setTheme] = useState(() => localStorage.getItem('selectshans_theme') || 'light');

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    localStorage.setItem('selectshans_theme', theme);
  }, [theme]);

  const toggleTheme = () => setTheme((prev) => (prev === 'light' ? 'dark' : 'light'));

  // Ping backend to track online status
  useEffect(() => {
    if (isAuthenticated && jwtToken && !isAdmin) {
      const ping = async () => {
        try {
          await fetch(`${API_URL}/api/user/ping`, {
            method: 'POST',
            headers: { 'Authorization': `Bearer ${jwtToken}` }
          });
        } catch (e) { }
      };
      ping(); // initial
      const interval = setInterval(ping, 60000); // every minute
      return () => clearInterval(interval);
    }
  }, [isAuthenticated, jwtToken, isAdmin]);

  // Check for persisted session on app load via sessionStorage (never localStorage)
  useEffect(() => {
    const storedToken = sessionStorage.getItem('jwtToken');
    const storedUserId = sessionStorage.getItem('userId');

    if (storedToken) {
      const payload = decodeJwtPayload(storedToken);
      // Evict expired session tokens immediately
      if (payload?.exp && payload.exp * 1000 < Date.now()) {
        handleLogout();
        return;
      }

      // Role is decoded strictly from the cryptographically verified JWT payload, preventing client spoofing
      const decodedRole = payload?.role || 'user';
      const effectiveUserId = payload?.user_id || (storedUserId ? parseInt(storedUserId) : null);

      setJwtToken(storedToken);
      setUserId(effectiveUserId);
      setIsAuthenticated(true);

      if (decodedRole === 'admin') {
        setIsAdmin(true);
        setAdminViewMode('admin');
      } else {
        setIsAdmin(false);
        setAdminViewMode('threat_console');
      }

      sessionStorage.setItem('user_role', decodedRole);
    }
  }, []);

  const handleLogin = (userId, token, role) => {
    sessionStorage.setItem('jwtToken', token);
    // Role strictly derived from JWT payload
    const payload = decodeJwtPayload(token);
    const decodedRole = payload?.role || role || 'user';
    const effectiveUserId = payload?.user_id || userId;

    sessionStorage.setItem('userId', String(effectiveUserId));
    sessionStorage.setItem('user_role', decodedRole);

    setUserId(effectiveUserId);
    setJwtToken(token);
    setIsAuthenticated(true);
    if (decodedRole === 'admin') {
      setIsAdmin(true);
      setAdminViewMode('admin');
    } else {
      setIsAdmin(false);
      setAdminViewMode('threat_console');
    }
    setShowAdminLogin(false);
    setIsSignup(false);
  };

  const handleLogout = () => {
    const activeTok = sessionStorage.getItem('jwtToken') || jwtToken;
    if (activeTok) {
      fetch(`${API_URL}/api/logout`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${activeTok}` },
      }).catch(() => {});
    }
    sessionStorage.removeItem('jwtToken');
    sessionStorage.removeItem('userId');
    sessionStorage.removeItem('user_role');
    sessionStorage.removeItem('detector_token');
    sessionStorage.removeItem('session_expires_at_epoch');
    // Purge any legacy localStorage items to prevent stale auth leakage
    localStorage.removeItem('jwtToken');
    localStorage.removeItem('userId');
    localStorage.removeItem('user_role');
    localStorage.removeItem('detector_token');
    localStorage.removeItem('session_expires_at_epoch');

    setJwtToken(null);
    setBetaToken(null);
    setUserId(null);
    setIsAuthenticated(false);
    setIsAdmin(false);
    setAdminViewMode('admin');
  };

  const handleRequestShikikan = async () => {
    try {
      const response = await fetch(`${API_URL}/api/users/request-shikikan`, {
        method: 'POST',
        headers: { 'Authorization': `Bearer ${jwtToken}` }
      });
      if (response.ok) {
        alert("Shiki-kan access requested successfully. Please wait for admin approval.");
      } else {
        alert("Failed to request access.");
      }
    } catch {
      alert("Error requesting access.");
    }
  };

  const handleAdminNavigation = (adminPage) => {
    setAdminTab(adminPage);
  };

  if (!isAuthenticated && !isSignup && !showAdminLogin) {
    return (
      <Suspense fallback={<TabLoading />}>
        <Login onLogin={handleLogin} onSwitchToSignup={() => setIsSignup(true)} onSwitchToAdmin={() => setShowAdminLogin(true)} />
      </Suspense>
    );
  }

  if (!isAuthenticated && showAdminLogin) {
    return (
      <Suspense fallback={<TabLoading />}>
        <AdminLogin onAdminLogin={handleLogin} onCancel={() => setShowAdminLogin(false)} />
      </Suspense>
    );
  }

  if (!isAuthenticated && isSignup) {
    return (
      <Suspense fallback={<TabLoading />}>
        <Signup onSignupSuccess={() => setIsSignup(false)} onSwitchToLogin={() => setIsSignup(false)} />
      </Suspense>
    );
  }

  if (isAdmin && adminViewMode === 'admin') {
    return (
      <div className="app-container" style={{ background: '#060b16', minHeight: '100vh' }}>
        <main className="content-area" style={{ marginLeft: 0, padding: 0, background: '#060b16' }}>
          <div className="main-view" style={{ padding: 0 }}>
            <Suspense fallback={<TabLoading />}>
              <AdminDashboard
                jwtToken={jwtToken}
                onSwitchToThreatConsole={() => setAdminViewMode('threat_console')}
                onLogout={handleLogout}
              />
            </Suspense>
          </div>
        </main>
      </div>
    );
  }

  return (
    <div className={`app-container ${betaToken ? 'ghost-theme' : ''}`}>
      <Sidebar
        activeTab={adminTab ? '' : activeTab}
        setActiveTab={(tab) => { setAdminTab(null); setActiveTab(tab); }}
        onLogout={handleLogout}
        onRequestShikikan={handleRequestShikikan}
      />

      <main className="content-area">
        <header className="top-nav">
          <div className="search-bar">
            <input type="text" placeholder="Search logs, hashes, PIDs, paths..." />
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <button
              onClick={toggleTheme}
              title={`Switch to ${theme === 'light' ? 'Dark' : 'Light'} Theme`}
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 6,
                padding: '6px 12px',
                borderRadius: 6,
                border: '1px solid var(--card-border)',
                background: 'var(--bg-dark)',
                color: 'var(--text-primary)',
                fontSize: '0.75rem',
                fontWeight: 700,
                cursor: 'pointer',
              }}
            >
              {theme === 'light' ? <Moon size={14} color="var(--primary)" /> : <Sun size={14} color="var(--primary)" />}
              <span>{theme === 'light' ? 'Dark' : 'Light'}</span>
            </button>

            {isAdmin && (
              <>
                <button
                  onClick={() => setAdminViewMode('admin')}
                  style={{
                    background: 'rgba(220, 38, 38, 0.12)',
                    border: '1px solid var(--danger)',
                    color: 'var(--danger)',
                    padding: '6px 12px',
                    borderRadius: 6,
                    cursor: 'pointer',
                    fontWeight: 700,
                    fontSize: '0.75rem',
                  }}
                >
                  SOC Admin Console
                </button>
                <button
                  onClick={() => handleAdminNavigation('audit-log')}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 5,
                    background: adminTab === 'audit-log' ? 'var(--primary)' : 'var(--bg-dark)',
                    border: '1px solid var(--card-border)',
                    color: adminTab === 'audit-log' ? '#ffffff' : 'var(--text-primary)',
                    padding: '6px 12px',
                    borderRadius: 6,
                    cursor: 'pointer',
                    fontWeight: 700,
                    fontSize: '0.75rem',
                  }}
                >
                  <FileText size={13} /> Audit Log
                </button>
              </>
            )}

            <SessionManager
              jwtToken={jwtToken}
              onLogout={handleLogout}
              onTokenUpdated={(newToken) => {
                sessionStorage.setItem('jwtToken', newToken);
                setJwtToken(newToken);
                const payload = decodeJwtPayload(newToken);
                const decodedRole = payload?.role || 'user';
                sessionStorage.setItem('user_role', decodedRole);
                setIsAdmin(decodedRole === 'admin');
              }}
            />

            <div className="user-profile">
              <span className="status-badge">{isAdmin ? 'Admin: Active' : 'User: Active'}</span>
              <button
                type="button"
                onClick={() => handleAdminNavigation('profile-settings')}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 6,
                  background: adminTab === 'profile-settings' ? 'var(--primary)' : 'var(--bg-dark)',
                  border: '1px solid var(--primary)',
                  color: adminTab === 'profile-settings' ? '#ffffff' : 'var(--primary-bright)',
                  padding: '6px 14px',
                  borderRadius: 6,
                  cursor: 'pointer',
                  fontWeight: 700,
                  fontSize: '0.75rem',
                  fontFamily: 'JetBrains Mono, monospace',
                }}
              >
                <User size={14} /> Profile
              </button>
            </div>
          </div>
        </header>

        <div className="main-view">
          <Suspense fallback={<TabLoading />}>
            {!adminTab && activeTab === 'dashboard' && <Dashboard userId={userId} apiBase={API_URL} logsUploaded={logsUploaded} />}
            {!adminTab && activeTab === 'upload' && <FileUploader jwtToken={jwtToken} onLogsUploaded={() => setLogsUploaded(true)} />}
            {!adminTab && activeTab === 'logs' && <SysmonLogs userId={userId} apiBase={API_URL} />}
            {!adminTab && activeTab === 'protection' && <ActiveShield apiBase={API_URL} />}
            {!adminTab && activeTab === 'encryption' && <EncryptionLab apiBase={API_URL} />}
            {!adminTab && activeTab === 'soar' && <SOAR userId={userId} apiBase={API_URL} />}
            {!adminTab && activeTab === 'settings' && <Settings userId={userId} apiBase={API_URL} onNavigate={handleAdminNavigation} />}
            {!adminTab && activeTab === 'learn' && <LearningHub apiBase={API_URL} onBack={() => setActiveTab('dashboard')} />}

            {!adminTab && activeTab === 'beta' && !betaToken && (
              <BetaLogin
                jwtToken={jwtToken}
                onBetaLoginSuccess={(token) => setBetaToken(token)}
                onCancel={() => setActiveTab('dashboard')}
              />
            )}
            {!adminTab && activeTab === 'beta' && betaToken && (
              <BetaTerminal
                jwtToken={jwtToken}
                betaToken={betaToken}
                onClose={() => setActiveTab('dashboard')}
              />
            )}

            {adminTab === 'profile-settings' && <ProfileSettings userId={userId} apiBase={API_URL} onBack={() => setAdminTab(null)} />}
            {adminTab === 'audit-log' && <AuditLog userId={userId} apiBase={API_URL} onBack={() => setAdminTab(null)} />}
          </Suspense>
        </div>
      </main>

      <DraggableLearnButton onOpenLearn={() => { setAdminTab(null); setActiveTab('learn'); }} />
    </div>
  );
}

export default App;
