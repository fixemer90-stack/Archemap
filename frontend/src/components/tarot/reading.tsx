"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { tarotJournalHref } from "@/lib/tarot";
import { useAuthStore } from "@/stores/auth-store";
import { useReadingStatus } from "./use-reading-status";
import { loadingQuips } from "./loading-quips";
import { CardArtwork } from "./card-artwork";
import { JournalEditor } from "./journal-editor";
import { InterpretationRetry } from "./interpretation-retry";
import {
  control,
  formatTarotDate,
  formatTarotTime,
  heading,
  label,
  panel,
  spreadName,
  surface,
} from "./journal-ui";

export function TarotReadingView({ id }: { id: string }) {
  const accountId = useAuthStore((state) => state.user?.id);
  return accountId ? (
    <Reading key={`${accountId}:${id}`} id={id} accountId={accountId} />
  ) : null;
}

function Reading({ id, accountId }: { id: string; accountId: string }) {
  // A cached POST can supply the cards on first paint. Mount the live region
  // empty so assistive technology sees a change even without a status GET.
  const [announce, setAnnounce] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setAnnounce(true), 150);
    return () => window.clearTimeout(timer);
  }, []);
  const { reading, quip, error, loading, refresh, accept } = useReadingStatus(
    accountId,
    id,
  );
  return (
    <div className={surface}>
      <Link href={tarotJournalHref} className={`${control} justify-self-start`}>
        В дневник
      </Link>
      {error && <p role="alert">{error}</p>}
      {!reading && loading && <p role="status">Загружаем запись…</p>}
      {!reading && error && error !== "Запись недоступна." && (
        <button
          type="button"
          className={`${control} justify-self-start`}
          onClick={refresh}
        >
          Проверить ещё раз
        </button>
      )}

      {reading && (
        <>
          <header className="min-w-0 space-y-2">
            <p className={label}>
              <time dateTime={reading.created_at}>
                {formatTarotDate(reading.created_at)} ·{" "}
                {formatTarotTime(reading.created_at)} МСК
              </time>
              {reading.kind === "question" && (
                <> · {spreadName[reading.spread]}</>
              )}
            </p>
            <h1
              className={`${heading} whitespace-pre-wrap [overflow-wrap:anywhere]`}
            >
              {reading.kind === "daily" ? "Карта дня" : reading.question}
            </h1>
          </header>
          <ol
            aria-label="Карты расклада"
            className={`grid min-w-0 gap-3 ${reading.cards.length > 1 ? "lg:grid-cols-3" : ""}`}
          >
            {reading.cards.map((card) => (
              <li
                key={card.position}
                className={`${panel} grid gap-1 [overflow-wrap:anywhere]`}
              >
                <span className={label}>
                  {card.position}. {card.label}
                </span>
                <CardArtwork
                  key={card.id}
                  id={card.id}
                  name={card.name}
                  reversed={card.reversed}
                />
                <strong className="font-[family-name:var(--font-cormorant)] text-3xl font-semibold">
                  {card.name}
                </strong>
                <span className={label}>
                  {card.reversed ? "Перевёрнутая" : "Прямая"}
                </span>
              </li>
            ))}
          </ol>
        </>
      )}
      <p
        role="status"
        aria-live="polite"
        aria-atomic="true"
        className={
          !announce || !reading || reading.state === "ready" ? "sr-only" : panel
        }
      >
        {!announce || !reading
          ? ""
          : reading.state === "ready"
            ? "Трактовка готова."
            : reading.state === "failed"
              ? "Не удалось подготовить трактовку. Карты сохранены."
              : "Оцениваем расклад и готовим ответ."}
      </p>
      {reading && (
        <>
          {reading.state === "ready" ? (
            <>
              <section
                className={`${panel} space-y-3`}
                aria-labelledby="tarot-interpretation-title"
              >
                <h2
                  id="tarot-interpretation-title"
                  className="text-xl font-semibold"
                >
                  Трактовка
                </h2>
                <div className="whitespace-pre-wrap leading-relaxed [overflow-wrap:anywhere]">
                  {reading.body}
                </div>
              </section>
              <JournalEditor readingId={id} initial={reading.journal} />
            </>
          ) : (
            <section
              className={`${panel} grid gap-3`}
              aria-label="Состояние трактовки"
            >
              {quip && (
                <p
                  aria-hidden="true"
                  data-testid="tarot-quip"
                  className="grid min-w-0 text-base italic leading-relaxed [overflow-wrap:anywhere]"
                >
                  {/* Shared grid cell reserves the tallest wrapped line at any width. */}
                  {loadingQuips.map((line) => (
                    <span
                      key={line}
                      className={`col-start-1 row-start-1 ${line === quip ? "" : "invisible"}`}
                    >
                      {line}
                    </span>
                  ))}
                </p>
              )}
              {reading.state === "failed" && !error && (
                <InterpretationRetry
                  key={reading.attempt}
                  reading={reading}
                  loading={loading}
                  accept={accept}
                  refresh={refresh}
                />
              )}
              {error && (
                <button
                  type="button"
                  className={`${control} justify-self-start`}
                  disabled={loading}
                  onClick={refresh}
                >
                  Проверить ещё раз
                </button>
              )}
            </section>
          )}
        </>
      )}
    </div>
  );
}
