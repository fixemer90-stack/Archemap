"use client";

import Link from "next/link";
import { ApiError, apiClient } from "@/lib/api-client";
import { useEffect, useRef, useState } from "react";
import type {
  ChildGeneration,
  ChildQuestionnaire,
  ChildRecord,
} from "@/types/child";
import {
  childTerminal,
  completeChildQuestionnaire,
  createChildReport,
  getChildGeneration,
  getChildQuestionnaire,
  newChildKey,
  retryChildGeneration,
  saveChildAnswers,
} from "@/lib/api/child";
import { ChildError, ChildGenerationCopy, timeLabels } from "./child-shared";

type PendingReport = { sessionId: string; key: string };

const pendingStorageKey = (accountId: string, childId: string) =>
  `child-report-pending:${JSON.stringify([accountId, childId])}`;
const retrySourceStorageKey = (accountId: string, childId: string) =>
  `child-generation-retry-source:${JSON.stringify([accountId, childId])}`;
const retryStorageKey = (
  accountId: string,
  childId: string,
  generationId: string,
) =>
  `child-generation-retry:${JSON.stringify([accountId, childId, generationId])}`;

const transientStorage = new Map<string, string>();

function readIntent(key: string) {
  try {
    return sessionStorage.getItem(key) ?? transientStorage.get(key) ?? null;
  } catch {
    return transientStorage.get(key) ?? null;
  }
}

function writeIntent(key: string, value: string | null) {
  if (value) transientStorage.set(key, value);
  else transientStorage.delete(key);
  try {
    if (value) sessionStorage.setItem(key, value);
    else sessionStorage.removeItem(key);
  } catch {
    // Keep the opaque intent in this tab even when storage is disabled.
  }
}

export function resetChildRecoveryAfterEdit(
  accountId: string,
  childId: string,
) {
  writeIntent(pendingStorageKey(accountId, childId), null);
  // Don't reopen old progress on child selection after correction. Keep any
  // exact retry key scoped to its historical generation for a direct link.
  writeIntent(retrySourceStorageKey(accountId, childId), null);
}

function forgetRetrySource(sourceStorageKey: string, generationId: string) {
  if (readIntent(sourceStorageKey) === generationId) {
    writeIntent(sourceStorageKey, null);
  }
}

function readPendingReport(storageKey: string): PendingReport | null {
  try {
    const raw = readIntent(storageKey);
    if (!raw) return null;
    const pending = JSON.parse(raw);
    if (
      typeof pending?.sessionId === "string" &&
      typeof pending.key === "string"
    ) {
      return pending;
    }
  } catch {
    // Ignore malformed stored values.
  }
  return null;
}

export function childProgressHref(childId: string, generationId?: string) {
  const params = new URLSearchParams({ child_id: childId });
  if (generationId) params.set("generation_id", generationId);
  return `/products/child?${params}`;
}

async function requireCurrentAccount(accountId: string) {
  try {
    // Let the read-only identity check refresh credentials, but never let a
    // mutation transparently replay after credentials change.
    const user = await apiClient<{ id: string }>("/api/v1/users/me");
    if (user?.id !== accountId) throw new ApiError(401, "Session changed");
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) throw error;
    // A failed identity lookup is not a rejection of the pending mutation.
    throw new Error("Could not check the current session", { cause: error });
  }
}

function requireGenerationId(accepted: ChildGeneration) {
  if (typeof accepted?.generation_id !== "string" || !accepted.generation_id) {
    throw new Error("Missing generation ID");
  }
  return accepted;
}

async function submitReport(
  accountId: string,
  childId: string,
  pending: PendingReport,
  isMounted: () => boolean,
) {
  await requireCurrentAccount(accountId);
  if (!isMounted()) throw new Error("Child panel is no longer mounted");
  return requireGenerationId(
    await createChildReport(childId, pending.sessionId, pending.key),
  );
}

