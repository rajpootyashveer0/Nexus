"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, AlertTriangle, CheckCircle2, Flame, ShieldAlert, Wrench, X } from "lucide-react";
import { useState } from "react";
import { api } from "@/lib/api";

interface OpsIncidentsPanelProps {
  onClose?: () => void;
}

export function OpsIncidentsPanel({ onClose }: OpsIncidentsPanelProps) {
  const queryClient = useQueryClient();
  const [faultService, setFaultService] = useState("core-api");
  const [faultType, setFaultType] = useState<"error_burst" | "latency_spike" | "ai_spend_spike">(
    "error_burst",
  );

  const slisQuery = useQuery({
    queryKey: ["ops-slis"],
    queryFn: api.listSlis,
    refetchInterval: 10000,
  });

  const incidentsQuery = useQuery({
    queryKey: ["ops-incidents"],
    queryFn: api.listIncidents,
    refetchInterval: 10000,
  });

  const remediationsQuery = useQuery({
    queryKey: ["ops-remediations"],
    queryFn: api.listRemediations,
    refetchInterval: 10000,
  });

  const auditsQuery = useQuery({
    queryKey: ["ops-audits"],
    queryFn: api.listRemediationAudits,
  });

  const refreshAll = () => {
    queryClient.invalidateQueries({ queryKey: ["ops-slis"] });
    queryClient.invalidateQueries({ queryKey: ["ops-incidents"] });
    queryClient.invalidateQueries({ queryKey: ["ops-remediations"] });
    queryClient.invalidateQueries({ queryKey: ["ops-audits"] });
  };

  const injectFaultMutation = useMutation({
    mutationFn: () =>
      api.injectFault({ service: faultService, fault_type: faultType, count: 12 }),
    onSuccess: refreshAll,
  });

  const approveMutation = useMutation({
    mutationFn: (proposalId: string) => api.approveRemediation(proposalId),
    onSuccess: refreshAll,
  });

  const rejectMutation = useMutation({
    mutationFn: (proposalId: string) => api.rejectRemediation(proposalId),
    onSuccess: refreshAll,
  });

  const resolveMutation = useMutation({
    mutationFn: (incidentId: string) => api.resolveIncident(incidentId),
    onSuccess: refreshAll,
  });

  const proposalsByIncident = new Map(
    (remediationsQuery.data ?? []).map((p) => [p.incident_id, p]),
  );

  return (
    <section className="space-y-5 border-b border-slate-800 bg-slate-900/70 px-6 py-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="flex items-center gap-2 text-base font-semibold text-slate-100">
            <Activity className="h-4 w-4 text-rose-400" />
            Platform Reliability & Self-Healing Ops
          </h2>
          <p className="text-xs text-slate-400">
            OpenTelemetry SLIs, grouped anomalies with Runbook RAG causes, and allowlisted human
            remediation approvals.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <select
            value={faultService}
            onChange={(e) => setFaultService(e.target.value)}
            className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200"
          >
            <option value="core-api">core-api</option>
            <option value="ai">ai</option>
            <option value="gateway">gateway</option>
            <option value="collab">collab</option>
          </select>
          <select
            value={faultType}
            onChange={(e) =>
              setFaultType(
                e.target.value as "error_burst" | "latency_spike" | "ai_spend_spike",
              )
            }
            className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200"
          >
            <option value="error_burst">Inject 5xx Error Burst</option>
            <option value="latency_spike">Inject p95 Latency Spike</option>
            <option value="ai_spend_spike">Inject LLM Spend Spike</option>
          </select>
          <button
            type="button"
            onClick={() => injectFaultMutation.mutate()}
            disabled={injectFaultMutation.isPending}
            className="inline-flex items-center gap-1.5 rounded-lg bg-rose-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-rose-500 disabled:opacity-50"
          >
            <Flame className="h-3.5 w-3.5" />
            {injectFaultMutation.isPending ? "Injecting..." : "Inject Fault"}
          </button>
          {onClose && (
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
            >
              <X className="h-4 w-4" />
            </button>
          )}
        </div>
      </div>

      {/* Live SLIs */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {slisQuery.data && slisQuery.data.length > 0 ? (
          slisQuery.data.map((sli) => (
            <div
              key={sli.service}
              className="rounded-xl border border-slate-800 bg-slate-950/80 p-3 text-xs"
            >
              <div className="flex items-center justify-between">
                <span className="font-semibold text-slate-100">{sli.service}</span>
                <span
                  className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${
                    sli.error_rate > 0.05 || sli.p95_latency_ms > 800
                      ? "bg-rose-500/20 text-rose-300"
                      : "bg-emerald-500/20 text-emerald-300"
                  }`}
                >
                  burn {sli.burn_rate.toFixed(1)}x
                </span>
              </div>
              <div className="mt-2 grid grid-cols-3 gap-2 text-[11px] text-slate-400">
                <div>
                  <p>Err Rate</p>
                  <p className="font-semibold text-slate-200">
                    {(sli.error_rate * 100).toFixed(1)}%
                  </p>
                </div>
                <div>
                  <p>p95 Lat</p>
                  <p className="font-semibold text-slate-200">
                    {sli.p95_latency_ms.toFixed(0)} ms
                  </p>
                </div>
                <div>
                  <p>AI Spend</p>
                  <p className="font-semibold text-slate-200">${sli.ai_spend_usd.toFixed(2)}</p>
                </div>
              </div>
            </div>
          ))
        ) : (
          <p className="col-span-full text-xs text-slate-500">
            No telemetry windows recorded yet. Trigger traffic or click Inject Fault to test SLOs.
          </p>
        )}
      </div>

      {/* Grouped Incidents & Pending Fixes */}
      <div className="space-y-2">
        <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-400">
          <AlertTriangle className="h-3.5 w-3.5 text-amber-400" />
          Grouped Incidents ({incidentsQuery.data?.length ?? 0})
        </h3>

        {incidentsQuery.data?.length === 0 && (
          <p className="text-xs text-slate-500">All services healthy. No active incidents.</p>
        )}

        <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
          {incidentsQuery.data?.map((inc) => {
            const prop =
              proposalsByIncident.get(inc.id) ??
              (remediationsQuery.data ?? []).find((r) => r.id === inc.proposal_id);
            return (
              <div
                key={inc.id}
                className="space-y-2 rounded-xl border border-slate-800 bg-slate-950/80 p-3.5 text-xs"
              >
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <p className="font-semibold text-slate-100">{inc.title}</p>
                    <p className="text-[11px] text-slate-400">{inc.summary}</p>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                      grouped x{inc.anomaly_count}
                    </span>
                    <span
                      className={`rounded px-1.5 py-0.5 text-[10px] font-medium uppercase ${
                        inc.status === "open"
                          ? "bg-rose-500/20 text-rose-300"
                          : inc.status === "mitigated"
                            ? "bg-amber-500/20 text-amber-300"
                            : "bg-emerald-500/20 text-emerald-300"
                      }`}
                    >
                      {inc.status}
                    </span>
                  </div>
                </div>

                <div className="rounded-lg border border-slate-800 bg-slate-900/80 p-2.5">
                  <p className="text-[10px] font-semibold uppercase text-indigo-300">
                    Suggested Root Cause (Runbook RAG)
                  </p>
                  <p className="mt-0.5 text-[11px] text-slate-300">{inc.probable_cause}</p>
                  {inc.runbook_citations.length > 0 && (
                    <p className="mt-1 text-[10px] text-slate-500">
                      Citations: {inc.runbook_citations.map((c) => c.source).join(", ")}
                    </p>
                  )}
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                  <span className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-[11px] text-slate-300">
                    <Wrench className="h-3 w-3 text-amber-400" />
                    Allowlisted Action: <strong>{prop?.action ?? inc.suggested_action}</strong>
                  </span>

                  <div className="flex gap-2">
                    {prop && prop.status === "pending" && (
                      <>
                        <button
                          type="button"
                          onClick={() => approveMutation.mutate(prop.id)}
                          disabled={approveMutation.isPending || rejectMutation.isPending}
                          className="rounded-lg bg-emerald-600 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
                        >
                          Approve & Apply Fix
                        </button>
                        <button
                          type="button"
                          onClick={() => rejectMutation.mutate(prop.id)}
                          disabled={approveMutation.isPending || rejectMutation.isPending}
                          className="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1 text-[11px] text-slate-300 hover:bg-slate-800 disabled:opacity-50"
                        >
                          Reject
                        </button>
                      </>
                    )}
                    {inc.status !== "resolved" && (
                      <button
                        type="button"
                        onClick={() => resolveMutation.mutate(inc.id)}
                        disabled={resolveMutation.isPending}
                        className="inline-flex items-center gap-1 rounded-lg border border-emerald-700/60 bg-emerald-950/40 px-2.5 py-1 text-[11px] text-emerald-300 hover:bg-emerald-900/50"
                      >
                        <CheckCircle2 className="h-3 w-3" /> Mark Resolved
                      </button>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Immutable Audit Log */}
      <div className="space-y-2">
        <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-400">
          <ShieldAlert className="h-3.5 w-3.5 text-emerald-400" />
          Immutable Remediation Audit Log ({auditsQuery.data?.length ?? 0})
        </h3>
        {auditsQuery.data && auditsQuery.data.length > 0 ? (
          <div className="max-h-36 space-y-1 overflow-y-auto rounded-lg border border-slate-800 bg-slate-950 p-2 text-[11px]">
            {auditsQuery.data.map((entry) => (
              <div
                key={entry.id}
                className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-900 pb-1 last:border-b-0"
              >
                <span className="text-slate-200">
                  <strong>{entry.action}</strong> on {entry.target_service} ({entry.outcome})
                </span>
                <span className="text-slate-400">by {entry.actor_email}</span>
              </div>
            ))}
          </div>
        ) : (
          <p className="text-xs text-slate-500">No remediation actions audited yet.</p>
        )}
      </div>
    </section>
  );
}
