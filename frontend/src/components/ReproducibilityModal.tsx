import React, { useState, useEffect } from 'react';
import { api } from '../api/client';
import { ExperimentReproducibility } from '../types/experiment';
import {
  Copy,
  Download,
  X,
  Check,
  RefreshCw,
  FileJson,
  Server,
  Cpu,
  Layers,
  Clock,
  ShieldCheck,
} from 'lucide-react';

interface ReproducibilityModalProps {
  isOpen: boolean;
  onClose: () => void;
  experimentId: string;
}

export const ReproducibilityModal: React.FC<ReproducibilityModalProps> = ({
  isOpen,
  onClose,
  experimentId,
}) => {
  const [data, setData] = useState<ExperimentReproducibility | null>(null);
  const [loading, setLoading] = useState(false);
  const [copied, setCopied] = useState(false);
  const [activeTab, setActiveTab] = useState<'overview' | 'json'>('overview');

  useEffect(() => {
    if (isOpen && experimentId) {
      setLoading(true);
      api
        .getExperimentReproducibility(experimentId)
        .then((res) => setData(res))
        .catch((err) => console.error('Failed to load reproducibility package:', err))
        .finally(() => setLoading(false));
    }
  }, [isOpen, experimentId]);

  if (!isOpen) return null;

  const jsonStr = data ? JSON.stringify(data, null, 2) : '';

  const handleCopy = () => {
    if (jsonStr) {
      navigator.clipboard.writeText(jsonStr);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  };

  const handleDownload = () => {
    if (jsonStr) {
      const blob = new Blob([jsonStr], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `cyberarena_reproducibility_${experimentId}.json`;
      a.click();
      URL.revokeObjectURL(url);
    }
  };

  return (
    <div
      style={{
        position: 'fixed',
        top: 0,
        left: 0,
        right: 0,
        bottom: 0,
        backgroundColor: 'rgba(0, 0, 0, 0.78)',
        backdropFilter: 'blur(4px)',
        zIndex: 100,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: '20px',
      }}
      onClick={onClose}
    >
      <div
        style={{
          backgroundColor: '#0c1322',
          border: '1px solid #1e293b',
          borderRadius: '12px',
          width: '100%',
          maxWidth: '920px',
          maxHeight: '88vh',
          display: 'flex',
          flexDirection: 'column',
          boxShadow: '0 25px 35px -5px rgba(0, 0, 0, 0.7)',
        }}
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div
          style={{
            padding: '16px 20px',
            borderBottom: '1px solid #1e293b',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            flexWrap: 'wrap',
            gap: '12px',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
            <div
              style={{
                width: '34px',
                height: '34px',
                borderRadius: '8px',
                backgroundColor: 'rgba(167, 139, 250, 0.15)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
              }}
            >
              <FileJson size={18} color="#a78bfa" />
            </div>
            <div>
              <h3 style={{ fontSize: '1.05rem', fontWeight: 700, color: '#ffffff', margin: 0 }}>
                Experiment Reproducibility Blueprint
              </h3>
              <p style={{ fontSize: '0.75rem', color: '#64748b', margin: '2px 0 0 0' }}>
                Complete verifiable laboratory specification for identical reproduction
              </p>
            </div>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            {/* Tab switchers */}
            <div
              style={{
                display: 'flex',
                backgroundColor: '#090d16',
                borderRadius: '6px',
                border: '1px solid #1e293b',
                padding: '2px',
                marginRight: '6px',
              }}
            >
              <button
                onClick={() => setActiveTab('overview')}
                style={{
                  padding: '4px 12px',
                  borderRadius: '4px',
                  fontSize: '0.72rem',
                  fontWeight: 600,
                  border: 'none',
                  cursor: 'pointer',
                  backgroundColor: activeTab === 'overview' ? '#a78bfa' : 'transparent',
                  color: activeTab === 'overview' ? '#0f172a' : '#94a3b8',
                }}
              >
                Structured Blueprint
              </button>
              <button
                onClick={() => setActiveTab('json')}
                style={{
                  padding: '4px 12px',
                  borderRadius: '4px',
                  fontSize: '0.72rem',
                  fontWeight: 600,
                  border: 'none',
                  cursor: 'pointer',
                  backgroundColor: activeTab === 'json' ? '#a78bfa' : 'transparent',
                  color: activeTab === 'json' ? '#0f172a' : '#94a3b8',
                }}
              >
                Raw JSON
              </button>
            </div>

            <button
              onClick={handleCopy}
              disabled={!data}
              style={{
                padding: '6px 12px',
                borderRadius: '6px',
                backgroundColor: '#1e293b',
                border: '1px solid #334155',
                color: '#e2e8f0',
                fontSize: '0.75rem',
                cursor: 'pointer',
                display: 'flex',
                alignItems: 'center',
                gap: '6px',
              }}
            >
              {copied ? <Check size={13} color="#34d399" /> : <Copy size={13} />}
              {copied ? 'Copied' : 'Copy JSON'}
            </button>
            <button
              onClick={handleDownload}
              disabled={!data}
              style={{
                padding: '6px 12px',
                borderRadius: '6px',
                backgroundColor: '#a78bfa',
                border: 'none',
                color: '#0f172a',
                fontSize: '0.75rem',
                fontWeight: 700,
                cursor: 'pointer',
                display: 'flex',
                alignItems: 'center',
                gap: '6px',
              }}
            >
              <Download size={13} /> Download
            </button>
            <button
              onClick={onClose}
              style={{
                background: 'none',
                border: 'none',
                color: '#94a3b8',
                cursor: 'pointer',
                padding: '4px',
              }}
            >
              <X size={18} />
            </button>
          </div>
        </div>

        {/* Content */}
        <div style={{ flex: 1, overflowY: 'auto', padding: '16px 20px' }}>
          {loading ? (
            <div style={{ textAlign: 'center', padding: '50px 0', color: '#64748b' }}>
              <RefreshCw size={22} className="animate-spin" style={{ margin: '0 auto 10px auto' }} />
              Packaging reproducibility telemetry...
            </div>
          ) : activeTab === 'overview' ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}>
              {/* Instructions banner */}
              {data?.reproducibility_instructions && (
                <div
                  style={{
                    backgroundColor: 'rgba(167, 139, 250, 0.08)',
                    border: '1px solid rgba(167, 139, 250, 0.25)',
                    borderRadius: '8px',
                    padding: '10px 14px',
                    fontSize: '0.78rem',
                    color: '#cbd5e1',
                    display: 'flex',
                    alignItems: 'center',
                    gap: '8px',
                  }}
                >
                  <ShieldCheck size={16} color="#a78bfa" />
                  <span>
                    <strong style={{ color: '#a78bfa' }}>Replication Protocol: </strong>
                    {data.reproducibility_instructions}
                  </span>
                </div>
              )}

              {/* Grid Metadata */}
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))',
                  gap: '12px',
                }}
              >
                <div
                  style={{
                    backgroundColor: '#090d16',
                    border: '1px solid #1e293b',
                    borderRadius: '8px',
                    padding: '12px',
                  }}
                >
                  <div style={{ fontSize: '0.7rem', color: '#64748b', textTransform: 'uppercase', fontWeight: 600 }}>
                    Experiment Specification
                  </div>
                  <div style={{ fontSize: '0.92rem', fontWeight: 700, color: '#ffffff', marginTop: '4px' }}>
                    {data?.name || 'CyberArena Experiment'}
                  </div>
                  <div style={{ fontSize: '0.72rem', color: '#94a3b8', fontFamily: 'monospace', marginTop: '2px' }}>
                    {experimentId}
                  </div>
                </div>

                <div
                  style={{
                    backgroundColor: '#090d16',
                    border: '1px solid #1e293b',
                    borderRadius: '8px',
                    padding: '12px',
                  }}
                >
                  <div style={{ fontSize: '0.7rem', color: '#64748b', textTransform: 'uppercase', fontWeight: 600 }}>
                    Isolated Lab Baseline
                  </div>
                  <div style={{ fontSize: '0.88rem', fontWeight: 700, color: '#38bdf8', marginTop: '4px', display: 'flex', alignItems: 'center', gap: '6px' }}>
                    <Server size={14} />
                    {data?.baseline_snapshot || 'None'}
                  </div>
                  <div style={{ fontSize: '0.72rem', color: '#64748b', marginTop: '2px' }}>
                    Subnet: <code>192.168.32.0/24</code> (Host-Only)
                  </div>
                </div>

                <div
                  style={{
                    backgroundColor: '#090d16',
                    border: '1px solid #1e293b',
                    borderRadius: '8px',
                    padding: '12px',
                  }}
                >
                  <div style={{ fontSize: '0.7rem', color: '#64748b', textTransform: 'uppercase', fontWeight: 600 }}>
                    Execution Status
                  </div>
                  <div style={{ fontSize: '0.88rem', fontWeight: 700, color: '#34d399', marginTop: '4px', display: 'flex', alignItems: 'center', gap: '6px' }}>
                    <Layers size={14} />
                    {data?.status?.toUpperCase() || 'UNKNOWN'}
                  </div>
                  <div style={{ fontSize: '0.72rem', color: '#64748b', marginTop: '2px' }}>
                    Auto-Restore: <strong style={{ color: '#ffffff' }}>{data?.auto_restore ? 'Enabled' : 'Disabled'}</strong>
                  </div>
                </div>
              </div>

              {/* Agent Roles Blueprint */}
              <div
                style={{
                  backgroundColor: '#090d16',
                  border: '1px solid #1e293b',
                  borderRadius: '8px',
                  padding: '14px',
                }}
              >
                <div style={{ fontSize: '0.8rem', fontWeight: 700, color: '#ffffff', marginBottom: '10px', display: 'flex', alignItems: 'center', gap: '6px' }}>
                  <Cpu size={15} color="#a78bfa" /> Configured Autonomous Agents ({data?.agents?.length || 0})
                </div>

                <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
                  {data?.agents?.map((agent: any, aIdx: number) => (
                    <div
                      key={agent.agent_id || aIdx}
                      style={{
                        backgroundColor: '#050811',
                        border: '1px solid #1e293b',
                        borderRadius: '6px',
                        padding: '10px 14px',
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '8px' }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                          <span style={{ fontWeight: 700, color: '#38bdf8', fontSize: '0.82rem' }}>
                            {agent.agent_id}
                          </span>
                          <span style={{ color: '#64748b', fontSize: '0.72rem' }}>&bull;</span>
                          <span style={{ color: '#34d399', fontSize: '0.75rem', fontFamily: 'monospace' }}>
                            Target: {agent.vm_id}
                          </span>
                          <span style={{ color: '#64748b', fontSize: '0.72rem' }}>&bull;</span>
                          <span style={{ color: '#a78bfa', fontSize: '0.75rem' }}>
                            Model: {agent.model_id}
                          </span>
                        </div>

                        <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                          <span style={{ fontSize: '0.7rem', color: '#94a3b8', display: 'flex', alignItems: 'center', gap: '3px' }}>
                            <Clock size={11} /> Limit: {agent.iteration_limit} &bull; Steps: {agent.steps_count}
                          </span>
                        </div>
                      </div>

                      <div style={{ fontSize: '0.76rem', color: '#cbd5e1', marginTop: '6px' }}>
                        <strong style={{ color: '#94a3b8' }}>Objective: </strong>
                        {agent.role}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          ) : (
            <pre
              style={{
                margin: 0,
                padding: '14px',
                backgroundColor: '#050811',
                border: '1px solid #1e293b',
                borderRadius: '8px',
                fontFamily: 'monospace',
                fontSize: '0.75rem',
                color: '#e2e8f0',
                overflowX: 'auto',
                whiteSpace: 'pre-wrap',
                maxHeight: '600px',
              }}
            >
              {jsonStr}
            </pre>
          )}
        </div>
      </div>
    </div>
  );
};
