"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "@/lib/api-client";
import {
  continueSelfReport,
  fetchAstrotypeV2GenerationStatus,
  fetchAstrotypeV2Report,
  generateAstrotypeV2Report,
  pendingSelfJob,
  type AstrotypeV2FullReportResponse,
  type AstrotypeV2GenerationStatusResponse,
  type AstrotypeV2ProgressResponse,
} from "@/lib/api/astrotype-v2";

const POLL_INTERVAL_MS = 5_000;
const MAX_POLL_ATTEMPTS = 120;
const TERMINAL_GENERATION_STATUSES = new Set([
  "complete",
  "partial",
  "narrative_failed",
  "failed",
  "already_exists",
]);
const VISIBLE_REPORT_STATUSES = new Set([
  "deterministic_ready",
  "narrative_generating",
  "partial",
  "complete",
  "ready",
  "narrative_failed",
]);

export type V2ReportGenerationState =
  | "idle"
  | "loading"
  | "queued"
  | "polling"
  | "ready"
  | "failed"
  | "regenerating";

export interface UseV2ReportGenerationResult {
  state: V2ReportGenerationState;
  generationId: string | null;
  reportId: string | null;
  report: AstrotypeV2FullReportResponse | null;
  generationStatus: AstrotypeV2GenerationStatusResponse | null;
  progress: AstrotypeV2ProgressResponse | null;
  message: string;
  error: string | null;
  isRegenerating: boolean;
  canRetry: boolean;
  canRefresh: boolean;
  refreshStatus: () => void;
  start: () => void;
  regenerate: () => void;
  retry: () => void;
}

function getErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    return error.message;
  }
  if (error instanceof Error) {
    return error.message;
  }
  return "Не удалось загрузить отчёт";
}

function isTerminalGenerationStatus(status: string): boolean {
  return TERMINAL_GENERATION_STATUSES.has(status);
}

function isVisibleReportStatus(status: string): boolean {
  return VISIBLE_REPORT_STATUSES.has(status);
}

function getGenerationMessage(status: string): string {
  if (status === "queued") {
    return "Отчёт поставлен в очередь. Проверяем готовность...";
  }
  if (status === "running") {
    return "Собираем основу отчёта...";
  }
  if (status === "narrative_generating") {
    return "Дополняем отчёт текстовыми пояснениями...";
  }
  return "Проверяем готовность отчёта...";
}

