"use client";

import { useEffect, useRef, useState } from "react";
import { ApiError } from "@/lib/api-client";
import { retryTarotReading, type TarotReading } from "@/lib/tarot";
import { control, formatTarotDate, formatTarotTime, label } from "./journal-ui";

export function InterpretationRetry({
  reading,
  loading,
  accept,
  refresh,
}: {
  reading: TarotReading;
  loading: boolean;
  accept: (result: TarotReading) => void;
  refresh: () => void;
}) {
  const [waitOverride, setWaitOverride] = useState<string>();
  const retryAt = waitOverride ?? reading.failure?.retry_after;
  const [now, setNow] = useState(Date.now);
  const [busy, setBusy] = useState(false);
  const [replay, setReplay] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const request = useRef<AbortController | null>(null);
  const key = useRef<string | null>(null);
  const deadline = retryAt ? Date.parse(retryAt) : NaN;
  const canRetry = Number.isFinite(deadline) && now >= deadline;

  useEffect(() => {
    if (!Number.isFinite(deadline)) return;
    function updateClock() {
      setNow(Date.now());
    }
    const timer = setTimeout(updateClock, Math.max(0, deadline - Date.now()));
    document.addEventListener("visibilitychange", updateClock);
    return () => {
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", updateClock);
    };
  }, [deadline]);
  useEffect(() => () => request.current?.abort(), []);

  async function submit() {
    if (
      request.current ||
      loading ||
      (!replay && (!canRetry || Date.now() < deadline))
    )
      return;
    const controller = new AbortController();
    const requestKey = key.current ?? crypto.randomUUID();
    key.current = requestKey;
    request.current = controller;
    setBusy(true);
    setMessage(null);
    try {
      const result = await retryTarotReading(
        reading.id,
        reading.attempt,
        requestKey,
        controller.signal,
      );
      if (controller.signal.aborted) return;
      if (result?.id !== reading.id || !(result.attempt > reading.attempt))
        throw new Error("Unconfirmed retry response");
      key.current = null;
      setReplay(false);
      accept(result);
    } catch (error) {
      if (controller.signal.aborted) return;
      const detail =
        error instanceof ApiError
          ? (
              error.data as
                { detail?: { code?: string; retry_after?: string } } | undefined
            )?.detail
          : undefined;
      if (
        error instanceof ApiError &&
        (error.status < 500 || detail?.code === "generation_unavailable")
      ) {
        key.current = null;
        setReplay(false);
        if (
          detail?.code === "retry_conflict" ||
          [401, 403, 404].includes(error.status)
        ) {
          refresh();
        } else if (
          detail?.code === "retry_wait" &&
          detail.retry_after &&
          Number.isFinite(Date.parse(detail.retry_after))
        ) {
          setNow(Date.now());
          setWaitOverride(detail.retry_after);
        } else {
          setMessage("Не удалось повторить трактовку. Карты сохранены.");
        }
      } else {
        setReplay(true);
        setMessage(
          "Связь прервалась. Можно повторить тот же запрос трактовки.",
        );
      }
    } finally {
      if (!controller.signal.aborted) {
        request.current = null;
        setBusy(false);
      }
    }
  }

  return (
    <>
      {!canRetry && !replay && retryAt && Number.isFinite(deadline) && (
        <p className={label}>
          Повтор доступен {formatTarotDate(retryAt)} в{" "}
          {formatTarotTime(retryAt)} МСК.
        </p>
      )}
      {message && <p role="alert">{message}</p>}
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          className={control}
          disabled={loading || busy || (!canRetry && !replay)}
          onClick={submit}
        >
          {busy
            ? "Запрашиваем трактовку…"
            : replay
              ? "Повторить запрос трактовки"
              : "Получить трактовку повторно"}
        </button>
        <button
          type="button"
          className={control}
          disabled={loading || busy}
          onClick={refresh}
        >
          Обновить статус
        </button>
      </div>
    </>
  );
}
