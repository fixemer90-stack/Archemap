import { apiClient, ApiError } from "@/lib/api-client";
import { useAuthStore } from "@/stores/auth-store";

// A tab remembers only the pending job, never the report or its contents.
export function pendingSelfJob(profileId: string) {
  const owner = useAuthStore.getState().user?.id;
  const key = `self:pending:${owner}:${profileId}`;
  try {
    const storage = owner ? window.sessionStorage : null;
    return {
      read: () => storage?.getItem(key),
      save: (id: string) => {
        try {
          storage?.setItem(key, id);
        } catch {
          /* Storage quota must not interrupt polling. */
        }
      },
      clear: (id: string) => {
        if (storage?.getItem(key) === id) storage.removeItem(key);
      },
    };
  } catch {
    return null;
  }
}

export interface AstrotypeV2GenerationResponse {
  previous_report_id?: string;
  narrative_version?: string;
  contract_version: "astrotype_v2_generation_job_v1";
  status: "queued" | "already_exists" | string;
  profile_id: string;
  report_id?: string;
  generation_id?: string;
  links?: {
    report?: string;
    progress?: string;
  };
}

export type AstrotypeV2GenerationStatus =
  | "queued"
  | "running"
  | "narrative_generating"
  | "partial"
  | "complete"
  | "narrative_failed"
  | "failed"
  | "already_exists"
  | string;

export interface AstrotypeV2GenerationStatusResponse {
  narrative_version?: string;
  can_retry?: boolean;
  total_segments?: number | null;
  ready_segments?: number | null;
  contract_version: "astrotype_v2_generation_status_v1";
  generation_id: string;
  status: AstrotypeV2GenerationStatus;
  profile_id: string;
  report_id: string | null;
  celery_task_id?: string | null;
  sections: Array<{
    section_id: string;
    grounding_status: string | null;
    owned_evidence_count: number | null;
    reference_evidence_count: number | null;
    segment_status: string;
    provider: string | null;
    model: string | null;
    error: string | null;
  }>;
  diagnostics: Record<string, unknown>;
  links?: {
    report?: string;
    progress?: string;
  };
}

// Retain the same command across a lost response and a tab reload.
export async function continueSelfReport(
  reportId: string,
  generationId: string,
  signal: AbortSignal,
) {
  const owner = useAuthStore.getState().user?.id;
  if (!owner) throw new Error("Не удалось подтвердить доступ к отчёту");
  const slot = `self:retry:${owner}:${reportId}:${generationId}`;
  const key = sessionStorage.getItem(slot) ?? crypto.randomUUID();
  sessionStorage.setItem(slot, key);
  try {
    const receipt = await apiClient<{
      report_id: string;
      generation_id: string;
      narrative_version: string;
      retry_id: string;
      status: string;
    }>(
      `/api/v1/astrotype-v2/reports/${encodeURIComponent(reportId)}/regenerate`,
      {
        method: "POST",
        body: { scope: "failed_only", generation_id: generationId },
        headers: { "Idempotency-Key": key },
        retryOnAuthFailure: false,
        signal,
      },
    );
    if (
      receipt.generation_id !== generationId ||
      receipt.report_id !== reportId ||
      receipt.narrative_version !== "self_v3" ||
      !receipt.retry_id ||
      receipt.status !== "queued"
    )
      throw new Error("Не удалось подтвердить продолжение");
  } catch (error) {
    if (!(error instanceof ApiError && error.status === 409)) throw error;
    // A conflicting command may already have completed in another tab.
  }
  signal.throwIfAborted();
  sessionStorage.removeItem(slot);
}

export interface AstrotypeV2ProgressResponse {
  narrative_version?: string;
  generation_id?: string;
  can_retry?: boolean;
  contract_version: "astrotype_v2_report_progress_v1";
  report_id: string;
  chart_id: string;
  status: string;
  total_segments: number;
  ready_segments: number;
  failed_segments: number;
  running_segments: number;
  segments: Array<{
    section_key: string;
    status: string;
    provider: string | null;
    model: string | null;
    prompt_version: string | null;
    error: string | null;
  }>;
}