export function useV2ReportGeneration(
  profileId: string,
): UseV2ReportGenerationResult {
  const [state, setState] = useState<V2ReportGenerationState>("idle");
  const [generationId, setGenerationId] = useState<string | null>(null);
  const [reportId, setReportId] = useState<string | null>(null);
  const [report, setReport] = useState<AstrotypeV2FullReportResponse | null>(
    null,
  );

  const [generationStatus, setGenerationStatus] =
    useState<AstrotypeV2GenerationStatusResponse | null>(null);
  const [progress, setProgress] = useState<AstrotypeV2ProgressResponse | null>(
    null,
  );
  const [message, setMessage] = useState("Готовим натальный отчёт...");
  const [error, setError] = useState<string | null>(null);
  const [refreshable, setRefreshable] = useState(false);
  const pollTimerRef = useRef<number | null>(null);
  const pollAttemptsRef = useRef(0);
  const inFlightRef = useRef(false);
  const session = useRef<AbortController | null>(null);
  const scheduleGenerationPollRef = useRef<((id: string) => void) | null>(null);

  const clearPollTimer = useCallback(() => {
    if (pollTimerRef.current) {
      window.clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, []);

  const fail = useCallback(
    (err: unknown) => {
      clearPollTimer();
      if (err instanceof DOMException && err.name === "AbortError") return;
      setState("failed");
      setError(getErrorMessage(err));
      setRefreshable(
        !(err instanceof ApiError) ||
          err.status >= 500 ||
          err.status === 408 ||
          err.status === 429,
      );
      inFlightRef.current = false;
    },
    [clearPollTimer],
  );

  const loadReport = useCallback(async (id: string) => {
    const signal = session.current!.signal;
    const data = await fetchAstrotypeV2Report(id, signal);
    signal.throwIfAborted();
    if (data.report.id !== id) throw new Error("Не удалось подтвердить отчёт");
    const reportStatus = data.report.status;
    setReport(data);
    setProgress(data.progress);
    setReportId(data.report.id);

    if (
      reportStatus === "complete" ||
      reportStatus === "ready" ||
      reportStatus === "partial" ||
      reportStatus === "narrative_failed"
    ) {
      setState("ready");
      setMessage("Отчёт готов.");
      inFlightRef.current = false;
      return true;
    }

    if (isVisibleReportStatus(reportStatus)) {
      setState("polling");
      setMessage("Отчёт уже доступен, текстовые пояснения ещё дополняются.");
      return false;
    }

    setState("queued");
    setMessage("Отчёт в работе. Проверяем готовность...");
    return false;
  }, []);

  const pollGenerationStatus = useCallback(
    async (id: string) => {
      const pending = pendingSelfJob(profileId);
      let status: AstrotypeV2GenerationStatusResponse;
      try {
        const signal = session.current!.signal;
        status = await fetchAstrotypeV2GenerationStatus(id, signal);
        signal.throwIfAborted();
      } catch (error) {
        if (error instanceof ApiError && error.status === 404)
          pending?.clear(id);
        throw error;
      }
      if (
        status.generation_id !== id ||
        (status.profile_id && status.profile_id !== profileId)
      ) {
        throw new Error("Не удалось подтвердить задание для этого профиля");
      }
      setGenerationStatus(status);
      setGenerationId(status.generation_id);
      setMessage(getGenerationMessage(status.status));

      let reportIsTerminal = false;
      if (status.report_id) {
        reportIsTerminal = await loadReport(status.report_id);
      }

      if (reportIsTerminal || isTerminalGenerationStatus(status.status)) {
        pending?.clear(id);
        if (!status.report_id && status.status !== "already_exists") {
          throw new Error("Генерация завершилась без готового отчёта");
        }
        inFlightRef.current = false;
        return;
      }
    },
    [loadReport, profileId],
  );

  const scheduleGenerationPoll = useCallback(
    (id: string) => {
      clearPollTimer();
      if (session.current?.signal.aborted) return;
      if (pollAttemptsRef.current >= MAX_POLL_ATTEMPTS) {
        fail(new Error("Отчёт слишком долго остаётся в очереди"));
        return;
      }
      pollAttemptsRef.current += 1;
      setState("polling");
      pollTimerRef.current = window.setTimeout(async () => {
        pollTimerRef.current = null;
        try {
          await pollGenerationStatus(id);
          if (inFlightRef.current) {
            scheduleGenerationPollRef.current?.(id);
          }
        } catch (err) {
          fail(err);
        }
      }, POLL_INTERVAL_MS);
    },
    [clearPollTimer, fail, pollGenerationStatus],
  );

  useEffect(() => {
    scheduleGenerationPollRef.current = scheduleGenerationPoll;
  }, [scheduleGenerationPoll]);

  const requestGeneration = useCallback(
    async (force: boolean) => {
      if (inFlightRef.current) {
        return;
      }
      inFlightRef.current = true;
      pollAttemptsRef.current = 0;
      clearPollTimer();
      setState(force ? "regenerating" : "loading");
      setError(null);
      setMessage(force ? "Перегенерируем отчёт..." : "Запрашиваем отчёт...");
      try {
        const pending = pendingSelfJob(profileId);
        const signal = session.current!.signal;
        const saved = force ? null : pending?.read();
        const generation = saved
          ? null
          : await generateAstrotypeV2Report(profileId, force, signal);
        signal.throwIfAborted();
        const id = saved ?? generation?.generation_id;
        if (id) {
          if (!saved) pending?.save(id);
          setGenerationId(id);
        }
        if (generation?.report_id) {
          setReportId(generation.report_id);
          const ready = await loadReport(generation.report_id);
          if (id && ready) pending?.clear(id);
          if (id && !ready) scheduleGenerationPoll(id);
          return;
        }
        if (id) {
          setState("queued");
          setMessage(
            saved
              ? "Проверяем готовность отчёта..."
              : "Отчёт поставлен в очередь. Проверяем готовность...",
          );
          await pollGenerationStatus(id);
          if (inFlightRef.current) scheduleGenerationPoll(id);
          return;
        }
        if (generation?.links?.report) {
          const id = generation.links.report.split("/").filter(Boolean).at(-1);
          if (id) {
            const ready = await loadReport(id);
            if (!ready) {
              setState("polling");
            }
          }
          inFlightRef.current = false;
          return;
        }
        throw new Error("Сервер не вернул generation_id или report_id");
      } catch (err) {
        fail(err);
      }
    },
    [
      clearPollTimer,
      fail,
      loadReport,
      pollGenerationStatus,
      profileId,
      scheduleGenerationPoll,
    ],
  );

  const start = useCallback(() => {
    void requestGeneration(false);
  }, [requestGeneration]);

  const regenerate = useCallback(() => {
    void requestGeneration(true);
  }, [requestGeneration]);

  const jobId = generationId ?? progress?.generation_id;
  const canRetry =
    state === "ready" &&
    report?.report.narrative_version === "self_v3" &&
    progress?.narrative_version === "self_v3" &&
    progress.can_retry === true &&
    !!jobId &&
    jobId === progress.generation_id &&
    reportId === progress.report_id &&
    report.report.status === progress.status &&
    ["partial", "narrative_failed"].includes(progress.status);
  const canRefresh =
    state === "failed" && refreshable && Boolean(jobId || reportId);

  async function resume(command: boolean) {
    if (inFlightRef.current || !(command ? canRetry : canRefresh)) return;
    inFlightRef.current = true;
    pollAttemptsRef.current = 0;
    setError(null);
    setState(command ? "regenerating" : "loading");
    try {
      if (jobId) {
        pendingSelfJob(profileId)?.save(jobId);
        if (command && reportId)
          await continueSelfReport(reportId, jobId, session.current!.signal);
        await pollGenerationStatus(jobId);
        if (inFlightRef.current) scheduleGenerationPoll(jobId);
      } else if (reportId) {
        await loadReport(reportId);
        inFlightRef.current = false;
      }
    } catch (err) {
      fail(err);
    }
  }

  useEffect(() => {
    const controller = new AbortController();
    session.current = controller;
    void Promise.resolve().then(() => {
      if (!controller.signal.aborted) start();
    });
    return () => {
      controller.abort();
      inFlightRef.current = false;
      clearPollTimer();
    };
  }, [clearPollTimer, start]);

  return {
    state,
    generationId,
    reportId,
    report,
    generationStatus,
    progress,
    message,
    error,
    isRegenerating: state === "regenerating",
    canRetry,
    canRefresh,
    refreshStatus: () => void resume(false),
    start,
    regenerate,
    retry: () => void resume(true),
  };
}
