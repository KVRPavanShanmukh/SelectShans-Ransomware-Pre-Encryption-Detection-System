import { API_URL } from '../config';
import React, { useState, useEffect, useRef } from 'react';
import { Terminal as TerminalIcon, X } from 'lucide-react';

const BetaTerminal = ({ jwtToken, betaToken, onClose }) => {
  const [history, setHistory] = useState([
    { type: 'system', text: 'SelectShans Shiki-kan Terminal — Authenticated Core Session' },
    { type: 'system', text: 'Commands: architecture (monitored folder tree) | status (system health, entropies, safety score) | processes (limited) | help' },
  ]);
  const [input, setInput] = useState('');
  const [isProcessing, setIsProcessing] = useState(false);
  const terminalEndRef = useRef(null);

  useEffect(() => {
    if (terminalEndRef.current) {
      terminalEndRef.current.scrollIntoView({ behavior: 'smooth' });
    }
  }, [history]);

  const executeCommand = async (rawCmd) => {
    const cmd = rawCmd.trim();
    if (!cmd || isProcessing) return;

    setInput('');
    setHistory((prev) => [...prev, { type: 'user', text: `shikikan@selectshans:~$ ${cmd}` }]);
    setIsProcessing(true);

    try {
      const response = await fetch(`${API_URL}/api/beta/terminal`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${jwtToken}`,
          'X-Beta-Token': betaToken,
        },
        body: JSON.stringify({ command: cmd }),
      });

      const data = await response.json();
      if (response.ok) {
        setHistory((prev) => [...prev, { type: 'output', text: data.output }]);
      } else {
        setHistory((prev) => [...prev, { type: 'error', text: data.error || 'Execution failed' }]);
      }
    } catch {
      setHistory((prev) => [...prev, { type: 'error', text: 'Connection to Shiki-kan layer failed' }]);
    }

    setIsProcessing(false);
  };

  const handleCommand = async (e) => {
    e.preventDefault();
    await executeCommand(input);
  };

  return (
    <div style={{ padding: 28, height: 'calc(100vh - 80px)', display: 'flex', flexDirection: 'column' }}>
      <div style={{
        display: 'flex',
        flexDirection: 'column',
        flex: 1,
        background: 'var(--bg-card)',
        border: '1px solid var(--primary)',
        borderRadius: 10,
        boxShadow: '0 12px 35px rgba(15, 23, 42, 0.12)',
        fontFamily: 'JetBrains Mono, monospace',
        overflow: 'hidden',
      }}>
        <div style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          background: 'var(--bg-section)',
          padding: '12px 18px',
          borderBottom: '1px solid var(--card-border)',
        }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <TerminalIcon size={18} color="var(--primary)" />
            <span style={{ fontSize: '0.9rem', fontWeight: 800, color: 'var(--primary-bright)', textTransform: 'uppercase', letterSpacing: 1 }}>
              Shiki-kan Core Console
            </span>
          </div>
          <button onClick={onClose} style={{ color: 'var(--danger)', cursor: 'pointer', display: 'flex', alignItems: 'center' }}>
            <X size={18} />
          </button>
        </div>

        <div style={{ flex: 1, padding: 18, overflowY: 'auto', background: '#0f172a', fontSize: '0.84rem' }}>
          {history.map((line, idx) => (
            <div
              key={idx}
              style={{
                marginBottom: 8,
                color: line.type === 'error' ? '#f87171' : line.type === 'user' ? '#ffffff' : '#93c5fd',
                whiteSpace: 'pre-wrap',
                lineHeight: 1.55,
              }}
            >
              {line.text}
            </div>
          ))}
          {isProcessing && <div style={{ color: '#60a5fa' }}>Processing query...</div>}
          <div ref={terminalEndRef} />
        </div>

        <form onSubmit={handleCommand} style={{
          display: 'flex',
          alignItems: 'center',
          background: 'var(--bg-section)',
          padding: '12px 18px',
          borderTop: '1px solid var(--card-border)',
        }}>
          <span style={{ color: 'var(--primary-bright)', marginRight: 10, fontWeight: 700, fontSize: '0.84rem' }}>
            shikikan@selectshans:~$
          </span>
          <input
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Enter command (help, status, architecture, processes)..."
            style={{
              flex: 1,
              background: 'transparent',
              border: 'none',
              color: 'var(--text-primary)',
              fontFamily: 'JetBrains Mono, monospace',
              fontSize: '0.86rem',
              outline: 'none',
            }}
            disabled={isProcessing}
            autoFocus
          />
        </form>
      </div>
    </div>
  );
};

export default BetaTerminal;
