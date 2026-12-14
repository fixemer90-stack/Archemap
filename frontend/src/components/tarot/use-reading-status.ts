"use client";

import { useEffect, useRef, useState } from "react";
import { ApiError } from "@/lib/api-client";
import { getTarotReading, type TarotReading } from "@/lib/tarot";
import {
  clearStagedTarotReading,
  peekTarotReading,
} from "@/lib/tarot-transition";

function pending(reading: TarotReading | null) {
  return reading?.state === "queued" || reading?.state === "running";
}

export function useReadingStatus(accountId: string, id: string) {
  const [reading, setReading] = useState(() => peekTarotReading(accountId, id));
  const current = useRef(reading);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const controller = useRef<{
    refresh: () => void;
    accept: (result: TarotReading) => void;
  } | null>(null);

  useEffect(() => {
    let mounted = true;
    let busy = false;
    let broken = false;
    let visibleRefresh = false;
    let start = Date.now();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let request: AbortController | undefined;
    const visible = () => document.visibilityState === "visible";
    function apply(result: TarotReading) {
      if (result.id !== id || result.attempt < (current.current?.attempt ?? 0))
        return;
      if (result.attempt !== current.current?.attempt) start = Date.now();
      current.current = result;
      setReading(result);
    }
    function schedule() {
      clearTimeout(timer);
      if (
        mounted &&
        !busy &&
        !broken &&
        visible() &&
        pending(current.current)
      ) {
        const elapsed = Date.now() - start;
        timer = setTimeout(() => void read(), elapsed < 30_000 ? 2000 : 5000);
      }
    }
    async function read() {
      if (busy) return;
      clearTimeout(timer);
      busy = true;
      request = new AbortController();
      setLoading(true);
      setError(null);
      broken = false;
      try {
        const result = await getTarotReading(id, request.signal);
        if (mounted) apply(result);
      } catch (fault) {
        if (!mounted) return;
        broken = true;
        const denied =
          fault instanceof ApiError && [401, 403, 404].includes(fault.status);
        if (denied) {
          current.current = null;
          setReading(null);
        }
        setError(
          denied ? "Запись недоступна." : "Не удалось загрузить запись.",
        );
      } finally {
        busy = false;
        if (mounted) {
          clearStagedTarotReading(accountId, id);
          setLoading(false);
          if (
            visibleRefresh &&
            !broken &&
            visible() &&
            pending(current.current)
          ) {
            visibleRefresh = false;
            void read();
          } else {
            visibleRefresh = false;
            schedule();
          }
        }
      }
    }
    function onVisibility() {
      clearTimeout(timer);
      if (!visible()) {
        visibleRefresh = false;
        return;
      }
      if (!broken && (pending(current.current) || !current.current)) {
        if (busy) visibleRefresh = true;
        else void read();
      }
    }
    controller.current = {
      refresh: () => void read(),
      accept: (result) => {
        apply(result);
        broken = false;
        setError(null);
        schedule();
      },
    };
    if (visible()) void read();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      mounted = false;
      controller.current = null;
      clearTimeout(timer);
      request?.abort();
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [accountId, id]);

  return {
    reading,
    error,
    loading,
    refresh: () => controller.current?.refresh(),
    accept: (result: TarotReading) => controller.current?.accept(result),
  };
}
