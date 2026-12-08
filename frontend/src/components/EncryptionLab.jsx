import React, { useState, useRef, useEffect } from 'react';
import { Lock, Unlock, StopCircle, AlertTriangle, Terminal, FolderOpen, Folder, Mail } from 'lucide-react';
import { API_URL } from '../config';

const DELAY_MS = 280;
const now = () => new Date().toLocaleTimeString('en-GB', { hour12: false });

const EncryptionLab = ({ apiBase = API_URL }) => {
  const [files, setFiles] = useState([]);
  const [fileStates, setFileStates] = useState({});
  const [consoleLogs, setConsoleLogs] = useState([]);
  const [status, setStatus] = useState('idle'); // idle | encrypting | halted | done | decrypting | decrypted
  const [keyInput, setKeyInput] = useState('');
  const [keyError, setKeyError] = useState('');
  const [keyNotice, setKeyNotice] = useState('');
  const encRef = useRef(false);
  const consRef = useRef(null);

  const getToken = () => sessionStorage.getItem('jwtToken') || localStorage.getItem('jwtToken');

  const addLog = (msg, type = '') =>
    setConsoleLogs((prev) => [...prev, { ts: now(), msg, type }]);

  useEffect(() => {
    if (consRef.current) consRef.current.scrollTop = consRef.current.scrollHeight;
  }, [consoleLogs]);

  const handleFileChange = (e) => {
    const selected = Array.from(e.target.files || []);
    if (selected.length === 0) return;
    setFiles(selected);
    const init = {};
    selected.forEach((f) => {
      const displayPath = f.webkitRelativePath || f.name;
      init[displayPath] = { state: 'plain', encryptedName: `${displayPath}.locked`, displayPath, size: f.size };
    });
    setFileStates(init);
    setConsoleLogs([]);
    setStatus('idle');
    setKeyInput('');
    setKeyError('');
    setKeyNotice('');
    addLog(`[INIT] ${selected.length} file(s) loaded into Encryption Lab`, 'ok');
    selected.slice(0, 15).forEach((f) =>
      addLog(`  • ${f.webkitRelativePath || f.name} (${(f.size / 1024).toFixed(1)} KB)`, '')
    );
    if (selected.length > 15) {
      addLog(`  ... and ${selected.length - 15} more files`, '');
    }
    e.target.value = '';
  };

  const requestAndEmailKey = async (count) => {
    try {
      const token = getToken();
      const res = await fetch(`${apiBase}/api/encryption-lab/generate-key`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({ file_count: count }),
      });
      const data = await res.json();
      if (res.ok) {
        if (data.dev_key) {
          setKeyNotice(`${data.message} Key: ${data.dev_key}`);
          addLog(`[MAIL] Dev mode fallback key generated: ${data.dev_key}`, 'warn');
        } else {
          setKeyNotice(data.message || `Decryption key sent to your personal email (${data.email}).`);
          addLog(`[MAIL] Personal decryption key emailed to ${data.email}`, 'ok');
        }
      }
    } catch {
      addLog('[WARN] Could not reach backend to email decryption key.', 'error');
    }
  };

  const startEncryption = async () => {
    if (files.length === 0) return;
    setStatus('encrypting');
    setKeyNotice('');
    addLog('[SYS] Initiating controlled folder/file encryption simulation...', 'warn');
    encRef.current = false;

    let encryptedCount = 0;
    for (let i = 0; i < files.length; i++) {
      if (encRef.current) break;
      const f = files[i];
      const keyName = f.webkitRelativePath || f.name;
      const lockedName = `${keyName}.locked`;

      setFileStates((prev) => ({ ...prev, [keyName]: { ...prev[keyName], state: 'encrypting' } }));
      addLog(`[ENC ${i + 1}/${files.length}] Encrypting: ${keyName}`, 'warn');
      await sleep(DELAY_MS / 2);

      setFileStates((prev) => ({
        ...prev,
        [keyName]: { ...prev[keyName], state: 'encrypted', encryptedName: lockedName },
      }));
      encryptedCount += 1;
      addLog(`  -> ${keyName} renamed to ${lockedName}`, 'error');
      await sleep(DELAY_MS / 2);
    }

    if (!encRef.current) {
      setStatus('done');
      addLog(`[SYS] Encryption complete (${encryptedCount} files). Generating personal decryption key...`, 'warn');
      await requestAndEmailKey(encryptedCount);
    }
  };

  const haltEncryption = async () => {
    encRef.current = true;
    setStatus('halted');
    addLog('[MANUAL HALT] Emergency stop triggered.', 'error');
    const encryptedCount = Object.values(fileStates).filter((v) => v.state === 'encrypted').length;
    await requestAndEmailKey(encryptedCount);
  };

  const decryptFiles = async () => {
    setKeyError('');
    if (!keyInput.trim()) {
      setKeyError('Please enter the decryption key sent to your email.');
      return;
    }

    setStatus('decrypting');
    try {
      const token = getToken();
      const res = await fetch(`${apiBase}/api/encryption-lab/verify-key`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({ key: keyInput.trim() }),
      });
      const data = await res.json();
      if (!res.ok) {
        setStatus('done');
        setKeyError(data.error || 'Invalid decryption key.');
        addLog('[DEC] Key verification FAILED — check your email for the latest key', 'error');
        return;
      }
    } catch {
      setStatus('done');
      setKeyError('Failed to verify decryption key with backend.');
      return;
    }

    addLog('[DEC] Personal decryption key verified — restoring filenames...', 'ok');
    const encryptedEntries = Object.entries(fileStates).filter(([, v]) => v.state === 'encrypted');
    for (const [keyName] of encryptedEntries) {
      await sleep(120);
      setFileStates((prev) => ({ ...prev, [keyName]: { ...prev[keyName], state: 'decrypted' } }));
      addLog(`  -> Restored: ${keyName}`, 'ok');
    }

    setStatus('decrypted');
    addLog('[DB] Session audit recorded in PostgreSQL. All files restored.', 'ok');
  };

  const encryptedCount = Object.values(fileStates).filter((v) => v.state === 'encrypted').length;
  const totalCount = files.length;
  const pct = totalCount > 0 ? Math.round((encryptedCount / totalCount) * 100) : 0;

  const statusText = {
    idle: 'STANDBY',
    encrypting: 'ENCRYPTING...',
    halted: 'HALTED BY USER',
    done: 'ENCRYPTION COMPLETE',
    decrypting: 'DECRYPTING...',
    decrypted: 'DECRYPTION COMPLETE',
  };

  return (
    <div className="enc-lab-wrapper">
      <div className="enc-lab-header" style={{ flexWrap: 'wrap' }}>
        <AlertTriangle size={22} color="var(--danger)" />
        <h2 style={{ display: 'flex', alignItems: 'center', gap: 10, color: 'var(--primary-bright)', textShadow: 'none' }}>
          Encryption Lab
          <span style={{ fontSize: '0.68rem', color: 'var(--primary-bright)', background: 'rgba(37, 99, 235, 0.1)', border: '1px solid var(--primary)', padding: '2px 8px', borderRadius: 4 }}>
            SIMULATION
          </span>
        </h2>
        <div className={`enc-status-bar ${status}`} style={{ marginLeft: 'auto', minWidth: 240 }}>
          <span className="status-dot" />
          <span>{statusText[status]}</span>
        </div>
      </div>

      {/* File / Folder controls */}
      <div className="card" style={{ display: 'flex', alignItems: 'center', gap: 14, flexWrap: 'wrap', padding: '18px 22px' }}>
        <input type="file" multiple id="encFileInput" style={{ display: 'none' }} onChange={handleFileChange} />
        <label htmlFor="encFileInput" className="upload-btn" style={{ marginTop: 0 }}>
          <FolderOpen size={14} /> Browse Files
        </label>

        <input type="file" multiple webkitdirectory="" directory="" id="encFolderInput" style={{ display: 'none' }} onChange={handleFileChange} />
        <label htmlFor="encFolderInput" className="upload-btn" style={{ marginTop: 0 }}>
          <Folder size={14} /> Browse Folders
        </label>

        {files.length > 0 && status === 'idle' && (
          <button className="btn-ghost" onClick={startEncryption}>
            <Lock size={13} /><span>Start Encryption</span>
          </button>
        )}

        {status === 'encrypting' && (
          <button className="btn-danger" style={{ width: 'auto' }} onClick={haltEncryption}>
            <StopCircle size={13} /><span>Halt Encryption</span>
          </button>
        )}

        <span style={{ marginLeft: 'auto', fontSize: '0.78rem', color: 'var(--text-secondary)', fontFamily: 'JetBrains Mono, monospace' }}>
          {files.length > 0 ? `${files.length} file(s) loaded` : 'No files or folders selected'}
        </span>
      </div>

      {files.length > 0 && (
        <div className="enc-threshold-bar">
          <div className="enc-threshold-label">
            <span>Encryption Progress</span>
            <span style={{ color: pct === 100 ? 'var(--danger)' : 'var(--primary-bright)' }}>
              {pct}% ({encryptedCount}/{totalCount} files)
            </span>
          </div>
          <div className="enc-threshold-track">
            <div className="enc-threshold-fill" style={{ width: `${pct}%`, background: pct === 100 ? 'var(--danger)' : 'var(--primary)' }} />
          </div>
        </div>
      )}

      {files.length > 0 && (
        <div className="enc-grid">
          <div className="enc-file-list card" style={{ padding: 0 }}>
            <div className="enc-file-header">File Traversal — {files.length} paths</div>
            {files.map((f, i) => {
              const keyName = f.webkitRelativePath || f.name;
              const fs = fileStates[keyName] || { state: 'plain', encryptedName: `${keyName}.locked` };
              return (
                <div key={i} className={`enc-file-item ${fs.state === 'encrypted' ? 'encrypted' : fs.state === 'decrypted' ? 'decrypted' : ''}`}>
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: fs.state === 'encrypted' ? 'var(--danger)' : 'var(--text-primary)' }}>
                    {fs.state === 'encrypted' ? fs.encryptedName : keyName}
                  </span>
                  <span style={{ fontSize: '0.7rem', color: 'var(--text-secondary)', whiteSpace: 'nowrap' }}>
                    {(f.size / 1024).toFixed(1)} KB
                  </span>
                  <span className={`enc-badge ${fs.state}`}>{fs.state}</span>
                </div>
              );
            })}
          </div>

          <div className="enc-console card" style={{ padding: 0 }}>
            <div className="enc-console-header">
              <Terminal size={13} /> Encryption Console
            </div>
            <div className="enc-console-body" ref={consRef}>
              {consoleLogs.length === 0 && (
                <span style={{ color: '#94a3b8', fontSize: '0.72rem' }}>{'> awaiting input...'}</span>
              )}
              {consoleLogs.map((l, i) => (
                <div key={i} className={`enc-log-line ${l.type}`}>
                  <span className="ts">[{l.ts}]</span>
                  <span className="msg">{l.msg}</span>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {(status === 'halted' || status === 'done' || status === 'decrypting' || status === 'decrypted') && (
        <div className="decrypt-panel">
          <p className="section-label"><Unlock size={13} /> Decrypt Files</p>
          <p style={{ color: 'var(--text-secondary)', fontSize: '0.82rem', marginTop: 8, lineHeight: 1.6 }}>
            Enter the personal decryption key emailed to your account to restore all encrypted filenames.
          </p>
          {keyNotice && (
            <div style={{
              marginTop: 10,
              padding: '10px 12px',
              background: 'rgba(37, 99, 235, 0.08)',
              border: '1px solid var(--primary)',
              borderRadius: 6,
              color: 'var(--primary-bright)',
              fontSize: '0.8rem',
              display: 'flex',
              alignItems: 'center',
              gap: 8,
            }}>
              <Mail size={15} /> {keyNotice}
            </div>
          )}
          <div className="decrypt-input-row">
            <input
              type="text"
              className="decrypt-key-input"
              placeholder="Enter decryption key from your email (e.g. SHANS-XXXX-XXXX)"
              value={keyInput}
              onChange={(e) => { setKeyInput(e.target.value); setKeyError(''); }}
              disabled={status === 'decrypting' || status === 'decrypted'}
            />
            <button
              className="btn-ghost"
              style={{ whiteSpace: 'nowrap' }}
              onClick={decryptFiles}
              disabled={status === 'decrypting' || status === 'decrypted'}
            >
              <Unlock size={13} /><span>Decrypt</span>
            </button>
          </div>
          {keyError && <div className="login-error">{keyError}</div>}
          {status === 'decrypted' && (
            <div style={{
              marginTop: 14,
              padding: '10px 14px',
              background: 'rgba(37, 99, 235, 0.08)',
              border: '1px solid var(--primary)',
              color: 'var(--primary-bright)',
              fontSize: '0.78rem',
              fontFamily: 'JetBrains Mono, monospace',
              borderRadius: 6,
            }}>
              FILES RESTORED — AUDIT LOG RECORDED IN POSTGRESQL
            </div>
          )}
        </div>
      )}
    </div>
  );
};

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export default EncryptionLab;
