import React, { useState } from 'react';
import { ShieldCheck, ChevronLeft } from 'lucide-react';

const techDetails = {
  docker: {
    name: 'Docker & Containers',
    cards: [
      { q: 'How does SelectShans run with Docker?', a: 'A unified docker-compose.yml runs PostgreSQL 16, Flask + Gunicorn, and Nginx + React together with automatic schema initialization and healthchecks.' },
      { q: 'Why single-worker multi-threaded Gunicorn?', a: 'Running Gunicorn with 1 worker and 4 threads keeps the in-memory endpoint agent heartbeat state consistent across requests.' },
    ],
  },
  postgresql: {
    name: 'PostgreSQL',
    cards: [
      { q: 'Role of PostgreSQL in SelectShans?', a: 'Stores user accounts, password rotation timestamps, pending OTP/PSK challenges, detector activities, alerts, user profiles, and SOC audit logs.' },
      { q: 'How are OTP challenges stored safely?', a: 'All OTPs and PSKs are SHA-256 hashed in pending_auth_challenges with automatic expiry and a 3-attempt limit.' },
    ],
  },
  python: {
    name: 'Python & Flask',
    cards: [
      { q: 'What does the Flask backend handle?', a: 'Authentication, multi-OTP workflows, 6-month password policy, real-time agent telemetry ingestion, static file heuristic scanning, and ReportLab PDF generation.' },
      { q: 'How are emails dispatched?', a: 'Supports HTTPS email APIs (Resend/Brevo) and Gmail SMTP (STARTTLS) for login OTPs, password resets, action OTPs, and Encryption Lab keys.' },
    ],
  },
  react: {
    name: 'React & Vite',
    cards: [
      { q: 'How is the UI themed?', a: 'Supports a crisp Light Theme (Blue & Red, with Orange reserved for Request Access) and a Dark Theme toggle with classic green cyber text.' },
      { q: 'What visualizations are included?', a: 'Recharts anomaly telemetry charts, Three.js 3D SOC Admin topology, and real-time Sysmon & Endpoint activity tables.' },
    ],
  },
  agent: {
    name: 'FolderGuard Endpoint Agent',
    cards: [
      { q: 'How does the terminal agent detect attacks?', a: 'Uses a thread-safe FileSystemWatcher + ConcurrentQueue in PowerShell to monitor Created, Changed, Renamed, and Deleted events in your chosen folder.' },
      { q: 'How does permission revocation work?', a: 'The agent monitors continuously across sessions until you log into the Dashboard and click Stop Agent Permission (or activate Manual System Lockdown).' },
    ],
  },
  entropy: {
    name: 'Shannon Entropy & Sandbox',
    cards: [
      { q: 'What does the Threat Analysis Sandbox check?', a: 'Computes real-time Shannon entropy (0–8), SHA-256 hashes, EICAR test signatures, magic-byte header mismatches, ransomware extensions, and suspicious payload strings.' },
      { q: 'Why exempt .zip/.docx/.png from normal entropy alerts?', a: 'Compressed formats naturally have high entropy (~7.9), so SelectShans differentiates encrypted plaintext from normal archives.' },
    ],
  },
  sysmon: {
    name: 'Sysmon Correlation',
    cards: [
      { q: 'What are the two Sysmon modes?', a: 'Active Mode automatically enables when your local endpoint agent is online and maps live events to Sysmon Event IDs (2, 11, 23). Demo Mode provides a toggleable simulated feed below.' },
    ],
  },
  shield: {
    name: 'Active Shield & SOAR',
    cards: [
      { q: 'How are Active Shield & SOAR protected?', a: 'Both require Email OTP verification before viewing live honeypot status, toggling containment, or resolving critical SOAR incidents.' },
      { q: 'What happens during Manual System Lockdown?', a: 'Manual Lockdown requires a dedicated Email OTP, stops the endpoint agent, logs a CRITICAL alert and audit entry in PostgreSQL, and sends an emergency email.' },
    ],
  },
  encryption: {
    name: 'Encryption Lab',
    cards: [
      { q: 'How does Encryption Lab work safely?', a: 'Simulates locking selected files/folders with realistic .locked names, generates a unique decryption key in PostgreSQL, and emails it personally to your account.' },
    ],
  },
  security: {
    name: 'Multi-OTP & 6-Month Policy',
    cards: [
      { q: 'Where are Email OTPs enforced?', a: 'Across Login, Password Reset, Active Shield, Manual System Lockdown, SOAR Panel, and the Learn Center.' },
      { q: 'How does the 6-month password policy work?', a: 'Every user and admin password expires after 180 days; expired logins require an immediate password rotation before receiving a session JWT.' },
    ],
  },
};

const TechDetail = ({ techId, onBack }) => {
  const [activeCard, setActiveCard] = useState(0);
  const [isFlipped, setIsFlipped] = useState(false);

  const tech = techDetails[techId] || techDetails.docker;
  const card = tech.cards[activeCard] || tech.cards[0];

  return (
    <div style={{
      minHeight: 'calc(100vh - 80px)',
      backgroundColor: 'var(--bg-dark)',
      color: 'var(--text-primary)',
      display: 'flex',
      flexDirection: 'column',
      alignItems: 'center',
      padding: '36px 20px',
    }}>
      <div style={{ maxWidth: 680, width: '100%' }}>
        <button
          onClick={() => (onBack ? onBack() : window.close())}
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: 6,
            color: 'var(--primary-bright)',
            fontWeight: 700,
            marginBottom: 20,
            cursor: 'pointer',
          }}
        >
          <ChevronLeft size={18} /> Back to Learn Center
        </button>

        <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 24 }}>
          <ShieldCheck size={32} color="var(--primary)" />
          <h1 style={{ margin: 0, fontSize: '1.6rem', color: 'var(--primary-bright)' }}>{tech.name}</h1>
        </div>

        <div
          onClick={() => setIsFlipped((v) => !v)}
          className="card"
          style={{
            minHeight: 220,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'center',
            alignItems: 'center',
            textAlign: 'center',
            padding: 32,
            cursor: 'pointer',
            border: '2px solid var(--primary)',
            borderRadius: 12,
          }}
        >
          <span style={{ fontSize: '0.72rem', fontWeight: 700, color: 'var(--primary)', letterSpacing: 1.5, marginBottom: 12 }}>
            {isFlipped ? 'ANSWER (CLICK TO FLIP)' : `TOPIC ${activeCard + 1} OF ${tech.cards.length} (CLICK TO REVEAL)`}
          </span>
          <p style={{ fontSize: '1.15rem', fontWeight: isFlipped ? 500 : 700, color: 'var(--text-primary)', lineHeight: 1.6, margin: 0 }}>
            {isFlipped ? card.a : card.q}
          </p>
        </div>

        {tech.cards.length > 1 && (
          <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: 18 }}>
            <button
              onClick={() => { setIsFlipped(false); setActiveCard((p) => (p - 1 + tech.cards.length) % tech.cards.length); }}
              style={{ padding: '8px 18px', borderRadius: 6, border: '1px solid var(--primary)', color: 'var(--primary-bright)', fontWeight: 700 }}
            >
              Previous
            </button>
            <button
              onClick={() => { setIsFlipped(false); setActiveCard((p) => (p + 1) % tech.cards.length); }}
              style={{ padding: '8px 18px', borderRadius: 6, background: 'var(--primary)', color: '#ffffff', fontWeight: 700 }}
            >
              Next
            </button>
          </div>
        )}
      </div>
    </div>
  );
};

export default TechDetail;
