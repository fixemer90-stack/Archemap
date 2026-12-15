"use client";

import Image from "next/image";
import Link from "next/link";
import { useState } from "react";
import { tarotJournalHref } from "@/lib/tarot";
import { useAuthStore } from "@/stores/auth-store";
import { useReadingStatus } from "./use-reading-status";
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

function CardArtwork({ id, reversed }: { id: string; reversed: boolean }) {
  const [unavailable, setUnavailable] = useState(false);
  if (
    unavailable ||
    !/^(?:M(?:0\d|1\d|2[01])|[CKSW](?:0[1-9]|1[0-4]))$/.test(id)
  )
    return null;

  return (
    <Image
      src={`/tarot/deck-v1/${id}.webp`}
      alt=""
      width={640}
      height={1024}
      unoptimized
      loading="eager"
      className={`mx-auto mb-2 h-auto w-full max-w-[13rem] rounded-lg border border-current/10 object-contain shadow-md ${reversed ? "rotate-180" : ""}`}
      onError={() => setUnavailable(true)}
    />
  );
}

function Reading({ id, accountId }: { id: string; accountId: string }) {
  const { reading, error, loading, refresh, accept } = useReadingStatus(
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
          Повторить загрузку
        </button>
      )}
      <p className="sr-only" role="status">
        {reading?.state === "ready" ? "Трактовка готова." : ""}
      </p>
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
              {reading.state === "failed" ? (
                <InterpretationRetry
                  key={reading.attempt}
                  reading={reading}
                  loading={loading}
                  accept={accept}
                  refresh={refresh}
                />
              ) : (
                <button
                  type="button"
                  className={`${control} justify-self-start`}
                  disabled={loading}
                  onClick={refresh}
                >
                  Обновить статус
                </button>
              )}
            </section>
          )}
        </>
      )}
    </div>
  );
}
