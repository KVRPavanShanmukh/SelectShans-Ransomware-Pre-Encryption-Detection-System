import { API_URL } from '../config';
import React, { useState, useRef, useEffect } from 'react';
import { Lock, User, Mail, Key, ShieldCheck } from 'lucide-react';
import { PasswordResetFlow } from './PasswordResetModal';

const Login = ({ onLogin, onSwitchToSignup, onSwitchToAdmin }) => {

  const [step, setStep] = useState(0); // 0: creds, 1: otp+psk, 2: mandatory 6-month reset, 3: forgot/reset flow
  const [creds, setCreds] = useState({ username: '', password: '' });
  const [identifier, setIdentifier] = useState('');
  const [otp, setOtp] = useState('');
  const [psk, setPsk] = useState('');
  const [resetToken, setResetToken] = useState('');
  const [resetReason, setResetReason] = useState('');
  const [error, setError] = useState('');
  const [infoBanner, setInfoBanner] = useState('');
  const [devNotice, setDevNotice] = useState('');
  const [loading, setLoading] = useState(false);
  const [resendCooldown, setResendCooldown] = useState(0);
  const errorTimeoutRef = useRef(null);

  useEffect(() => {
    let timer;
    if (resendCooldown > 0) {
      timer = setInterval(() => {
        setResendCooldown((prev) => prev - 1);
      }, 1000);
    }
    return () => {
      if (timer) clearInterval(timer);
    };
  }, [resendCooldown]);

  useEffect(() => {
    // Auto-fade error after 4 seconds
    if (error) {
      if (errorTimeoutRef.current) {
        clearTimeout(errorTimeoutRef.current);
      }
      errorTimeoutRef.current = setTimeout(() => {
        setError('');
      }, 4000);
    }
    return () => {
      if (errorTimeoutRef.current) {
        clearTimeout(errorTimeoutRef.current);
      }
    };
  }, [error]);

  // STEP 1 — Submit Credentials
  const submitCredentials = async (e) => {
    e.preventDefault();
    setError('');
    setLoading(true);

    try {
      const response = await fetch(`${API_URL}/api/login`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(creds)
      });

      const data = await response.json();

      if (response.ok && data.pending) {
        setIdentifier(data.identifier);
        if (data.otp || data.dev_otp) setOtp(data.otp || data.dev_otp);
        if (data.psk || data.dev_psk) setPsk(data.psk || data.dev_psk);
        if (data.notice) setDevNotice(data.notice);
        setStep(1);
        setResendCooldown(30);
      } else {
        setError(data.error || 'Invalid credentials');
      }

    } catch {
      setError('Server connection failed');
    }

    setLoading(false);
  };

  // STEP 2 — Verify OTP + PSK
  const submitVerification = async (e) => {
    e.preventDefault();
    setError('');
    setLoading(true);

    try {
      const response = await fetch(`${API_URL}/api/login/verify`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          identifier: identifier,
          otp: otp,
          psk: psk
        })
      });

      const data = await response.json();

      if (response.ok) {
        if (data.password_reset_required) {
          setResetToken(data.reset_token || '');
          setResetReason(data.reset_reason || '');
          setStep(2);
          setLoading(false);
          return;
        }
        const assignedRole = data.role || 'user';
        // Store tokens
        sessionStorage.setItem("detector_token", data.detector_token || "");
        sessionStorage.setItem("user_role", assignedRole);
        sessionStorage.setItem("userId", String(data.user_id));
        sessionStorage.setItem("jwtToken", data.token);
        localStorage.setItem("detector_token", data.detector_token || "");
        localStorage.setItem("user_role", assignedRole);
        localStorage.setItem("userId", String(data.user_id));
        localStorage.setItem("jwtToken", data.token);
        
        // Call onLogin with userId, token, and role
        onLogin(data.user_id, data.token, assignedRole);
      } else {
        setError(data.error || 'Verification failed');
      }

    } catch {
      setError('Server connection failed');
    }

    setLoading(false);
  };

  return (
    <div className="login-overlay">
      <div className="login-card">

        <div className="login-header">
          <ShieldCheck size={48} color="#007CC3" />
          <h2>SelectShans</h2>
          <p>Pre-Encryption Detection System</p>
        </div>

        {step === 0 && (
          <form onSubmit={submitCredentials}>
            {infoBanner && (
              <div style={{
                background: 'rgba(16, 185, 129, 0.15)',
                border: '1px solid #10b981',
                color: '#065f46',
                padding: '10px 12px',
                borderRadius: 4,
                marginBottom: 14,
                fontSize: 13
              }}>
                {infoBanner}
              </div>
            )}
            <div className="input-group">
              <User size={16} />
              <input
                type="text"
                placeholder="Username or Email"
                value={creds.username}
                onChange={e => setCreds({ ...creds, username: e.target.value })}
                required
              />
            </div>

            <div className="input-group">
              <Lock size={16} />
              <input
                type="password"
                placeholder="Password"
                value={creds.password}
                onChange={e => setCreds({ ...creds, password: e.target.value })}
                required
              />
            </div>

            {error && (
              <div style={{
                background: '#ef4444',
                color: '#1a202c',
                padding: '10px 15px',
                borderRadius: 4,
                marginBottom: 15,
                fontSize: 14,
                animation: 'fadeInOut 4s ease-in-out forwards'
              }}>
                <style>{`
                  @keyframes fadeInOut {
                    0% { opacity: 1; transform: translateY(0); }
                    85% { opacity: 1; transform: translateY(0); }
                    100% { opacity: 0; transform: translateY(-10px); }
                  }
                `}</style>
                {error}
              </div>
            )}

            <button type="submit" className="login-btn" disabled={loading}>
              {loading ? 'Processing...' : 'Send OTP & PSK'}
            </button>

            <div style={{ textAlign: 'right', marginTop: 10 }}>
              <span
                onClick={() => { setError(''); setInfoBanner(''); setStep(3); }}
                style={{ cursor: 'pointer', fontSize: '0.82rem', color: '#007CC3', textDecoration: 'underline' }}
              >
                Reset Password?
              </span>
            </div>

          </form>
        )}

        {step === 1 && (
          <form onSubmit={submitVerification}>
            <p style={{ marginBottom: 5 }}>
              Enter the OTP and PSK sent to your email.
            </p>
            <p style={{ marginBottom: 15, fontSize: '13px', color: 'var(--primary-bright)', fontWeight: 'bold' }}>
              Keep your mail ready for the OTP (Expires in 3 mins).
            </p>
            {devNotice && (
              <div style={{
                background: 'rgba(37, 99, 235, 0.1)',
                border: '1px solid var(--primary)',
                color: 'var(--primary-bright)',
                padding: '8px 12px',
                borderRadius: 4,
                marginBottom: 14,
                fontSize: '12px'
              }}>
                {devNotice}
              </div>
            )}

            <div className="input-group">
              <Mail size={16} />
              <input
                type="text"
                placeholder="6-digit OTP"
                value={otp}
                maxLength={6}
                onChange={e => setOtp(e.target.value.replace(/\D/g, ''))}
                required
              />
            </div>

            <div className="input-group">
              <Key size={16} />
              <input
                type="text"
                placeholder="PSK"
                value={psk}
                onChange={e => setPsk(e.target.value)}
                required
              />
            </div>

            {error && (
              <div style={{
                background: '#ef4444',
                color: '#1a202c',
                padding: '10px 15px',
                borderRadius: 4,
                marginBottom: 15,
                fontSize: 14,
                animation: 'fadeInOut 4s ease-in-out forwards'
              }}>
                <style>{`
                  @keyframes fadeInOut {
                    0% { opacity: 1; transform: translateY(0); }
                    85% { opacity: 1; transform: translateY(0); }
                    100% { opacity: 0; transform: translateY(-10px); }
                  }
                `}</style>
                {error}
              </div>
            )}

            <button type="submit" className="login-btn" disabled={loading}>
              {loading ? 'Verifying...' : 'Complete Login'}
            </button>
            
            <button 
              type="button" 
              className="login-btn" 
              style={{ marginTop: 10, background: resendCooldown > 0 ? '#333' : '#007CC3' }} 
              disabled={resendCooldown > 0 || loading}
              onClick={(e) => submitCredentials(e)}
            >
              {resendCooldown > 0 ? `Resend OTP in ${resendCooldown}s` : 'Resend OTP'}
            </button>
          </form>
        )}

        {step === 2 && (
          <PasswordResetFlow
            mode="mandatory"
            resetToken={resetToken}
            resetReason={resetReason}
            accentColor="var(--primary)"
            onSuccess={(data) => {
              const assignedRole = data.role || 'user';
              sessionStorage.setItem("detector_token", data.detector_token || "");
              sessionStorage.setItem("user_role", assignedRole);
              sessionStorage.setItem("userId", String(data.user_id));
              sessionStorage.setItem("jwtToken", data.token);
              localStorage.setItem("detector_token", data.detector_token || "");
              localStorage.setItem("user_role", assignedRole);
              localStorage.setItem("userId", String(data.user_id));
              localStorage.setItem("jwtToken", data.token);
              onLogin(data.user_id, data.token, assignedRole);
            }}
            onCancel={() => setStep(0)}
          />
        )}

        {step === 3 && (
          <PasswordResetFlow
            mode="forgot"
            initialIdentifier={creds.username}
            accentColor="var(--primary)"
            onSuccess={() => {
              setInfoBanner('Password reset successful. Please log in with your new password.');
              setStep(0);
            }}
            onCancel={() => setStep(0)}
          />
        )}

        <p style={{ textAlign: 'center', marginTop: 20 }}>
          New User?{' '}
          <span
            onClick={onSwitchToSignup}
            style={{ cursor: 'pointer', textDecoration: 'underline' }}
          >
            Create Account
          </span>
        </p>
        
        <div style={{ borderTop: '1px solid rgba(255,255,255,0.1)', marginTop: 15, paddingTop: 15, textAlign: 'center' }}>
          <button 
            type="button" 
            style={{ background: 'transparent', border: '1px solid var(--primary)', color: 'var(--primary-bright)', padding: '6px 12px', borderRadius: 4, cursor: 'pointer', fontSize: '0.8rem', fontWeight: 700 }}
            onClick={onSwitchToAdmin}
          >
            Admin Login
          </button>
        </div>

      </div>
    </div>
  );
};

export default Login;
