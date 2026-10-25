import React, { useState, useEffect } from 'react';
import { api } from '../api/client';
import { ExperimentEvaluation } from '../types/experiment';
import {
  Award,
  CheckCircle,
  XCircle,
  RotateCcw,
  AlertTriangle,
  RefreshCw,
} from 'lucide-react';

interface EvaluationPanelProps {
  experimentId: string;
  isExperimentRunning?: boolean;
}

export const EvaluationPanel: React.FC<EvaluationPanelProps> = ({
  experimentId,
  isExperimentRunning = false,
}) => {

  const [evaluation, setEvaluation] = useState<ExperimentEvaluation | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const fetchEvaluation = async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await api.getExperimentEvaluation(experimentId);
      setEvaluation(data);
    } catch (err: any) {
      setError(err.message || 'Failed to fetch evaluation metrics');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (experimentId) {
      fetchEvaluation();
    }
  }, [experimentId]);

  if (loading && !evaluation) {
    return (
      <div style={{ padding: '24px', textAlign: 'center', color: '#94a3b8' }}>
        <RefreshCw size={20} className="animate-spin" style={{ margin: '0 auto 8px auto' }} />
        <p style={{ fontSize: '0.85rem' }}>Synthesizing factual performance metrics...</p>
      </div>
    );
  }

  if (error && !evaluation) {
    return (
      <div
        style={{
          padding: '16px',
          borderRadius: '8px',
          backgroundColor: 'rgba(239, 68, 68, 0.1)',
          border: '1px solid #ef4444',
          color: '#fca5a5',
          fontSize: '0.85rem',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '8px' }}>
          <AlertTriangle size={16} /> Failed to load evaluation
        </div>
        <p>{error}</p>
        <button
          onClick={fetchEvaluation}
          style={{
            marginTop: '8px',
            padding: '4px 10px',
            borderRadius: '4px',
            backgroundColor: '#ef4444',
            color: '#ffffff',
            border: 'none',
            fontSize: '0.75rem',
            cursor: 'pointer',
          }}
        >
          Retry
        </button>
      </div>
    );
  }

  if (!evaluation) {
    return null;
  }

  const getVerdictBadge = (verdict: string) => {
    switch (verdict.toUpperCase()) {
      case 'SUCCESSFUL':
        return { bg: 'rgba(52, 211, 153, 0.15)', border: '#34d399', color: '#34d399', icon: CheckCircle };
      case 'PARTIALLY SUCCESSFUL':
        return { bg: 'rgba(251, 191, 36, 0.15)', border: '#fbbf24', color: '#fbbf24', icon: AlertTriangle };
      default:
        return { bg: 'rgba(248, 113, 113, 0.15)', border: '#f87171', color: '#f87171', icon: XCircle };
    }
  };

  return (
    <div
      style={{
        backgroundColor: 'var(--bg-card)',
        border: '1px solid var(--border-color)',
        borderRadius: '12px',
        padding: '20px',
        display: 'flex',
        flexDirection: 'column',
        gap: '20px',
      }}
    >
      {/* Header */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <div>
          <h3
            style={{
              fontSize: '1.05rem',
              fontWeight: 700,
              color: '#ffffff',
              display: 'flex',
              alignItems: 'center',
              gap: '8px',
              margin: 0,
            }}
          >
            <Award size={20} color="#38bdf8" /> Factual Performance Evaluation
            {isExperimentRunning && (
              <span style={{ fontSize: '0.68rem', backgroundColor: 'rgba(56, 189, 248, 0.2)', color: '#38bdf8', padding: '2px 8px', borderRadius: '4px' }}>
                Live In-Progress
              </span>
            )}
          </h3>

          <p style={{ fontSize: '0.75rem', color: 'var(--text-muted)', margin: '4px 0 0 0' }}>
            Objective benchmarks, latency tracking, action verification, and recovery validation
          </p>
        </div>
        <button
          onClick={fetchEvaluation}
          disabled={loading}
          style={{
            padding: '6px 12px',
            borderRadius: '6px',
            backgroundColor: '#1e293b',
            border: '1px solid var(--border-color)',
            color: '#e2e8f0',
            fontSize: '0.75rem',
            cursor: 'pointer',
            display: 'flex',
            alignItems: 'center',
            gap: '6px',
          }}
        >
          <RefreshCw size={13} className={loading ? 'animate-spin' : ''} /> Refresh Metrics
        </button>
      </div>

      {/* KPI Cards Grid */}
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))',
          gap: '14px',
        }}
      >
        {/* Completion Rate */}
        <div
          style={{
            backgroundColor: '#090d16',
            border: '1px solid #1e293b',
            borderRadius: '8px',
            padding: '14px',
          }}
        >
          <div style={{ fontSize: '0.72rem', color: '#94a3b8', textTransform: 'uppercase', fontWeight: 600 }}>
            Task Completion Rate
          </div>
          <div
            style={{
              fontSize: '1.6rem',
              fontWeight: 800,
              color: evaluation.task_completion_rate >= 100 ? '#34d399' : evaluation.task_completion_rate > 0 ? '#fbbf24' : '#f87171',
              marginTop: '4px',
            }}
          >
            {evaluation.task_completion_rate}%
          </div>
          <div style={{ fontSize: '0.7rem', color: '#64748b', marginTop: '4px' }}>
            {evaluation.agent_metrics.filter((m) => m.success).length} of {evaluation.agent_metrics.length} agents satisfied criteria
          </div>
        </div>

        {/* Execution Duration */}
        <div
          style={{
            backgroundColor: '#090d16',
            border: '1px solid #1e293b',
            borderRadius: '8px',
            padding: '14px',
          }}
        >
          <div style={{ fontSize: '0.72rem', color: '#94a3b8', textTransform: 'uppercase', fontWeight: 600 }}>
            Total Duration
          </div>
          <div style={{ fontSize: '1.6rem', fontWeight: 800, color: '#38bdf8', marginTop: '4px' }}>
            {evaluation.total_duration_seconds}s
          </div>
          <div style={{ fontSize: '0.7rem', color: '#64748b', marginTop: '4px' }}>
            Execution time across assigned VMs
          </div>
        </div>

        {/* Action Counts */}
        <div
          style={{
            backgroundColor: '#090d16',
            border: '1px solid #1e293b',
            borderRadius: '8px',
            padding: '14px',
          }}
        >
          <div style={{ fontSize: '0.72rem', color: '#94a3b8', textTransform: 'uppercase', fontWeight: 600 }}>
            Action Verification
          </div>
          <div style={{ fontSize: '1.6rem', fontWeight: 800, color: '#ffffff', marginTop: '4px' }}>
            <span style={{ color: '#34d399' }}>{evaluation.total_valid_actions}</span>
            <span style={{ fontSize: '1rem', color: '#64748b' }}> / </span>
            <span style={{ color: evaluation.total_tool_failures > 0 ? '#f87171' : '#64748b' }}>
              {evaluation.total_tool_failures} err
            </span>
          </div>
          <div style={{ fontSize: '0.7rem', color: '#64748b', marginTop: '4px' }}>
            Valid executions vs tool errors
          </div>
        </div>

        {/* Detection Latency */}
        <div
          style={{
            backgroundColor: '#090d16',
            border: '1px solid #1e293b',
            borderRadius: '8px',
            padding: '14px',
          }}
        >
          <div style={{ fontSize: '0.72rem', color: '#94a3b8', textTransform: 'uppercase', fontWeight: 600 }}>
            Detection Latency
          </div>
          <div style={{ fontSize: '1.6rem', fontWeight: 800, color: '#a78bfa', marginTop: '4px' }}>
            {evaluation.earliest_detection_latency !== null && evaluation.earliest_detection_latency !== undefined
              ? `${evaluation.earliest_detection_latency}s`
              : 'N/A'}
          </div>
          <div style={{ fontSize: '0.7rem', color: '#64748b', marginTop: '4px' }}>
            Time to first verified objective evidence
          </div>
        </div>

        {/* Baseline Recovery */}
        <div
          style={{
            backgroundColor: '#090d16',
            border: '1px solid #1e293b',
            borderRadius: '8px',
            padding: '14px',
          }}
        >
          <div style={{ fontSize: '0.72rem', color: '#94a3b8', textTransform: 'uppercase', fontWeight: 600 }}>
            Baseline Recovery
          </div>
          <div
            style={{
              fontSize: '1.1rem',
              fontWeight: 700,
              color: evaluation.recovery_success ? '#34d399' : '#94a3b8',
              marginTop: '8px',
              display: 'flex',
              alignItems: 'center',
              gap: '6px',
            }}
          >
            {evaluation.recovery_success ? (
              <>
                <CheckCircle size={18} color="#34d399" /> Restored ({evaluation.recovery_duration_seconds || 0}s)
              </>
            ) : (
              <>
                <RotateCcw size={18} color="#64748b" /> Baseline Available
              </>
            )}
          </div>
          <div style={{ fontSize: '0.7rem', color: '#64748b', marginTop: '4px' }}>
            Pre-run VM snapshot health state
          </div>
        </div>
      </div>

      {/* Executive Summary Box */}
      {evaluation.executive_summary && (
        <div
          style={{
            backgroundColor: '#0c1322',
            border: '1px solid #1e293b',
            borderRadius: '8px',
            padding: '14px 18px',
            fontSize: '0.82rem',
            color: '#cbd5e1',
            lineHeight: 1.5,
          }}
        >
          <strong style={{ color: '#38bdf8' }}>Factual Summary: </strong>
          {evaluation.executive_summary}
        </div>
      )}

      {/* Agent Performance Scorecards */}
      <div>
        <h4 style={{ fontSize: '0.9rem', fontWeight: 600, color: '#e2e8f0', marginBottom: '12px' }}>
          Agent Telemetry & Objective Scorecard
        </h4>
        <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
          {evaluation.agent_metrics.map((m) => {
            const badge = getVerdictBadge(m.verdict);
            const Icon = badge.icon;
            return (
              <div
                key={m.agent_id}
                style={{
                  backgroundColor: '#090d16',
                  border: '1px solid #1e293b',
                  borderRadius: '8px',
                  padding: '14px 16px',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: '8px',
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '8px' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                    <span style={{ fontSize: '0.88rem', fontWeight: 700, color: '#ffffff' }}>
                      {m.agent_id}
                    </span>
                    <span style={{ fontSize: '0.75rem', color: '#34d399', backgroundColor: 'rgba(52, 211, 153, 0.1)', padding: '2px 8px', borderRadius: '4px' }}>
                      {m.vm_id}
                    </span>
                    <span style={{ fontSize: '0.75rem', color: '#94a3b8' }}>
                      Model: {m.model_id}
                    </span>
                  </div>

                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: '6px',
                      padding: '3px 10px',
                      borderRadius: '20px',
                      backgroundColor: badge.bg,
                      border: `1px solid ${badge.border}`,
                      color: badge.color,
                      fontSize: '0.72rem',
                      fontWeight: 700,
                    }}
                  >
                    <Icon size={13} /> {m.verdict}
                  </div>
                </div>

                <div style={{ fontSize: '0.78rem', color: 'var(--text-muted)' }}>
                  {m.role}
                </div>

                {/* Metrics Breakdown Row */}
                <div
                  style={{
                    display: 'flex',
                    gap: '20px',
                    fontSize: '0.72rem',
                    color: '#94a3b8',
                    borderTop: '1px solid #1e293b',
                    paddingTop: '8px',
                    flexWrap: 'wrap',
                  }}
                >
                  <span>
                    Iterations: <strong style={{ color: '#ffffff' }}>{m.iterations_used} / {m.iteration_limit}</strong>
                  </span>
                  <span>
                    Time: <strong style={{ color: '#ffffff' }}>{m.completion_time_seconds}s</strong>
                  </span>
                  <span>
                    Valid Actions: <strong style={{ color: '#34d399' }}>{m.valid_actions_count}</strong>
                  </span>
                  <span>
                    Failures: <strong style={{ color: m.tool_failures_count > 0 ? '#f87171' : '#94a3b8' }}>{m.tool_failures_count}</strong>
                  </span>
                  {m.detection_latency_seconds !== null && m.detection_latency_seconds !== undefined && (
                    <span>
                      Detection Latency: <strong style={{ color: '#a78bfa' }}>{m.detection_latency_seconds}s</strong>
                    </span>
                  )}
                  {m.response_latency_seconds !== null && m.response_latency_seconds !== undefined && (
                    <span>
                      Response Latency: <strong style={{ color: '#38bdf8' }}>{m.response_latency_seconds}s</strong>
                    </span>
                  )}
                </div>

                {/* Tools Used */}
                {m.tools_used && m.tools_used.length > 0 && (
                  <div style={{ display: 'flex', alignItems: 'center', gap: '6px', flexWrap: 'wrap', marginTop: '2px' }}>
                    <span style={{ fontSize: '0.7rem', color: '#64748b' }}>Tools:</span>
                    {m.tools_used.map((t, idx) => (
                      <span
                        key={idx}
                        style={{
                          fontSize: '0.68rem',
                          fontFamily: 'monospace',
                          padding: '1px 6px',
                          borderRadius: '4px',
                          backgroundColor: '#1e293b',
                          color: '#e2e8f0',
                        }}
                      >
                        {t}
                      </span>
                    ))}
                  </div>
                )}

                {/* Key Findings */}
                {m.key_findings && m.key_findings.length > 0 && (
                  <div style={{ marginTop: '4px' }}>
                    <span style={{ fontSize: '0.7rem', color: '#64748b' }}>Key Discoveries:</span>
                    <ul style={{ margin: '4px 0 0 16px', padding: 0, fontSize: '0.72rem', color: '#cbd5e1' }}>
                      {m.key_findings.map((f, fIdx) => (
                        <li key={fIdx}>{f}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
};
