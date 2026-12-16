"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { ApiError } from "@/lib/api-client";
import {
  listTarotJournal,
  tarotDailyHref,
  tarotQuestionHref,
  tarotReadingHref,
  type TarotFilter,
  type TarotJournalPage,
} from "@/lib/tarot";
import { useAuthStore } from "@/stores/auth-store";
import { CardArtwork } from "./card-artwork";
import {
  control,
  formatTarotDate,
  heading,
  label,
  panel,
  spreadName,
  stateName,
  surface,
} from "./journal-ui";

const filters = [
  ["all", "Все записи"],
  ["question", "Расклады"],
  ["daily", "Карты дня"],
  ["favorite", "Избранное"],
] as const;
const empty: Record<TarotFilter, string> = {
  all: "В дневнике пока нет записей.",
  question: "В дневнике пока нет раскладов.",
  daily: "В дневнике пока нет карт дня.",
  favorite: "В избранном пока ничего нет.",
};

export function TarotJournalView() {
  const accountId = useAuthStore((state) => state.user?.id);
  return accountId ? <Journal key={accountId} /> : null;
}

function Journal() {
  const [filter, setFilter] = useState<TarotFilter>("all");
  const [loaded, setLoaded] = useState(false);
  const [unavailable, setUnavailable] = useState(false);
  return (
    <div className={surface}>
      {loaded && !unavailable && (
        <>
          <header className="space-y-2">
            <p className="text-sm font-medium tracking-wide text-accent-gold">
              Нейротаро
            </p>
            <h1 className={heading}>Мой дневник</h1>
            <nav
              className="flex flex-wrap gap-2"
              aria-label="Разделы Нейротаро"
            >
              <Link className={control} href={tarotQuestionHref}>
                Сделать расклад
              </Link>
              <Link className={control} href={tarotDailyHref}>
                Таро дня
              </Link>
            </nav>
            <p className="text-text-muted">
              Возвращайтесь к картам, трактовкам и своим наблюдениям.
            </p>
          </header>
          <div
            role="group"
            aria-label="Фильтры дневника"
            className="flex flex-wrap gap-2"
          >
            {filters.map(([id, title]) => (
              <button
                type="button"
                key={id}
                className={control}
                aria-pressed={filter === id}
                onClick={() => setFilter(id)}
              >
                <span
                  className={
                    filter === id ? "font-semibold text-accent-gold" : ""
                  }
                >
                  {title}
                </span>
              </button>
            ))}
          </div>
        </>
      )}
      <JournalResults
        key={filter}
        filter={filter}
        onLoaded={setLoaded}
        onUnavailable={setUnavailable}
      />
    </div>
  );
}

function JournalResults({
  filter,
  onLoaded,
  onUnavailable,
}: {
  filter: TarotFilter;
  onLoaded: (loaded: boolean) => void;
  onUnavailable: (value: boolean) => void;
}) {
  const [page, setPage] = useState<TarotJournalPage | null>(null);
  const [fault, setFault] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [loadingMore, setLoadingMore] = useState(false);
  const pending = useRef(false);
  const mounted = useRef(false);

  function denied(error: unknown) {
    return error instanceof ApiError && [401, 403, 404].includes(error.status);
  }

  useEffect(() => {
    let active = true;
    mounted.current = true;
    listTarotJournal(filter).then(
      (result) => {
        if (!active) return;
        setPage(result);
        onUnavailable(false);
        onLoaded(true);
      },
      (error: unknown) => {
        if (!active) return;
        const hidden = denied(error);
        onUnavailable(hidden);
        setFault(
          hidden ? "Дневник недоступен." : "Не удалось загрузить дневник.",
        );
      },
    );
    return () => {
      active = false;
      mounted.current = false;
    };
  }, [filter, reload, onLoaded, onUnavailable]);

  async function loadMore() {
    if (!page?.next_cursor || pending.current) return;
    pending.current = true;
    setLoadingMore(true);
    setFault(null);
    try {
      const next = await listTarotJournal(filter, page.next_cursor);
      if (!mounted.current) return;
      setPage({
        items: [...page.items, ...next.items],
        next_cursor: next.next_cursor,
      });
    } catch (error) {
      if (!mounted.current) return;
      if (denied(error)) {
        setPage(null);
        onUnavailable(true);
      }
      setFault(
        denied(error)
          ? "Дневник недоступен."
          : "Не удалось загрузить следующую страницу.",
      );
    } finally {
      pending.current = false;
      setLoadingMore(false);
    }
  }

  return (
    <section className="grid min-w-0 gap-4" aria-label="Записи дневника">
      {!page && !fault && (
        <p role="status" className={label}>
          Загружаем дневник…
        </p>
      )}
      {fault && (
        <div className={panel}>
          <p role="alert">{fault}</p>
          {!page && fault !== "Дневник недоступен." && (
            <button
              type="button"
              className={`${control} mt-3`}
              onClick={() => {
                setFault(null);
                setReload((value) => value + 1);
              }}
            >
              Повторить загрузку
            </button>
          )}
        </div>
      )}
      {page?.items.length === 0 && (
        <p className={panel} role="status">
          {empty[filter]}
        </p>
      )}
      {Boolean(page?.items.length) && (
        <ul className="grid gap-3">
          {page?.items.map((item) => (
            <li key={item.id} className={`${panel} grid min-w-0 gap-3`}>
              <Link
                prefetch={false}
                href={tarotReadingHref(item.id)}
                className="grid min-w-0 gap-2 rounded-sm transition-colors hover:text-accent-gold focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-accent-gold"
              >
                <div className={`flex flex-wrap gap-x-3 gap-y-1 ${label}`}>
                  <time dateTime={item.created_at}>
                    {formatTarotDate(item.created_at)}
                  </time>
                  {item.kind === "question" && (
                    <span>{spreadName[item.spread]}</span>
                  )}
                  {item.favorite && (
                    <span className="text-accent-gold">В избранном</span>
                  )}
                </div>
                <span className="whitespace-pre-wrap text-lg font-semibold [overflow-wrap:anywhere]">
                  {item.kind === "daily" ? "Карта дня" : item.question}
                </span>
                <span className={label}>{stateName[item.state]}</span>
              </Link>
              {item.cards?.length > 0 && (
                <ul
                  aria-label="Карты записи"
                  className={`flex min-w-0 flex-wrap gap-3 ${label}`}
                >
                  {item.cards.map((card) => (
                    <li
                      key={card.position}
                      className="flex min-w-0 items-center gap-2"
                    >
                      <CardArtwork
                        key={card.id}
                        id={card.id}
                        name={card.name}
                        reversed={card.reversed}
                        size="thumbnail"
                      />
                      <span className="min-w-0 [overflow-wrap:anywhere]">
                        <span className="sr-only">{card.label}: </span>
                        {card.name}
                        <span className="block">
                          {card.reversed ? "Перевёрнутая" : "Прямая"}
                        </span>
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </li>
          ))}
        </ul>
      )}
      {page?.next_cursor && (
        <button
          type="button"
          className={`${control} justify-self-start`}
          disabled={loadingMore}
          onClick={loadMore}
        >
          {loadingMore ? "Загружаем…" : "Показать ещё"}
        </button>
      )}
    </section>
  );
}
