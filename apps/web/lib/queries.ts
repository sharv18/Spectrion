"use client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, useSyncExternalStore } from "react";
import { API_BASE, api, type AnalysisCreate, type WorkflowEvent } from "@/lib/api";

const noopSubscribe = () => () => {};
/** Live backend state is withheld during server render and hydration, so both produce the same markup. */
export function useHealth() {
  const query = useQuery({ queryKey: ["health"], queryFn: api.health, refetchInterval: 15_000, retry: false });
  const hydrated = useSyncExternalStore(noopSubscribe, () => true, () => false);
  return { data: hydrated ? query.data : undefined, isPending: !hydrated || query.isPending, isError: hydrated && query.isError, error: hydrated ? query.error : null };
}
export const useDatasets = () => useQuery({ queryKey: ["datasets"], queryFn: api.datasets });
/** The UI shows only the newest runs. Older ones are hidden, not deleted. */
const latest = <T,>(rows: T[]) => rows.slice(0, 2);
export const useAnalyses = () =>
  useQuery({
    queryKey: ["analyses"], queryFn: api.analyses, select: latest,
    refetchInterval: (q) => (q.state.data?.some((a) => a.status === "running" || a.status === "queued") ? 2000 : false),
  });
export const useLlmUsage = () => useQuery({ queryKey: ["llm-usage"], queryFn: api.llmUsage, refetchInterval: 10_000, retry: false });
export const useResults = (id: string | undefined, enabled: boolean) =>
  useQuery({ queryKey: ["results", id], queryFn: () => api.results(id!), enabled: !!id && enabled });
export const useReports = () => useQuery({ queryKey: ["reports"], queryFn: api.reports, select: latest });

/**
 * Workflow events. Loads history once, then follows a running analysis over server-sent events.
 * If the stream cannot connect, it falls back to polling so the page still updates.
 */
export function useEvents(analysisId: string | null, running: boolean) {
  const qc = useQueryClient();
  const [streamFailed, setStreamFailed] = useState(false);
  const query = useQuery({
    queryKey: ["events", analysisId],
    queryFn: () => api.events(analysisId!),
    enabled: !!analysisId,
    refetchInterval: running && streamFailed ? 1500 : false,
  });
  const loaded = query.isSuccess;
  useEffect(() => {
    if (!analysisId || !running || !loaded || typeof EventSource === "undefined") return;
    const key = ["events", analysisId];
    const known = qc.getQueryData<WorkflowEvent[]>(key) ?? [];
    const source = new EventSource(`${API_BASE}/api/analyses/${analysisId}/events/stream?after_id=${known.at(-1)?.id ?? 0}`);
    source.addEventListener("workflow", (m) => {
      const ev = JSON.parse((m as MessageEvent).data) as WorkflowEvent;
      qc.setQueryData<WorkflowEvent[]>(key, (old = []) => (old.some((e) => e.id === ev.id) ? old : [...old, ev]));
    });
    source.addEventListener("end", () => {
      source.close();
      qc.invalidateQueries({ queryKey: ["analyses"] });
      qc.invalidateQueries({ queryKey: ["reports"] });
      qc.invalidateQueries({ queryKey: ["llm-usage"] });
    });
    source.onerror = () => { source.close(); setStreamFailed(true); };
    return () => source.close();
  }, [analysisId, running, loaded, qc]);
  return query;
}

export const usePreview = (id: string, enabled: boolean) =>
  useQuery({ queryKey: ["preview", id], queryFn: () => api.preview(id), enabled, staleTime: Infinity });

export function useSetSampleRate() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, rate }: { id: string; rate: number }) => api.setSampleRate(id, rate),
    onSuccess: (_, v) => { qc.invalidateQueries({ queryKey: ["datasets"] }); qc.invalidateQueries({ queryKey: ["preview", v.id] }); },
  });
}

export function useReview() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, decision, note }: { id: string; decision: "accept" | "reject"; note?: string }) => api.review(id, decision, note),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["analyses"] }); },
  });
}

export function useUploadDataset() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: api.uploadDataset, onSuccess: () => qc.invalidateQueries({ queryKey: ["datasets"] }) });
}
export function useDeleteDataset() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: api.deleteDataset, onSuccess: () => qc.invalidateQueries({ queryKey: ["datasets"] }) });
}
export function useCreateAnalysis() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (b: AnalysisCreate) => api.createAnalysis(b), onSuccess: () => qc.invalidateQueries({ queryKey: ["analyses"] }) });
}

export const useFeedback = (analysisId: string) => useQuery({ queryKey: ["feedback", analysisId], queryFn: () => api.feedback(analysisId) });
export function useSendFeedback(analysisId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ rating, comment }: { rating: number; comment?: string }) => api.sendFeedback(analysisId, rating, comment),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["feedback", analysisId] }),
  });
}

export const useDemos = () => useQuery({ queryKey: ["demos"], queryFn: api.demos, staleTime: Infinity });
export const useDemo = (id: string | null) => useQuery({ queryKey: ["demo", id], queryFn: () => api.demo(id!), enabled: !!id, staleTime: Infinity });

export const useInsights = (id: string | undefined) => useQuery({ queryKey: ["insights", id], queryFn: () => api.insights(id!), enabled: !!id, staleTime: Infinity, retry: false });
