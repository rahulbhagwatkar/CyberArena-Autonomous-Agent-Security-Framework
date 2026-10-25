import React, { useState, useEffect } from 'react';
import { api } from '../api/client';
import { AuditRecord } from '../types/experiment';
import {
  FileText,
  X,
  RefreshCw,
  ShieldCheck,
  RotateCcw,
  AlertTriangle,
  Server,
  Layers,
  Award,
  ChevronRight,
  ChevronDown,
} from 'lucide-react';

interface AuditLogModalProps {
  isOpen: boolean;
  onClose: () => void;
  experimentId?: string | null;
}

export const AuditLogModal: React.FC<AuditLogModalProps> = ({
  isOpen,
  onClose,
  experimentId,
}) => {
  const [logs, setLogs] = useState<AuditRecord[]>([]);
  const [loading, setLoading] = useState(false);
  const [scope, setScope] = useState<'current' | 'all'>(experimentId ? 'current' : 'all');
  const [filterType, setFilterType] = useState<string>('all');
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [expandedLogId, setExpandedLogId] = useState<number | null>(null);

  const fetchLogs = async (overrideScope?: 'current' | 'all') => {
    setLoading(true);
    const activeScope = overrideScope || scope;
    try {
      const expParam = activeScope === 'current' && experimentId ? experimentId : undefined;
      const records = await api.listAuditLogs(expParam, 500);
      setLogs(records);
    } catch (err) {
      console.error('Failed to load audit logs:', err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (isOpen) {
      const initialScope = experimentId ? 'current' : 'all';
      setScope(initialScope);
      fetchLogs(initialScope);
    }
  }, [isOpen, experimentId]);

  if (!isOpen) return null;

  const handleScopeChange = (newScope: 'current' | 'all') => {
    setScope(newScope);
    fetchLogs(newScope);
  };

  const filteredLogs = logs.filter((l) => {
    if (filterType !== 'all') {
      const type = (l.event_type || '').toLowerCase();
      if (filterType === 'security' && !['security', 'security_check', 'kill_switch'].includes(type)) return false;
      if (filterType !== 'security' && type !== filterType) return false;
    }
    if (searchQuery) {
      const q = searchQuery.toLowerCase();
      const matchAction = (l.action || '').toLowerCase().includes(q);
      const matchActor = (l.actor || '').toLowerCase().includes(q);
      const matchVm = l.vm_id ? l.vm_id.toLowerCase().includes(q) : false;
      const matchExp = l.experiment_id ? l.experiment_id.toLowerCase().includes(q) : false;
      const matchDetails = JSON.stringify(l.details || {}).toLowerCase().includes(q);
      return matchAction || matchActor || matchVm || matchExp || matchDetails;
    }
    return true;
  });

  const getEventBadge = (type: string) => {
    const t = (type || '').toLowerCase();
    switch (t) {
      case 'security':
      case 'security_check':
        return { color: '#f87171', bg: 'rgba(239, 68, 68, 0.15)', icon: ShieldCheck, label: 'Security' };
      case 'snapshot':
        return { color: '#38bdf8', bg: 'rgba(56, 189, 248, 0.15)', icon: Server, label: 'Snapshot' };
      case 'recovery':
        return { color: '#34d399', bg: 'rgba(52, 211, 153, 0.15)', icon: RotateCcw, label: 'Recovery' };
      case 'evaluation':
        return { color: '#fbbf24', bg: 'rgba(251, 191, 36, 0.15)', icon: Award, label: 'Evaluation' };
      case 'kill_switch':
        return { color: '#ef4444', bg: 'rgba(239, 68, 68, 0.25)', icon: AlertTriangle, label: 'Kill Switch' };
      default:
        return { color: '#94a3b8', bg: 'rgba(148, 163, 184, 0.15)', icon: Layers, label: type || 'Lifecycle' };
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
          maxWidth: '1000px',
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
                backgroundColor: 'rgba(56, 189, 248, 0.15)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
              }}
            >
              <FileText size={18} color="#38bdf8" />
            </div>
            <div>
              <h3 style={{ fontSize: '1.05rem', fontWeight: 700, color: '#ffffff', margin: 0 }}>
                Immutable Audit Log
              </h3>
              <p style={{ fontSize: '0.75rem', color: '#64748b', margin: '2px 0 0 0' }}>
                Cryptographically verifiable, persistent operations trail in SQLite
              </p>
            </div>
          </div>

          {/* Scope Selector */}
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            {experimentId && (
              <div
                style={{
                  display: 'flex',
                  backgroundColor: '#090d16',
                  borderRadius: '6px',
                  border: '1px solid #1e293b',
                  padding: '2px',
                }}
              >
                <button
                  onClick={() => handleScopeChange('current')}
                  style={{
                    padding: '4px 10px',
                    borderRadius: '4px',
                    fontSize: '0.72rem',
                    fontWeight: 600,
                    border: 'none',
                    cursor: 'pointer',
                    backgroundColor: scope === 'current' ? '#38bdf8' : 'transparent',
                    color: scope === 'current' ? '#0f172a' : '#94a3b8',
                  }}
                >
                  This Experiment
                </button>
                <button
                  onClick={() => handleScopeChange('all')}
                  style={{
                    padding: '4px 10px',
                    borderRadius: '4px',
                    fontSize: '0.72rem',
                    fontWeight: 600,
                    border: 'none',
                    cursor: 'pointer',
                    backgroundColor: scope === 'all' ? '#38bdf8' : 'transparent',
                    color: scope === 'all' ? '#0f172a' : '#94a3b8',
                  }}
                >
                  All System Records
                </button>
              </div>
            )}

            <button
              onClick={() => fetchLogs()}
              disabled={loading}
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
              <RefreshCw size={12} className={loading ? 'animate-spin' : ''} /> Refresh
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

        {/* Filters Bar */}
        <div
          style={{
            padding: '12px 20px',
            borderBottom: '1px solid #1e293b',
            display: 'flex',
            gap: '12px',
            flexWrap: 'wrap',
            alignItems: 'center',
            backgroundColor: '#090d16',
          }}
        >
          <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
            {['all', 'lifecycle', 'snapshot', 'recovery', 'evaluation', 'security'].map((t) => (
              <button
                key={t}
                onClick={() => setFilterType(t)}
                style={{
                  padding: '4px 10px',
                  borderRadius: '4px',
                  fontSize: '0.72rem',
                  fontWeight: 600,
                  cursor: 'pointer',
                  border: 'none',
                  backgroundColor: filterType === t ? '#38bdf8' : '#1e293b',
                  color: filterType === t ? '#0f172a' : '#94a3b8',
                  textTransform: 'capitalize',
                }}
              >
                {t}
              </button>
            ))}
          </div>
          <input
            type="text"
            placeholder="Search action, actor, VM, details..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            style={{
              flex: 1,
              minWidth: '220px',
              padding: '6px 12px',
              borderRadius: '6px',
              backgroundColor: '#0c1322',
              border: '1px solid #1e293b',
              color: '#ffffff',
              fontSize: '0.78rem',
            }}
          />
        </div>

        {/* Logs Table */}
        <div style={{ flex: 1, overflowY: 'auto', padding: '16px 20px' }}>
          {loading && logs.length === 0 ? (
            <div style={{ textAlign: 'center', padding: '50px 0', color: '#64748b' }}>
              <RefreshCw size={22} className="animate-spin" style={{ margin: '0 auto 10px auto' }} />
              Loading persistent audit records...
            </div>
          ) : filteredLogs.length === 0 ? (
            <div style={{ textAlign: 'center', padding: '50px 0', color: '#64748b' }}>
              <p style={{ margin: '0 0 12px 0', fontSize: '0.85rem' }}>
                No audit records matching your current filter.
              </p>
              {scope === 'current' && (
                <button
                  onClick={() => handleScopeChange('all')}
                  style={{
                    padding: '6px 14px',
                    borderRadius: '6px',
                    backgroundColor: '#1e293b',
                    border: '1px solid #38bdf8',
                    color: '#38bdf8',
                    fontSize: '0.75rem',
                    fontWeight: 600,
                    cursor: 'pointer',
                  }}
                >
                  View All Laboratory Audit Records
                </button>
              )}
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
              {filteredLogs.map((log, idx) => {
                const badge = getEventBadge(log.event_type);
                const Icon = badge.icon;
                const isExpanded = expandedLogId === (log.id || idx);

                return (
                  <div
                    key={log.id || idx}
                    style={{
                      backgroundColor: '#090d16',
                      border: '1px solid #1e293b',
                      borderRadius: '8px',
                      overflow: 'hidden',
                      transition: 'border-color 0.2s',
                    }}
                  >
                    <div
                      onClick={() => setExpandedLogId(isExpanded ? null : (log.id || idx))}
                      style={{
                        padding: '10px 14px',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: '12px',
                        cursor: 'pointer',
                        fontSize: '0.78rem',
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flex: 1, minWidth: 0 }}>
                        <span
                          style={{
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: '4px',
                            padding: '2px 8px',
                            borderRadius: '12px',
                            backgroundColor: badge.bg,
                            color: badge.color,
                            fontSize: '0.68rem',
                            fontWeight: 600,
                            whiteSpace: 'nowrap',
                          }}
                        >
                          <Icon size={11} /> {badge.label}
                        </span>

                        <span style={{ fontWeight: 700, color: '#ffffff' }}>
                          {log.action}
                        </span>

                        {log.vm_id && (
                          <span
                            style={{
                              backgroundColor: '#050811',
                              padding: '2px 6px',
                              borderRadius: '4px',
                              color: '#34d399',
                              fontSize: '0.7rem',
                              fontFamily: 'monospace',
                            }}
                          >
                            {log.vm_id}
                          </span>
                        )}

                        <span style={{ color: '#64748b', fontSize: '0.72rem' }}>
                          by <strong style={{ color: '#94a3b8' }}>{log.actor}</strong>
                        </span>
                      </div>

                      <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                        <span style={{ color: '#64748b', fontSize: '0.72rem', whiteSpace: 'nowrap' }}>
                          {log.timestamp ? new Date(log.timestamp).toLocaleTimeString() : '-'}
                        </span>
                        {isExpanded ? <ChevronDown size={14} color="#94a3b8" /> : <ChevronRight size={14} color="#64748b" />}
                      </div>
                    </div>

                    {/* Collapsible Details */}
                    {isExpanded && (
                      <div
                        style={{
                          padding: '12px 14px',
                          borderTop: '1px solid #1e293b',
                          backgroundColor: '#050811',
                          fontSize: '0.75rem',
                        }}
                      >
                        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: '8px', marginBottom: '10px' }}>
                          <div>
                            <span style={{ color: '#64748b' }}>Log ID: </span>
                            <span style={{ color: '#e2e8f0', fontFamily: 'monospace' }}>#{log.id}</span>
                          </div>
                          <div>
                            <span style={{ color: '#64748b' }}>Experiment: </span>
                            <span style={{ color: '#38bdf8', fontFamily: 'monospace' }}>{log.experiment_id || 'System / Global'}</span>
                          </div>
                          <div>
                            <span style={{ color: '#64748b' }}>Timestamp: </span>
                            <span style={{ color: '#e2e8f0' }}>{log.timestamp}</span>
                          </div>
                        </div>

                        <div>
                          <div style={{ color: '#94a3b8', fontWeight: 600, marginBottom: '4px' }}>Event Payload:</div>
                          <pre
                            style={{
                              margin: 0,
                              padding: '10px',
                              borderRadius: '6px',
                              backgroundColor: '#090d16',
                              border: '1px solid #1e293b',
                              fontFamily: 'monospace',
                              fontSize: '0.72rem',
                              color: '#cbd5e1',
                              overflowX: 'auto',
                            }}
                          >
                            {JSON.stringify(log.details || {}, null, 2)}
                          </pre>
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
