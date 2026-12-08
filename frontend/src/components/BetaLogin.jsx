import { API_URL } from '../config';
import React, { useState, useRef, useEffect } from 'react';
import { ShieldCheck, Mail, Key } from 'lucide-react';

const BetaLogin = ({ jwtToken, onBetaLoginSuccess, onCancel }) => {
  const [step, setStep] = useState(0); // 0: Enter Email, 1: Enter Interleaved Code
  const [email, setEmail] = useState('');
  const [code, setCode] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [accessDenied, setAccessDenied] = useState(false);
  const [requestSuccess, setRequestSuccess] = useState(false);
  const errorTimeoutRef = useRef(null);

  useEffect(() => {
    if (error) {
      if (errorTimeoutRef.current) clearTimeout(errorTimeoutRef.current);
      errorTimeoutRef.current = setTimeout(() => setError(''), 4000);
    }
    return () => {
      if (errorTimeoutRef.current) clearTimeout(errorTimeoutRef.current);
    };
  }, [error]);

  const requestBetaOtp = async (e) => {
    e.preventDefault();
    if (!email) {
      setError('Please enter your registered email.');
      return;
    }
    setError('');
    setLoading(true);
    try {
      const response = await fetch(`${API_URL}/api/beta/login`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${jwtToken}`,
        },
        body: JSON.stringify({ email }),
      });
      const data = await response.json();
      if (response.ok) {
        if (data.code) setCode(data.code);
        setStep(1);
        setAccessDenied(false);
        setRequestSuccess(false);
      } else {
        if (response.status === 403 && (data.error || '').includes('Access Denied')) {
          setAccessDenied(true);
        }
        setError(data.error || 'Failed to request Shiki-kan access.');
      }
    } catch {
      setError('Server connection failed.');
    }
    setLoading(false);
  };

  const handleRequestAccess = async () => {
    setLoading(true);
    try {
      const response = await fetch(`${API_URL}/api/users/request-shikikan`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${jwtToken}` },
      });
      if (response.ok) {
        setRequestSuccess(true);
        setAccessDenied(false);
      } else {
        setError('Failed to send access request.');
      }
    } catch {
      setError('Server connection failed.');
    }
    setLoading(false);
  };

  const submitBetaCode = async (e) => {
    e.preventDefault();
    setError('');
    setLoading(true);
    try {
      const response = await fetch(`${API_URL}/api/beta/verify`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${jwtToken}`,
        },
        body: JSON.stringify({ code }),
      });
      const data = await response.json();
      if (response.ok) {
        onBetaLoginSuccess(data.beta_token);
      } else {
        setError(data.error || 'Shiki-kan verification failed.');
      }
    } catch {
      setError('Server connection failed.');
    }
    setLoading(false);
  };

  return (
    <div style={{
      minHeight: 'calc(100vh - 90px)',
      display: 'flex',
      alignItems: 'center',
      justifyContent: 'center',
      padding: 24,
      background: 'var(--bg-dark)',
    }}>
      <div className="card" style={{
        maxWidth: 480,
        width: '100%',
        borderRadius: 12,
        border: '1px solid var(--primary)',
        background: 'var(--bg-card)',
        padding: 36,
        boxShadow: '0 20px 50px rgba(15, 23, 42, 0.12)',
      }}>
        <div style={{ textAlign: 'center', borderBottom: '1px solid var(--card-border)', paddingBottom: 18, marginBottom: 22 }}>
          <ShieldCheck size={44} color="var(--danger)" style={{ margin: '0 auto 10px auto' }} />
          <h2 style={{ color: 'var(--text-primary)', margin: '0 0 6px 0', fontSize: '1.3rem', letterSpacing: 1.5, fontFamily: 'JetBrains Mono, monospace' }}>
            GHOST — Shiki-kan
          </h2>
          <p style={{ color: 'var(--danger)', fontSize: '0.78rem', fontWeight: 700, letterSpacing: 1.5, margin: 0 }}>
            PRIVILEGED CORE ACCESS LAYER
          </p>
        </div>

        {step === 0 && (
          <form onSubmit={requestBetaOtp}>
            <p style={{ color: 'var(--text-secondary)', fontSize: '0.84rem', marginBottom: 18, lineHeight: 1.5 }}>
              Restricted SOC core layer. Enter your registered email to receive the interleaved Shiki-kan handshake credentials.
            </p>

            <div className="input-group">
              <Mail size={16} />
              <input
                type="email"
                placeholder="Enter registered email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
              />
            </div>

            {error && (
              <div style={{
                background: 'rgba(220, 38, 38, 0.1)',
                color: 'var(--danger)',
                border: '1px solid var(--danger)',
                padding: '10px 12px',
                borderRadius: 6,
                marginBottom: 14,
                fontSize: '0.82rem',
              }}>
                {error}
              </div>
            )}

            <button type="submit" className="login-btn" disabled={loading}>
              {loading ? 'Sending Handshake...' : 'Initiate Shiki-kan Handshake'}
            </button>

            <button
              type="button"
              onClick={onCancel}
              style={{
                width: '100%',
                marginTop: 10,
                padding: '11px',
                borderRadius: 6,
                border: '1px solid var(--card-border)',
                color: 'var(--text-secondary)',
                fontWeight: 600,
                fontSize: '0.8rem',
              }}
            >
              Return to Dashboard
            </button>

            {accessDenied && (
              <div style={{ marginTop: 18, padding: 14, borderRadius: 8, background: 'var(--bg-dark)', border: '1px solid var(--request-orange)' }}>
                <p style={{ color: 'var(--danger)', fontSize: '0.82rem', fontWeight: 700, margin: '0 0 10px 0' }}>
                  Shiki-kan clearance not yet granted by Admin.
                </p>
                <button
                  type="button"
                  onClick={handleRequestAccess}
                  disabled={loading}
                  style={{
                    width: '100%',
                    background: 'var(--request-orange)',
                    color: '#ffffff',
                    border: 'none',
                    padding: '10px 14px',
                    borderRadius: 6,
                    fontWeight: 700,
                    fontSize: '0.82rem',
                  }}
                >
                  {loading ? 'Requesting...' : 'Request Access'}
                </button>
              </div>
            )}

            {requestSuccess && (
              <p style={{ color: 'var(--primary-bright)', fontSize: '0.84rem', fontWeight: 600, marginTop: 14 }}>
                Access request submitted to Admin. You will be notified once approved.
              </p>
            )}
          </form>
        )}

        {step === 1 && (
          <form onSubmit={submitBetaCode}>
            <div style={{
              marginBottom: 16,
              fontSize: '0.82rem',
              color: 'var(--text-primary)',
              background: 'var(--bg-dark)',
              borderLeft: '3px solid var(--primary)',
              padding: '10px 12px',
              borderRadius: 4,
              lineHeight: 1.5,
            }}>
              Check your email for the 4-digit OTP and 3-letter PSK. Interleave them (e.g. <code>5144</code> + <code>sps</code> &rarr; <code>5s1p4s4</code>).
            </div>

            <div className="input-group">
              <Key size={16} />
              <input
                type="text"
                placeholder="Enter 7-character interleaved code"
                value={code}
                onChange={(e) => setCode(e.target.value)}
                required
              />
            </div>

            {error && (
              <div style={{
                background: 'rgba(220, 38, 38, 0.1)',
                color: 'var(--danger)',
                border: '1px solid var(--danger)',
                padding: '10px 12px',
                borderRadius: 6,
                marginBottom: 14,
                fontSize: '0.82rem',
              }}>
                {error}
              </div>
            )}

            <button type="submit" className="login-btn" disabled={loading}>
              {loading ? 'Verifying...' : 'Verify & Open Shiki-kan Terminal'}
            </button>
            <button
              type="button"
              onClick={onCancel}
              style={{
                width: '100%',
                marginTop: 10,
                padding: '11px',
                borderRadius: 6,
                border: '1px solid var(--card-border)',
                color: 'var(--text-secondary)',
                fontWeight: 600,
                fontSize: '0.8rem',
              }}
            >
              Cancel
            </button>
          </form>
        )}
      </div>
    </div>
  );
};

export default BetaLogin;
