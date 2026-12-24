import type { components } from "@/types/api";

export const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

type S = components["schemas"];
export type Dataset = S["DatasetOut"];
export type Analysis = S["AnalysisOut"];
export type AnalysisCreate = S["AnalysisCreate"];
export type Report = S["ReportOut"];
export type Health = S["HealthOut"];
export type Preview = S["PreviewOut"];
export type Operation = S["OperationAvailability"];
export type DspResult = S["DspResult"];
export type FeedbackItem = S["FeedbackOut"];
export type Answer = S["AskOut"];
export type Demo = S["DemoOut"];
export type DemoInfo = S["DemoInfo"];
export type Insights = S["SignalInsights"];
export type LlmUsage = S["LlmUsageOut"];
export type WorkflowEvent = S["WorkflowEventOut"];

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API_BASE}/api${path}`, init);
  } catch {
    throw new ApiError(0, "Spectrion cannot reach its server right now. Try again in a moment.");
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {}
    throw new ApiError(res.status, detail);
  }
  return res.status === 204 ? (undefined as T) : res.json();
}

const json = (body: unknown): RequestInit => ({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export const api = {
  health: () => request<Health>("/health"),
  datasets: () => request<Dataset[]>("/datasets"),
  uploadDataset: ({ file, sampleRate }: { file: File; sampleRate?: number }) => {
    const fd = new FormData();
    fd.append("file", file);
    if (sampleRate) fd.append("sample_rate_hz", String(sampleRate));
    return request<Dataset>("/datasets", { method: "POST", body: fd });
  },
  preview: (id: string) => request<Preview>(`/datasets/${id}/preview?max_points=2000`),
  setSampleRate: (id: string, sample_rate_hz: number) => request<Dataset>(`/datasets/${id}`, {
    method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ sample_rate_hz }),
  }),
  deleteDataset: (id: string) => request<void>(`/datasets/${id}`, { method: "DELETE" }),
  analyses: () => request<Analysis[]>("/analyses"),
  createAnalysis: (body: AnalysisCreate) => request<Analysis>("/analyses", json(body)),
  events: (id: string, afterId = 0) => request<WorkflowEvent[]>(`/analyses/${id}/events?after_id=${afterId}`),
  reports: () => request<Report[]>("/reports"),
  results: (id: string) => request<Record<string, DspResult>>(`/analyses/${id}/results`),
  feedback: (id: string) => request<FeedbackItem[]>(`/analyses/${id}/feedback`),
  sendFeedback: (id: string, rating: number, comment?: string) => request<{ ok: boolean }>(`/analyses/${id}/feedback`, json({ rating, comment: comment || null })),
  exportUrl: (reportId: string) => `${API_BASE}/api/reports/${reportId}/export`,
  ask: (id: string, question: string) => request<Answer>(`/analyses/${id}/ask`, json({ question })),
  demos: () => request<DemoInfo[]>("/demos"),
  demo: (id: string) => request<Demo>(`/demos/${id}`),
  insights: (id: string) => request<Insights>(`/analyses/${id}/insights`),
  llmUsage: () => request<LlmUsage>("/llm/usage"),
  review: (id: string, decision: "accept" | "reject", note?: string) => request<Analysis>(`/analyses/${id}/review`, json({ decision, note })),
};

/** Formats the backend accepts; mirrors SUPPORTED_FORMATS in apps/api/app/api/routes.py. */
export const SUPPORTED_FORMATS = ["csv", "txt", "wav", "npy"] as const;
export const MAX_UPLOAD_MB = 200;

/** The API needs an objective for every run; the app always asks for a full look. */
export const DEFAULT_OBJECTIVE = "Find what is notable in this signal: main frequencies, noise, level changes and sudden events.";
