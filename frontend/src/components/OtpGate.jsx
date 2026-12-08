import React, { useState } from 'react';
import { ShieldCheck, Mail, KeyRound, Lock } from 'lucide-react';
import { API_URL } from '../config';

/**
 * Reusable Email OTP gate for protected modules:
 * - active_shield
 * - manual_lockdown
 * - soar_panel
 * - learn_hub
 */
const OtpGate = ({
  actionType,
  title,
  description,
  warningDetails,
  apiBase = API_URL,
  buttonLabel = 'Verify & Continue',
  onVerified,
  onCancel,
}) => {
  const [step, setStep] = useState(0); // 0: request, 1: verify
  const [otp, setOtp] = useState('');
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  const getToken = () => sessionStorage.getItem('jwtToken') || localStorage.getItem('jwtToken');

  const requestOtp = async () => {
    setError('');
    setNotice('');
    setLoading(true);
    try {
      const token = getToken();
      if (!token) {
        setError('Please sign in first to verify your identity via email OTP.');
        setLoading(false);
        return;
      }
      const res = await fetch(`${apiBase}/api/otp/action/request`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ action_type: actionType }),
      });
      const data = await res.json();
      if (res.ok && data.pending) {
        if (data.dev_otp) setOtp(data.dev_otp);
        setNotice(data.notice || data.message || `OTP sent to ${data.email}`);
        setStep(1);
      } else {
        setError(data.error || 'Failed to dispatch OTP.');
      }
    } catch {
      setError('Failed to reach authentication server.');
    }
    setLoading(false);
  };

  const verifyOtp = async (e) => {
    e.preventDefault();
    setError('');
    setLoading(true);
    try {
      const token = getToken();
      const res = await fetch(`${apiBase}/api/otp/action/verify`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ action_type: actionType, otp }),
      });
      const data = await res.json();
      if (res.ok && data.verified) {
        onVerified(otp, data.action_token);
      } else {
        setError(data.error || 'Invalid or expired OTP.');
      }
    } catch {
      setError('Server connection failed.');
    }
    setLoading(false);
  };

  return (
    <div className="card" style={{ maxWidth: 580, margin: '24px auto', border: '1px solid var(--primary)', borderRadius: 10 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 14 }}>
        <div style={{ padding: 10, borderRadius: 8, background: 'rgba(37, 99, 235, 0.1)', color: 'var(--primary)' }}>
          <Lock size={22} />
        </div>
        <div>
          <h3 style={{ margin: 0, color: 'var(--text-primary)', fontSize: '1.08rem' }}>{title}</h3>
          <p style={{ margin: '2px 0 0 0', color: 'var(--text-secondary)', fontSize: '0.82rem' }}>{description}</p>
        </div>
      </div>

      {warningDetails && (
        <div style={{
          background: 'rgba(220, 38, 38, 0.08)',
          border: '1px solid var(--danger)',
          color: 'var(--text-primary)',
          padding: '12px 14px',
          borderRadius: 6,
          fontSize: '0.82rem',
          marginBottom: 16,
          lineHeight: 1.55,
        }}>
          {warningDetails}
        </div>
      )}

      {notice && (
        <div style={{
          background: 'rgba(37, 99, 235, 0.1)',
          border: '1px solid var(--primary)',
          color: 'var(--primary-bright)',
          padding: '10px 12px',
          borderRadius: 6,
          fontSize: '0.82rem',
          marginBottom: 14,
        }}>
          {notice}
        </div>
      )}

      {error && (
        <div style={{
          background: 'rgba(220, 38, 38, 0.12)',
          border: '1px solid var(--danger)',
          color: 'var(--danger)',
          padding: '10px 12px',
          borderRadius: 6,
          fontSize: '0.82rem',
          marginBottom: 14,
        }}>
          {error}
        </div>
      )}

      {step === 0 ? (
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
          <button
            type="button"
            onClick={requestOtp}
            disabled={loading}
            style={{
              background: 'var(--primary)',
              color: '#ffffff',
              border: 'none',
              padding: '10px 18px',
              borderRadius: 6,
              fontWeight: 700,
              fontSize: '0.84rem',
              display: 'inline-flex',
              alignItems: 'center',
              gap: 8,
              cursor: loading ? 'not-allowed' : 'pointer',
            }}
          >
            <Mail size={16} />
            {loading ? 'Sending OTP...' : 'Send Email OTP'}
          </button>
          {onCancel && (
            <button
              type="button"
              onClick={onCancel}
              style={{
                background: 'transparent',
                border: '1px solid var(--card-border)',
                color: 'var(--text-secondary)',
                padding: '10px 16px',
                borderRadius: 6,
                fontWeight: 600,
                fontSize: '0.84rem',
                cursor: 'pointer',
              }}
            >
              Cancel
            </button>
          )}
        </div>
      ) : (
        <form onSubmit={verifyOtp} style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div className="input-group" style={{ marginBottom: 0 }}>
            <KeyRound size={16} />
            <input
              type="text"
              placeholder="Enter 6-digit Email OTP"
              maxLength={6}
              value={otp}
              onChange={(e) => setOtp(e.target.value.replace(/\D/g, ''))}
              required
            />
          </div>
          <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
            <button
              type="submit"
              disabled={loading}
              style={{
                background: 'var(--primary)',
                color: '#ffffff',
                border: 'none',
                padding: '10px 18px',
                borderRadius: 6,
                fontWeight: 700,
                fontSize: '0.84rem',
                display: 'inline-flex',
                alignItems: 'center',
                gap: 8,
                cursor: loading ? 'not-allowed' : 'pointer',
              }}
            >
              <ShieldCheck size={16} />
              {loading ? 'Verifying...' : buttonLabel}
            </button>
            <button
              type="button"
              onClick={requestOtp}
              disabled={loading}
              style={{
                background: 'transparent',
                border: '1px solid var(--primary)',
                color: 'var(--primary-bright)',
                padding: '10px 14px',
                borderRadius: 6,
                fontWeight: 600,
                fontSize: '0.82rem',
                cursor: 'pointer',
              }}
            >
              Resend OTP
            </button>
            {onCancel && (
              <button
                type="button"
                onClick={onCancel}
                style={{
                  background: 'transparent',
                  border: '1px solid var(--card-border)',
                  color: 'var(--text-secondary)',
                  padding: '10px 14px',
                  borderRadius: 6,
                  fontWeight: 600,
                  fontSize: '0.82rem',
                  cursor: 'pointer',
                }}
              >
                Cancel
              </button>
            )}
          </div>
        </form>
      )}
    </div>
  );
};

export default OtpGate;