export interface AstrotypeV2FullReportResponse {
  candidate_report_id?: string | null;
  active_report_id?: string | null;
  previous_report_id?: string | null;
  history?: Array<{
    report_id: string;
    narrative_version: string;
    created_at: string;
  }>;
  can_upgrade?: boolean;
  contract_version: "astrotype_v2_report_api_v1";
  profile: {
    id: string;
    name: string;
    birth_date: string;
    birth_time: string | null;
    birth_time_accuracy: string;
    birth_place: string;
    timezone: string;
    latitude: number;
    longitude: number;
  } | null;
  report: {
    narrative_version?: string;
    id: string;
    chart_id: string;
    status: string;
    version: number;
    deterministic_payload: Record<string, unknown> | null;
    narrative_payload: Record<string, unknown> | null;
    assembled_payload: Record<string, unknown> | null;
  };
  progress: AstrotypeV2ProgressResponse;
  outline: Record<string, unknown> | null;
  infographic: {
    id: string;
    status: string;
    source_version: string;
    calculation_layer: Record<string, unknown>;
  } | null;
  facts: Array<Record<string, unknown>>;
  segments: Array<{
    section_key: string;
    status: string;
    payload: Record<string, unknown> | null;
    error: string | null;
  }>;
}

export function generateAstrotypeV2Report(
  profileId: string,
  force = false,
  signal?: AbortSignal,
  upgradeRequestId?: string,
): Promise<AstrotypeV2GenerationResponse> {
  return apiClient<AstrotypeV2GenerationResponse>(
    "/api/v1/astrotype-v2/reports",
    {
      method: "POST",
      signal,
      body: upgradeRequestId
        ? {
            profile_id: profileId,
            force: false,
            upgrade: true,
            request_id: upgradeRequestId,
          }
        : { profile_id: profileId, force },
    },
  );
}

export function fetchAstrotypeV2Report(
  reportId: string,
  signal?: AbortSignal,
): Promise<AstrotypeV2FullReportResponse> {
  return apiClient<AstrotypeV2FullReportResponse>(
    `/api/v1/astrotype-v2/reports/${reportId}`,
    { signal },
  );
}

export function fetchAstrotypeV2GenerationStatus(
  generationId: string,
  signal?: AbortSignal,
): Promise<AstrotypeV2GenerationStatusResponse> {
  if (!/^[a-zA-Z0-9_-]+$/.test(generationId)) {
    throw new Error("Не удалось определить задание отчёта");
  }
  return apiClient<AstrotypeV2GenerationStatusResponse>(
    `/api/v1/astrotype-v2/reports/generations/${generationId}`,
    { signal },
  );
}

export function fetchAstrotypeV2Progress(
  reportId: string,
  signal?: AbortSignal,
): Promise<AstrotypeV2ProgressResponse> {
  return apiClient<AstrotypeV2ProgressResponse>(
    `/api/v1/astrotype-v2/reports/${reportId}/progress`,
    { signal },
  );
}

export async function downloadAstrotypeV2ReportPdf(
  reportId: string,
): Promise<void> {
  const response = await fetch(`/api/v1/astrotype-v2/reports/${reportId}/pdf`, {
    method: "GET",
    credentials: "include",
  });

  if (!response.ok) {
    let message = "Не удалось скачать PDF.";
    try {
      const data = (await response.json()) as { detail?: string };
      message = data.detail || message;
    } catch {
      message = response.statusText || message;
    }
    throw new Error(message);
  }

  const contentType = response.headers.get("content-type") || "";
  const blob = await response.blob();

  if (blob.size === 0) {
    throw new Error("PDF пришёл пустым. Попробуйте ещё раз.");
  }

  if (!contentType.includes("application/pdf")) {
    const text = await blob.text();
    throw new Error(text || "Сервер вернул не PDF-файл.");
  }

  const objectUrl = window.URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = objectUrl;
  link.download = `astrotype-v2-report-${reportId}.pdf`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => window.URL.revokeObjectURL(objectUrl), 30_000);
}
