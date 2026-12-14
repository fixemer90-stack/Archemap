"use client";

import { useRef, useState, type FormEvent } from "react";
import {
  getTarotReading,
  isTarotRevisionConflict,
  updateTarotJournal,
  type TarotJournal,
  type TarotJournalChange,
} from "@/lib/tarot";
import { control, label, panel } from "./journal-ui";

export function JournalEditor({
  readingId,
  initial,
}: {
  readingId: string;
  initial: TarotJournal;
}) {
  const [saved, setSaved] = useState(initial);
  const [draft, setDraft] = useState(initial.note ?? "");
  const [conflict, setConflict] = useState<{
    change: TarotJournalChange;
    current: TarotJournal | null;
  } | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);

  async function readConflict(change: TarotJournalChange) {
    try {
      const current = (await getTarotReading(readingId)).journal;
      setConflict({ change, current });
    } catch {
      setConflict({ change, current: null });
      setError(
        "Не удалось прочитать сохранённую версию. Ваша заметка осталась в поле.",
      );
    }
  }

  async function save(change: TarotJournalChange, revision: number) {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const latest = await updateTarotJournal(readingId, revision, change);
      setSaved(latest);
      if ("note" in change) setDraft(latest.note ?? "");
      setConflict(null);
      setMessage(
        "note" in change
          ? "Заметка сохранена."
          : latest.favorite
            ? "Добавлено в избранное."
            : "Убрано из избранного.",
      );
    } catch (error) {
      if (isTarotRevisionConflict(error)) await readConflict(change);
      else setError("Не удалось сохранить изменение. Попробуйте ещё раз.");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  async function reloadConflict() {
    if (!conflict || pending.current) return;
    pending.current = true;
    setBusy(true);
    setError(null);
    try {
      await readConflict(conflict.change);
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (conflict || draft === (saved.note ?? "")) return;
    void save({ note: draft === "" ? null : draft }, saved.revision);
  }

  return (
    <section
      className={`${panel} space-y-4`}
      aria-labelledby="tarot-journal-editor-title"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="tarot-journal-editor-title" className="text-xl font-semibold">
          В дневнике
        </h2>
        <button
          type="button"
          className={control}
          disabled={busy || Boolean(conflict)}
          onClick={() => save({ favorite: !saved.favorite }, saved.revision)}
        >
          {saved.favorite ? "Убрать из избранного" : "В избранное"}
        </button>
      </div>
      <form className="grid gap-3" onSubmit={submit}>
        <label className="font-medium" htmlFor="tarot-private-note">
          Личная заметка
        </label>
        <textarea
          id="tarot-private-note"
          value={draft}
          rows={4}
          disabled={busy}
          readOnly={Boolean(conflict)}
          onChange={(event) => {
            setDraft(event.target.value);
            setMessage(null);
          }}
          className="w-full min-w-0 rounded-2xl border border-border-default bg-surface-subtle p-3 text-base text-text-primary focus-visible:outline-2 focus-visible:outline-accent-gold"
        />
        <button
          type="submit"
          className={`${control} justify-self-start`}
          disabled={busy || Boolean(conflict) || draft === (saved.note ?? "")}
        >
          Сохранить заметку
        </button>
      </form>
      {error && <p role="alert">{error}</p>}
      {message && (
        <p role="status" className={label}>
          {message}
        </p>
      )}
      {conflict && (
        <div
          className="grid gap-3 rounded-2xl border border-accent-gold p-4"
          aria-label="Конфликт сохранения"
        >
          <p role="status">Запись изменилась в другой вкладке.</p>
          {conflict.current ? (
            <>
              {"note" in conflict.change ? (
                <>
                  <p className={label}>Сохранённая заметка</p>
                  <p className="whitespace-pre-wrap [overflow-wrap:anywhere]">
                    {conflict.current.note ?? "Пусто"}
                  </p>
                </>
              ) : (
                <p>
                  {conflict.current.favorite
                    ? "Запись в избранном."
                    : "Запись не в избранном."}
                </p>
              )}
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  className={control}
                  disabled={busy}
                  onClick={() => {
                    if (!conflict.current) return;
                    const followsSavedNote = draft === (saved.note ?? "");
                    setSaved(conflict.current);
                    if ("note" in conflict.change || followsSavedNote)
                      setDraft(conflict.current.note ?? "");
                    setConflict(null);
                    setError(null);
                  }}
                >
                  Оставить сохранённую версию
                </button>
                <button
                  type="button"
                  className={control}
                  disabled={busy}
                  onClick={() => {
                    if (conflict.current)
                      void save(conflict.change, conflict.current.revision);
                  }}
                >
                  {"note" in conflict.change
                    ? "Сохранить мою заметку"
                    : "Применить мою отметку"}
                </button>
              </div>
            </>
          ) : (
            <button
              type="button"
              className={`${control} justify-self-start`}
              disabled={busy}
              onClick={reloadConflict}
            >
              Загрузить сохранённую версию
            </button>
          )}
        </div>
      )}
    </section>
  );
}
