import React, { useState, useEffect, useRef } from 'react';
import { ArrowLeft, Save, Lock, User, Mail, Calendar, Phone, Building, MapPin, Key } from 'lucide-react';

const ProfileSettings = ({ userId, apiBase = '', onBack }) => {
  const [profile, setProfile] = useState({
    username: '',
    email: '',
    full_name: '',
    phone: '',
    organization: '',
    address: '',
    dob: '',
    notification_email: '',
    new_password: '',
  });
  const [currentPassword, setCurrentPassword] = useState('');
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState('');
  const [messageType, setMessageType] = useState('success');
  const messageTimeoutRef = useRef(null);

  const getToken = () => sessionStorage.getItem('jwtToken');

  useEffect(() => {
    fetchProfile();
  }, [userId]);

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

  const fetchProfile = async () => {
    if (!userId) {
      setLoading(false);
      return;
    }
    try {
      const token = getToken();
      const headers = token ? { Authorization: `Bearer ${token}` } : {};
      const response = await fetch(`${apiBase}/api/admin/profile?user_id=${userId}`, { headers });
      if (response.ok) {
        const data = await response.json();
        setProfile({ ...data, new_password: '' });
      } else {
        setMessage('Failed to fetch profile settings');
        setMessageType('error');
      }
    } catch (error) {
      console.error('Error fetching profile:', error);
      setMessage('Error fetching profile');
      setMessageType('error');
    } finally {
      setLoading(false);
    }
  };

  const handleChange = (e) => {
    const { name, value } = e.target;
    setProfile((prev) => ({ ...prev, [name]: value }));
  };

  const handleSave = async (e) => {
    e.preventDefault();
    if (!userId) {
      setMessage('User ID not found');
      setMessageType('error');
      return;
    }

    setSaving(true);
    try {
      const token = getToken();
      const response = await fetch(`${apiBase}/api/admin/profile`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({
          user_id: userId,
          username: profile.username,
          full_name: profile.full_name,
          phone: profile.phone,
          organization: profile.organization,
          address: profile.address,
          dob: profile.dob,
          notification_email: profile.notification_email,
          new_password: profile.new_password,
          current_password: currentPassword,
        }),
      });

      if (response.ok) {
        setMessage('Profile saved successfully!');
        setMessageType('success');
        setProfile((prev) => ({ ...prev, new_password: '' }));
        setCurrentPassword('');
        await fetchProfile();
      } else {
        const err = await response.json().catch(() => ({}));
        setMessage(err.error || 'Failed to save profile');
        setMessageType('error');
      }
    } catch (error) {
      setMessage('Error saving profile: ' + error.message);
      setMessageType('error');
    } finally {
      setSaving(false);
    }
  };

  const inputStyle = {
    width: '100%',
    padding: '10px 12px',
    background: 'var(--bg-dark)',
    border: '1px solid var(--card-border)',
    color: 'var(--text-primary)',
    borderRadius: 6,
    outline: 'none',
    fontSize: '0.88rem',
    boxSizing: 'border-box',
    fontFamily: 'JetBrains Mono, monospace',
  };

  const labelStyle = {
    display: 'flex',
    alignItems: 'center',
    gap: 6,
    color: 'var(--text-primary)',
    marginBottom: 6,
    fontWeight: 700,
    fontSize: '0.84rem',
  };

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
          fontWeight: 700,
          fontSize: '0.85rem',
          boxShadow: '0 6px 20px rgba(0,0,0,0.2)',
        }}>
          {message}
        </div>
      )}

      <div className="card" style={{ maxWidth: 660, margin: '0 auto', width: '100%', background: 'var(--bg-card)', border: '1px solid var(--card-border)' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 22, paddingBottom: 14, borderBottom: '1px solid var(--card-border)' }}>
          <button onClick={onBack} style={{ color: 'var(--primary)', display: 'flex', alignItems: 'center', cursor: 'pointer' }}>
            <ArrowLeft size={22} />
          </button>
          <h2 style={{ fontSize: '1.2rem', color: 'var(--text-primary)', margin: 0 }}>Profile Settings</h2>
        </div>

        {loading ? (
          <p style={{ color: 'var(--text-secondary)', textAlign: 'center', padding: '40px 20px' }}>Loading user profile...</p>
        ) : (
          <form onSubmit={handleSave} noValidate style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
            <div>
              <label style={labelStyle}>
                <Mail size={15} color="var(--primary)" /> Email Address
                <Lock size={12} color="var(--danger)" style={{ marginLeft: 'auto' }} />
                <span style={{ fontSize: '0.72rem', color: 'var(--text-muted)', fontWeight: 500 }}>(Locked)</span>
              </label>
              <input type="email" value={profile.email || ''} disabled style={{ ...inputStyle, opacity: 0.7, cursor: 'not-allowed' }} />
            </div>

            <div>
              <label style={labelStyle}>
                <User size={15} color="var(--primary)" /> Username
              </label>
              <input type="text" name="username" value={profile.username || ''} onChange={handleChange} placeholder="Enter username" style={inputStyle} />
            </div>

            <div>
              <label style={labelStyle}>
                <User size={15} color="var(--primary)" /> Full Name
              </label>
              <input type="text" name="full_name" value={profile.full_name || ''} onChange={handleChange} placeholder="Enter your full name" style={inputStyle} />
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
              <div>
                <label style={labelStyle}>
                  <Calendar size={15} color="var(--primary)" /> Date of Birth
                </label>
                <input type="text" name="dob" value={profile.dob || ''} onChange={handleChange} placeholder="DDMMYY or YYYY-MM-DD" style={inputStyle} />
              </div>

              <div>
                <label style={labelStyle}>
                  <Phone size={15} color="var(--primary)" /> Mobile Phone
                </label>
                <input type="tel" name="phone" value={profile.phone || ''} onChange={handleChange} placeholder="Enter mobile phone" style={inputStyle} />
              </div>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
              <div>
                <label style={labelStyle}>
                  <Building size={15} color="var(--primary)" /> Organization
                </label>
                <input type="text" name="organization" value={profile.organization || ''} onChange={handleChange} placeholder="Company / Org" style={inputStyle} />
              </div>

              <div>
                <label style={labelStyle}>
                  <MapPin size={15} color="var(--primary)" /> Address / Location
                </label>
                <input type="text" name="address" value={profile.address || ''} onChange={handleChange} placeholder="Physical address" style={inputStyle} />
              </div>
            </div>

            <div>
              <label style={labelStyle}>
                <Mail size={15} color="var(--primary)" /> Alert Notification Email
              </label>
              <input type="email" name="notification_email" value={profile.notification_email || ''} onChange={handleChange} placeholder="Secondary email for alerts" style={inputStyle} />
            </div>

            <div>
              <label style={labelStyle}>
                <Key size={15} color="var(--primary)" /> Reset Password
                <span style={{ fontSize: '0.72rem', color: 'var(--text-muted)', fontWeight: 500 }}>(Optional; 8+ chars, 1 upper, 1 special)</span>
              </label>
              <input type="password" name="new_password" value={profile.new_password || ''} onChange={handleChange} placeholder="Leave blank to keep current password" style={inputStyle} />
              {profile.new_password && (
                <input
                  type="password"
                  value={currentPassword}
                  onChange={(e) => setCurrentPassword(e.target.value)}
                  placeholder="Enter current password to confirm password update"
                  required
                  style={{ ...inputStyle, marginTop: 8 }}
                />
              )}
            </div>

            <button
              type="submit"
              disabled={saving}
              style={{
                background: 'var(--primary)',
                color: '#ffffff',
                border: 'none',
                padding: '12px 24px',
                borderRadius: 6,
                cursor: saving ? 'not-allowed' : 'pointer',
                fontWeight: 700,
                fontSize: '0.9rem',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                gap: 8,
                opacity: saving ? 0.65 : 1,
                marginTop: 8,
              }}
            >
              <Save size={18} />
              {saving ? 'Saving Profile...' : 'Save Profile Changes'}
            </button>
          </form>
        )}
      </div>
    </div>
  );
};

export default ProfileSettings;