function rejectedReport(error: unknown) {
  // Only release the request when the API rejects its target or inputs.
  // Temporary access/transport errors must not turn a retry into a fresh POST.
  return error instanceof ApiError && [404, 409, 422].includes(error.status);
}

async function getOwnedGeneration(childId: string, generationId: string) {
  const data = await getChildGeneration(generationId);
  if (data?.child_id !== childId || data.generation_id !== generationId) {
    throw new ApiError(404, "Unavailable");
  }
  return data;
}

export function ChildQuestionnairePanel({
  accountId,
  child,
  onBusy,
  resumeGenerationId,
  onAccepted,
  onProblem,
}: {
  accountId: string;
  child: ChildRecord;
  onBusy: (busy: boolean) => void;
  resumeGenerationId?: string;
  onAccepted: (childId: string, generationId: string) => void;
  onProblem: (error: unknown) => void;
}) {
  const [draft, setDraft] = useState<ChildQuestionnaire | null>(null);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [error, setError] = useState<unknown>(null);
  const [saving, setSaving] = useState(false);
  const [review, setReview] = useState(false);
  const [consent, setConsent] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [generation, setGeneration] = useState<ChildGeneration | null>(null);
  const [pollPaused, setPollPaused] = useState(false);
  const [initialGenerationId] = useState(resumeGenerationId);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [loadFailed, setLoadFailed] = useState(false);
  const [pendingRecovery, setPendingRecovery] = useState<PendingReport | null>(
    null,
  );
  const [pendingRetry, setPendingRetry] = useState<string | null>(null);
  const [retryRejected, setRetryRejected] = useState(false);
  const completeKey = useRef<string | null>(null);
  const replay = useRef<Promise<ChildGeneration> | null>(null);
  const alive = useRef(true);
  const reviewHeading = useRef<HTMLHeadingElement>(null);
  const saveQueue = useRef<Promise<unknown>>(Promise.resolve());
  const revision = useRef(0);
  const savedAnswers = useRef<Record<string, string>>({});
  const readOnly = error instanceof ApiError && error.status === 401;
  const storageKey = pendingStorageKey(accountId, child.id);
  const retrySourceKey = retrySourceStorageKey(accountId, child.id);

  useEffect(() => {
    alive.current = true;
    let active = true;
    const pending = initialGenerationId ? null : readPendingReport(storageKey);
    const storedSource =
      !initialGenerationId && !pending ? readIntent(retrySourceKey) : null;
    const storedRetry =
      storedSource &&
      readIntent(retryStorageKey(accountId, child.id, storedSource));
    const generationId =
      initialGenerationId || (storedRetry ? storedSource : null);

    async function load() {
      try {
        if (generationId) {
          // A stored explicit retry only locates its source. Never replay it
          // during mount; the next POST still needs an explicit click.
          const data = await getOwnedGeneration(child.id, generationId).catch(
            (e) => {
              if (
                !initialGenerationId &&
                e instanceof ApiError &&
                e.status === 404
              ) {
                if (active) forgetRetrySource(retrySourceKey, generationId);
                return null;
              }
              throw e;
            },
          );
          if (!active) return;
          if (data) {
            setPendingRetry(
              readIntent(retryStorageKey(accountId, child.id, generationId)),
            );
            setGeneration(data);
            return;
          }
        }
        if (pending) {
          // Replay only the user's original consented POST, with its exact key
          // and session ID. The server decides whether the request is applicable.
          const data = await (replay.current ??= submitReport(
            accountId,
            child.id,
            pending,
            () => alive.current,
          ).finally(() => {
            replay.current = null;
          }));
          if (!active) return;
          onAccepted(child.id, data.generation_id);
          writeIntent(storageKey, null);
          setGeneration(data);
        } else {
          const data = await getChildQuestionnaire(child.id);
          if (!active) return;
          setDraft(data);
          const loaded = Object.fromEntries(
            data.answers.map((answer) => [answer.question_key, answer.option]),
          );
          savedAnswers.current = loaded;
          setAnswers(loaded);
        }
      } catch (e) {
        if (active) {
          if (pending && rejectedReport(e)) writeIntent(storageKey, null);
          else if (pending) setPendingRecovery(pending);
          setLoadFailed(!pending || rejectedReport(e));
          setError(e);
          onProblem(e);
        }
      }
    }
    void load();
    return () => {
      active = false;
      alive.current = false;
    };
  }, [
    accountId,
    child.id,
    initialGenerationId,
    loadAttempt,
    onAccepted,
    onProblem,
    retrySourceKey,
    storageKey,
  ]);
  useEffect(() => {
    if (review) reviewHeading.current?.focus();
  }, [review]);
  useEffect(() => {
    // A terminal accepted DTO is not the full status response (no operation
    // metadata). Read it once before deciding whether retry applies.
    if (
      !generation ||
      (generation.child_id && childTerminal(generation.status)) ||
      pollPaused
    )
      return;
    let active = true;
    const timer = window.setTimeout(
      () => {
        getOwnedGeneration(child.id, generation.generation_id)
          .then((next) => {
            if (!active) return;

            setPendingRetry(
              readIntent(
                retryStorageKey(accountId, child.id, next.generation_id),
              ),
            );
            setGeneration(next);
          })
          .catch((e) => {
            if (active) {
              setError(e);
              onProblem(e);
              setPollPaused(true);
            }
          });
      },
      Math.max(500, generation.poll_after_ms ?? 2000),
    );
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [accountId, child.id, generation, pollPaused, onProblem]);

  function answer(key: string, value: string) {
    if (!draft) return;
    const next = { ...answers, [key]: value };
    setAnswers(next);
    setError(null);
    setSaving(true);
    onBusy(true);
    const currentRevision = ++revision.current;
    // Serialize writes so a slower earlier request cannot overwrite a later answer.
    saveQueue.current = saveQueue.current
      .catch(() => undefined)
      .then(() => saveChildAnswers(draft.session_id, next))
      .then((saved) => {
        savedAnswers.current = Object.fromEntries(
          saved.answers.map((answer) => [answer.question_key, answer.option]),
        );
        if (alive.current && currentRevision === revision.current) {
          setDraft(saved);
          setSaving(false);
          onBusy(false);
        }
      })
      .catch((e) => {
        if (alive.current && currentRevision === revision.current) {
          setError(e);
          setAnswers(savedAnswers.current);
          setSaving(false);
          onBusy(false);
          onProblem(e);
        }
        throw e;
      });
    void saveQueue.current.catch(() => undefined);
  }
  async function finish() {
    if (!draft || !consent || submitting || readOnly || pendingRecovery) return;
    setSubmitting(true);
    onBusy(true);
    setError(null);
    try {
      await saveQueue.current;
      let complete = draft;
      if (draft.status !== "completed") {
        completeKey.current ??= newChildKey("complete");
        complete = await completeChildQuestionnaire(
          draft.session_id,
          completeKey.current,
        );
        if (alive.current) setDraft(complete);
      }
      if (!alive.current) return;
      const pending = {
        sessionId: complete.session_id,
        key: newChildKey("report"),
      };
      writeIntent(storageKey, JSON.stringify(pending));
      await recoverReport(pending);
    } catch (e) {
      if (alive.current) {
        setError(e);
        onProblem(e);
      }
    } finally {
      if (alive.current) {
        setSubmitting(false);
        onBusy(false);
      }
    }
  }

  async function recoverReport(pending: PendingReport) {
    try {
      const accepted = await submitReport(
        accountId,
        child.id,
        pending,
        () => alive.current,
      );
      if (!alive.current) return;
      onAccepted(child.id, accepted.generation_id);
      writeIntent(storageKey, null);
      setPendingRecovery(null);
      setGeneration(accepted);
    } catch (e) {
      if (!alive.current) return;
      if (rejectedReport(e)) {
        writeIntent(storageKey, null);
        setPendingRecovery(null);
        setConsent(false);
        setLoadFailed(!draft);
      } else {
        setPendingRecovery(pending);
      }
      setError(e);
      onProblem(e);
    }
  }

  async function retryGeneration(source: ChildGeneration) {
    if (submitting || readOnly || retryRejected) return;
    const intent = retryStorageKey(accountId, child.id, source.generation_id);
    // Eligibility gates a fresh attempt, not replay of a stored exact key.
    const key =
      readIntent(intent) ??
      (pendingRetry === null && source.can_retry === true
        ? newChildKey("generation-retry")
        : null);
    if (!key) return;
    writeIntent(intent, key);
    writeIntent(retrySourceKey, source.generation_id);
    setPendingRetry(key);
    setSubmitting(true);
    onBusy(true);
    setError(null);
    try {
      await requireCurrentAccount(accountId);
      if (!alive.current) return;
      const accepted = requireGenerationId(
        await retryChildGeneration(source.generation_id, key),
      );
      if (!alive.current) return;
      onAccepted(child.id, accepted.generation_id);
      writeIntent(intent, null);
      forgetRetrySource(retrySourceKey, source.generation_id);
      setPendingRetry(null);
      setGeneration(accepted);
    } catch (e) {
      if (!alive.current) return;
      if (rejectedReport(e)) {
        writeIntent(intent, null);
        forgetRetrySource(retrySourceKey, source.generation_id);
        setPendingRetry(null);
        setRetryRejected(true);
      }
      setError(e);
      onProblem(e);
    } finally {
      if (alive.current) {
        setSubmitting(false);
        onBusy(false);
      }
    }
  }

  const missing =
    draft?.required_question_ids.filter((key) => !answers[key]) ?? [];
  return (
    <section className="child-panel" aria-labelledby="child-questions-heading">
      <div className="child-eyebrow">Выбран ребёнок: {child.display_name}</div>
      <h2 id="child-questions-heading">
        Ваши наблюдения: {child.display_name}
      </h2>
      <p className="child-muted">
        {timeLabels[child.birth_time_confidence]} · {child.age.age_years} лет{" "}
        {child.age.age_months} мес. · На дату {child.age.as_of_date}
      </p>
      {error != null && <ChildError error={error} />}
      {pendingRecovery && !readOnly && (
        <button
          className="child-secondary"
          disabled={submitting}
          onClick={async () => {
            setSubmitting(true);
            onBusy(true);
            setError(null);
            try {
              await recoverReport(pendingRecovery);
            } finally {
              if (alive.current) {
                setSubmitting(false);
                onBusy(false);
              }
            }
          }}
        >
          Восстановить отправку отчёта
        </button>
      )}
      {loadFailed && !readOnly && (
        <button
          className="child-secondary"
          onClick={() => {
            setLoadFailed(false);
            setError(null);
            setLoadAttempt((attempt) => attempt + 1);
          }}
        >
          Загрузить данные снова
        </button>
      )}
      {!generation && !draft && error == null && (
        <p role="status">Загружаем сохранённые данные…</p>
      )}
      {generation ? (
        <div className="child-stack">
          <ChildGenerationCopy status={generation.status} />
          {!readOnly &&
            !retryRejected &&
            (pendingRetry || generation.can_retry === true) && (
              <button
                className="child-secondary"
                disabled={submitting}
                onClick={() => void retryGeneration(generation)}
              >
                {pendingRetry
                  ? "Восстановить запрос повторной подготовки"
                  : "Повторить подготовку отчёта"}
              </button>
            )}
          {generation.report_id && (
            <Link
              className="child-primary"
              href={`/reports/child/${encodeURIComponent(generation.report_id)}`}
            >
              Читать готовую часть
            </Link>
          )}
          <p className="child-muted">
            Сохраните ссылку на ход подготовки:{" "}
            <Link href={childProgressHref(child.id, generation.generation_id)}>
              Вернуться к подготовке
            </Link>
          </p>
          {pollPaused && (
            <button
              className="child-secondary"
              onClick={() => {
                setPollPaused(false);
                setError(null);
              }}
            >
              Проверить состояние снова
            </button>
          )}
        </div>
      ) : (
        draft &&
        !pendingRecovery && (
          <>
            <p>
              Здесь нет правильных ответов. Опишите то, что замечаете сейчас.
              Вопросы подобраны с учётом возраста на сервере; вы можете
              вернуться к сохранённому черновику.
            </p>
            {review || draft.status === "completed" ? (
              <div className="child-stack">
                <h3 ref={reviewHeading} tabIndex={-1}>
                  Проверьте перед отправкой: {child.display_name}
                </h3>
                <p className="child-muted">
                  После подтверждения ответы сохранятся отдельной неизменяемой
                  версией для этого отчёта.
                </p>
                <dl className="child-review">
                  {draft.questions.map((q) => (
                    <div key={q.key}>
                      <dt>{q.prompt}</dt>
                      <dd>
                        {q.options.find((o) => o.code === answers[q.key])
                          ?.label ?? "Ответ не указан"}
                      </dd>
                    </div>
                  ))}
                </dl>
                <label className="child-choice">
                  <input
                    type="checkbox"
                    checked={consent}
                    disabled={readOnly || submitting}
                    onChange={(e) => setConsent(e.target.checked)}
                  />
                  <span>
                    Подтверждаю ответы для ребёнка {child.display_name} и
                    понимаю, что отчёт помогает наблюдать за взаимодействием, а
                    не определяет личность ребёнка.
                  </span>
                </label>
                <div className="child-actions">
                  {draft.status !== "completed" && (
                    <button
                      className="child-secondary"
                      onClick={() => {
                        setReview(false);
                        setConsent(false);
                      }}
                    >
                      Изменить ответы
                    </button>
                  )}
                  <button
                    className="child-primary"
                    disabled={!consent || submitting || readOnly}
                    onClick={() => void finish()}
                  >
                    {submitting
                      ? "Сохраняем и начинаем…"
                      : "Подтвердить и создать отчёт"}
                  </button>
                </div>
              </div>
            ) : (
              <div className="child-stack">
                <div role="status" className="child-muted">
                  {saving
                    ? "Сохраняем…"
                    : error
                      ? "Не все изменения сохранены"
                      : "Сохранено"}
                </div>
                <p className="child-muted">
                  Отвечено:{" "}
                  {draft.questions.filter((q) => answers[q.key]).length} из{" "}
                  {draft.questions.length}
                </p>
                {draft.questions.map((q) => (
                  <fieldset
                    className="child-fieldset"
                    key={q.key}
                    disabled={readOnly}
                  >
                    <legend>
                      {q.prompt}
                      {q.required ? " *" : ""}
                    </legend>
                    {q.options.map((option) => (
                      <label className="child-choice" key={option.code}>
                        <input
                          type="radio"
                          name={`${draft.session_id}-${q.key}`}
                          value={option.code}
                          checked={answers[q.key] === option.code}
                          onChange={() => answer(q.key, option.code)}
                        />
                        <span>{option.label}</span>
                      </label>
                    ))}
                  </fieldset>
                ))}
                <p className="child-muted">
                  * Обязательный вопрос. Отправка начнётся только после проверки
                  ответов.
                </p>
                <button
                  className="child-primary"
                  disabled={saving || missing.length > 0 || error != null}
                  onClick={() => setReview(true)}
                >
                  Проверить ответы
                </button>
              </div>
            )}
          </>
        )
      )}
    </section>
  );
}
