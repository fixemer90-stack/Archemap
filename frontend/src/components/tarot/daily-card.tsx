"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { ApiError } from "@/lib/api-client";
import {
  getTarotOverview,
  getTarotReading,
  openTarotDaily,
  tarotJournalHref,
  tarotReadingHref,
  type TarotOverview,
  type TarotReading,
} from "@/lib/tarot";
import { useAuthStore } from "@/stores/auth-store";
import { CardArtwork } from "./card-artwork";
import { control, heading, label, panel, surface } from "./journal-ui";

type Intent = { key: string; profileId?: string };

export function DailyCard({ standalone = false }: { standalone?: boolean }) {
  const accountId = useAuthStore((state) => state.user?.id);
  return accountId ? (
    <DailySurface key={accountId} standalone={standalone} />
  ) : null;
}

function DailySurface({ standalone }: { standalone: boolean }) {
  const router = useRouter();
  const [overview, setOverview] = useState<TarotOverview | null>(null);
  const [readError, setReadError] = useState(false);
  const [load, setLoad] = useState(0);
  const [busy, setBusy] = useState(false);
  const [retry, setRetry] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [completeProfile, setCompleteProfile] = useState(false);
  const [profileId, setProfileId] = useState("");
  const active = useRef(false);
  const writing = useRef(false);
  const intent = useRef<Intent | null>(null);
  const resetDeadline = useRef(0);

  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
    };
  }, []);

  useEffect(() => {
    let mounted = true;
    let running = false;
    let expiry: ReturnType<typeof setTimeout> | undefined;
    async function refresh() {
      if (running) return;
      running = true;
      clearTimeout(expiry);
      try {
        const next = await getTarotOverview();
        if (!mounted) return;
        if (
          typeof next?.generation_enabled !== "boolean" ||
          !Number.isFinite(Date.parse(next.resets_at))
        ) {
          setOverview(null);
          setReadError(true);
          return;
        }
        setOverview(next);
        setReadError(false);
        const serverNow = Date.parse(next.server_now ?? "");
        const remaining =
          Date.parse(next.resets_at) -
          (Number.isFinite(serverNow) ? serverNow : Date.now());
        resetDeadline.current = performance.now() + remaining;
        expiry = setTimeout(() => void refresh(), Math.max(1000, remaining));
      } catch {
        if (mounted) {
          setOverview(null);
          setReadError(true);
        }
      } finally {
        running = false;
      }
    }
    function onReturn() {
      if (document.visibilityState === "visible") void refresh();
    }
    void refresh();
    document.addEventListener("visibilitychange", onReturn);
    window.addEventListener("pageshow", onReturn);
    return () => {
      mounted = false;
      clearTimeout(expiry);
      document.removeEventListener("visibilitychange", onReturn);
      window.removeEventListener("pageshow", onReturn);
    };
  }, [load]);

  const availableProfile = overview?.profiles.find(
    (item) => item.id === profileId,
  )?.id;
  const needsSelection = overview?.profile_status === "select";
  const dailyId = overview?.daily_id;
  const generation = overview?.generation_enabled;
  const readyToOpen =
    overview?.profile_status === "ready" ||
    overview?.profile_status === "confirm" ||
    (needsSelection && availableProfile);

  async function open() {
    if (!overview || dailyId || writing.current) return;
    if (
      !intent.current &&
      (!generation ||
        !readyToOpen ||
        resetDeadline.current <= performance.now())
    ) {
      setLoad((value) => value + 1);
      return;
    }
    writing.current = true;
    setBusy(true);
    setProblem(null);
    const request = intent.current ?? {
      key: crypto.randomUUID(),
      profileId: needsSelection ? availableProfile : undefined,
    };
    intent.current = request;
    try {
      const reading = await openTarotDaily(request.key, request.profileId);
      if (active.current) router.push(tarotReadingHref(reading.id));
      return;
    } catch (error) {
      if (!active.current) return;
      const detail =
        error instanceof ApiError
          ? (
              error.data as
                { detail?: { code?: string; action?: string } } | undefined
            )?.detail
          : undefined;
      if (
        error instanceof ApiError &&
        (error.status < 500 || detail?.code === "generation_unavailable")
      ) {
        intent.current = null;
        setRetry(false);
        setCompleteProfile(
          detail?.code === "profile_required" && detail.action === "complete",
        );
        setProblem(
          detail?.code === "profile_required"
            ? "Данные профиля изменились. Проверьте их перед открытием карты."
            : detail?.code === "generation_unavailable"
              ? "Открытие новой карты сейчас недоступно."
              : "Не удалось открыть карту дня.",
        );
        setLoad((value) => value + 1);
      } else {
        setRetry(true);
        setProblem(
          "Связь прервалась. Можно повторить запрос: если карта уже открылась, она не изменится.",
        );
      }
    }
    writing.current = false;
    setBusy(false);
  }

  if (!overview && !standalone) return null;
  const Title = standalone ? "h1" : "h2";
  return (
    <div className={standalone ? surface : undefined}>
      {standalone && (
        <Link
          className={`${control} justify-self-start`}
          href={tarotJournalHref}
        >
          Мой дневник
        </Link>
      )}
      <section className={`${panel} grid gap-3`} aria-label="Таро дня">
        <p className="text-sm font-medium tracking-wide text-accent-gold">
          Нейротаро
        </p>
        <Title
          className={
            standalone
              ? heading
              : "font-[family-name:var(--font-cormorant)] text-3xl font-semibold"
          }
        >
          Таро дня
        </Title>
        {!overview ? (
          <>
            <p role={readError ? "alert" : "status"} className={label}>
              {readError ? "Таро дня недоступно." : "Проверяем карту дня…"}
            </p>
            {readError && (
              <button
                className={`${control} justify-self-start`}
                type="button"
                onClick={() => setLoad((n) => n + 1)}
              >
                Обновить
              </button>
            )}
          </>
        ) : (
          <>
            <p className={label}>
              Одна карта на московские сутки — повод посмотреть на день под
              другим углом.
            </p>
            {dailyId ? (
              <>
                {standalone && (
                  <SavedDailyArtwork
                    key={dailyId}
                    id={dailyId}
                    day={overview.day_msk}
                  />
                )}
                <Link
                  className={`${control} justify-self-start`}
                  href={tarotReadingHref(dailyId)}
                >
                  Посмотреть карту дня
                </Link>
              </>
            ) : (
              <>
                {!generation && !retry && (
                  <p className={label}>
                    Открытие новой карты сейчас недоступно.
                  </p>
                )}
                {generation &&
                  (overview.profile_status === "complete" || completeProfile) &&
                  !retry && (
                    <Link
                      className={`${control} justify-self-start`}
                      href={
                        overview.profile_status === "complete"
                          ? "/products/tarot/profile?from=daily"
                          : "/settings"
                      }
                    >
                      Завершить профиль
                    </Link>
                  )}

                {generation && needsSelection && (
                  <label className="grid max-w-sm gap-2">
                    <span className={label}>Натальный профиль</span>
                    <select
                      value={availableProfile ?? ""}
                      disabled={busy || retry}
                      onChange={(event) => setProfileId(event.target.value)}
                      className="min-h-11 rounded-xl border border-border-default bg-surface px-3 text-text-primary"
                    >
                      <option value="">Выберите профиль</option>
                      {overview.profiles.map((profile) => (
                        <option key={profile.id} value={profile.id}>
                          {profile.label}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                {(retry || (generation && (readyToOpen || needsSelection))) && (
                  <button
                    type="button"
                    className={`${control} justify-self-start`}
                    disabled={busy || (!retry && !readyToOpen)}
                    onClick={open}
                  >
                    {busy
                      ? "Открываем карту…"
                      : retry
                        ? "Повторить запрос"
                        : "Открыть карту дня"}
                  </button>
                )}
              </>
            )}
            {problem && (
              <p role="alert" className={label}>
                {problem}
              </p>
            )}
          </>
        )}
      </section>
    </div>
  );
}

function SavedDailyArtwork({ id, day }: { id: string; day: string }) {
  const [reading, setReading] = useState<TarotReading | null>(null);
  useEffect(() => {
    const request = new AbortController();
    void getTarotReading(id, request.signal)
      .then((result) => {
        if (
          !request.signal.aborted &&
          result?.id === id &&
          result.kind === "daily"
        ) {
          setReading(result);
        }
      })
      .catch(() => {
        // The detail link remains available when the optional preview cannot load.
      });
    return () => request.abort();
  }, [id]);

  const card = reading?.day_msk === day ? reading?.cards?.[0] : undefined;
  if (!card) return null;
  return (
    <figure className="flex min-w-0 flex-wrap items-center gap-4 py-2">
      <CardArtwork
        key={card.id}
        id={card.id}
        name={card.name}
        reversed={card.reversed}
        size="daily"
      />
      <figcaption className="min-w-0 [overflow-wrap:anywhere]">
        <strong className="block font-[family-name:var(--font-cormorant)] text-2xl">
          {card.name}
        </strong>
        <span className={label}>
          {card.reversed ? "Перевёрнутая" : "Прямая"}
        </span>
      </figcaption>
    </figure>
  );
}
