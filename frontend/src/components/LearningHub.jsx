import React, { useState } from 'react';
import {
  ShieldCheck, Server, Layout, Database, Code, Container,
  Activity, Lock, FileSearch, Terminal, Zap, Key, ArrowLeft
} from 'lucide-react';
import { API_URL } from '../config';
import OtpGate from './OtpGate';
import TechDetail from './TechDetail';

const topics = [
  { id: 'docker', name: 'Docker & Containers', icon: <Container size={36} />, desc: 'Standalone PostgreSQL + Flask + Nginx container orchestration' },
  { id: 'postgresql', name: 'PostgreSQL', icon: <Database size={36} />, desc: 'Relational store for users, alerts, audit trails, and OTP challenges' },
  { id: 'python', name: 'Python & Flask', icon: <Server size={36} />, desc: 'REST API, JWT verification, ReportLab PDF & SMTP/HTTPS alerts' },
  { id: 'react', name: 'React & Vite', icon: <Layout size={36} />, desc: 'Theme-aware SOC dashboard, 3D topology, and real-time telemetry UI' },
  { id: 'agent', name: 'FolderGuard Endpoint Agent', icon: <Terminal size={36} />, desc: 'Continuous PowerShell FileSystemWatcher monitoring & canary traps' },
  { id: 'entropy', name: 'Shannon Entropy & Sandbox', icon: <FileSearch size={36} />, desc: 'Real-time file entropy, magic-byte mismatch & EICAR heuristics' },
  { id: 'sysmon', name: 'Sysmon Correlation', icon: <Activity size={36} />, desc: 'Active & Demo Event ID correlation (FileCreate, Rename, Delete)' },
  { id: 'shield', name: 'Active Shield & SOAR', icon: <Zap size={36} />, desc: 'Real-time honeypot tracking, OTP-gated Manual Lockdown & playbooks' },
  { id: 'encryption', name: 'Encryption Lab', icon: <Lock size={36} />, desc: 'Controlled encryption simulation with emailed personal decryption keys' },
  { id: 'security', name: 'Multi-OTP & 6-Month Policy', icon: <Key size={36} />, desc: 'Email OTP gates across Login, Active Shield, Lockdown, SOAR & Learn + 180-day rotation' },
];

const LearningHub = ({ apiBase = API_URL, onBack }) => {
  const [verified, setVerified] = useState(false);
  const [selectedTopicId, setSelectedTopicId] = useState(null);

  const handleOtpVerified = async (_, actionToken) => {
    try {
      const jwt = sessionStorage.getItem('jwtToken');
      const res = await fetch(`${apiBase}/api/learn/topics`, {
        headers: {
          ...(jwt ? { Authorization: `Bearer ${jwt}` } : {}),
          ...(actionToken ? { 'X-Action-Token': actionToken } : {}),
        },
      });
      if (res.ok) {
        setVerified(true);
      }
    } catch { /* remain gated if backend check fails */ }
  };

  if (!verified) {
    return (
      <div className="dashboard-wrapper">
        <OtpGate
          actionType="learn_hub"
          title="Learn — Email OTP Authentication Required"
          description="Verify your identity via email OTP to protect SelectShans core architecture, technologies, and detection internals from unauthorized visitors."
          apiBase={apiBase}
          buttonLabel="Verify & Open Learn"
          onVerified={handleOtpVerified}
          onCancel={onBack}
        />
      </div>
    );
  }

  if (selectedTopicId) {
    return (
      <TechDetail
        techId={selectedTopicId}
        onBack={() => setSelectedTopicId(null)}
      />
    );
  }

  return (
    <div style={{
      minHeight: 'calc(100vh - 80px)',
      backgroundColor: 'var(--bg-dark)',
      color: 'var(--text-primary)',
      padding: '32px 24px',
    }}>
      <div style={{ maxWidth: 1120, margin: '0 auto' }}>
        {onBack && (
          <button
            onClick={onBack}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              color: 'var(--primary-bright)',
              fontWeight: 700,
              fontSize: '0.85rem',
              marginBottom: 16,
              cursor: 'pointer',
            }}
          >
            <ArrowLeft size={16} /> Back to Dashboard
          </button>
        )}

        <div style={{ textAlign: 'center', marginBottom: 36 }}>
          <ShieldCheck size={54} color="var(--primary)" style={{ margin: '0 auto 14px auto' }} />
          <h1 style={{ fontSize: '2.2rem', fontWeight: 800, margin: '0 0 8px 0', color: 'var(--primary-bright)' }}>
            SelectShans Learn Center
          </h1>
          <p style={{ color: 'var(--text-secondary)', fontSize: '1rem', margin: 0 }}>
            Verified access to all core technologies, detection engines, and security features powering SelectShans.
          </p>
        </div>

        <div style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))',
          gap: 20,
        }}>
          {topics.map((topic) => (
            <div
              key={topic.id}
              onClick={() => setSelectedTopicId(topic.id)}
              className="card"
              style={{
                cursor: 'pointer',
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'center',
                textAlign: 'center',
                padding: 24,
                borderRadius: 10,
              }}
            >
              <div style={{ color: 'var(--primary)', marginBottom: 14 }}>
                {topic.icon}
              </div>
              <h2 style={{ margin: '0 0 8px 0', fontSize: '1.1rem', fontWeight: 700, color: 'var(--text-primary)' }}>
                {topic.name}
              </h2>
              <p style={{ margin: 0, color: 'var(--text-secondary)', fontSize: '0.84rem', lineHeight: 1.5 }}>
                {topic.desc}
              </p>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};

export default LearningHub;
