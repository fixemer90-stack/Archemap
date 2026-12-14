"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ApiError } from "@/lib/api-client";
import {
  getTarotReading,
  tarotJournalHref,
  type TarotReading,
} from "@/lib/tarot";
import { useAuthStore } from "@/stores/auth-store";
import {
  clearStagedTarotReading,
  peekTarotReading,
} from "@/lib/tarot-transition";
import { JournalEditor } from "./journal-editor";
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
  const [reading, setReading] = useState<TarotReading | null>(() =>
    peekTarotReading(accountId, id),
  );
  const [error, setError] = useState<string | null>(null);
  const [load, setLoad] = useState(0);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    let active = true;
    getTarotReading(id)
      .then(
        (result) => {
          if (active) setReading(result);
        },
        (fault: unknown) => {
          if (!active) return;
          const denied =
            fault instanceof ApiError && [401, 403, 404].includes(fault.status);
          if (denied) setReading(null);
          setError(
            denied ? "Запись недоступна." : "Не удалось загрузить запись.",
          );
        },
      )
      .finally(() => {
        if (active) {
          clearStagedTarotReading(accountId, id);
          setLoading(false);
        }
      });
    return () => {
      active = false;
    };
  }, [accountId, id, load]);
  function refresh() {
    setError(null);
    setLoading(true);
    setLoad((value) => value + 1);
  }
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
          Повторить загрузку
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
                <strong className="font-[family-name:var(--font-cormorant)] text-3xl font-semibold">
                  {card.name}
                </strong>
                <span className={label}>
                  {card.reversed ? "Перевёрнутая" : "Прямая"}
                </span>
              </li>
            ))}
          </ol>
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
              <p role="status">
                {reading.state === "failed"
                  ? "Не удалось подготовить трактовку. Карты сохранены."
                  : "Оцениваем расклад и готовим ответ."}
              </p>
              <button
                type="button"
                className={`${control} justify-self-start`}
                disabled={loading}
                onClick={refresh}
              >
                Обновить статус
              </button>
            </section>
          )}
        </>
      )}
    </div>
  );
}
