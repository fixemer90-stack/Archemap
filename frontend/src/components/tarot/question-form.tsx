"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError } from "@/lib/api-client";
import {
  createTarotReading,
  getTarotOverview,
  tarotDailyHref,
  tarotJournalHref,
  tarotProfileHref,
  tarotReadingHref,
  type TarotOverview,
  type TarotQuestion,
} from "@/lib/tarot";
import { stageTarotReading } from "@/lib/tarot-transition";
import { useAuthStore } from "@/stores/auth-store";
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
import { RepeatDialog } from "./repeat-dialog";

const layouts = {
  single: ["Ответ на вопрос"],
  situation: ["Ситуация", "Препятствие", "Совет"],
  relationship: ["Я", "Другой человек", "Что между нами"],
} as const;

type Submission = { key: string; body: TarotQuestion };
type Repeat = { id: string; body: TarotQuestion };
type Problem = {
  text: string;
  readingId?: string;
  previousId?: string;
  resetsAt?: string;
  confirmProfile?: boolean;
};

export function TarotQuestionForm() {
  const accountId = useAuthStore((state) => state.user?.id);
  return accountId ? (
    <QuestionForm key={accountId} accountId={accountId} />
  ) : null;
}

function QuestionForm({ accountId }: { accountId: string }) {
  const router = useRouter();
  const [overview, setOverview] = useState<TarotOverview | null>(null);
  const [loadError, setLoadError] = useState(false);
  const [load, setLoad] = useState(0);
  const [question, setQuestion] = useState("");
  const [spread, setSpread] = useState<TarotQuestion["spread"]>("single");
  const [profile, setProfile] = useState("");
  const [busy, setBusy] = useState(false);
  const [repeat, setRepeat] = useState<Repeat | null>(null);
  const [replay, setReplay] = useState<Submission | null>(null);
  const [problem, setProblem] = useState<Problem | null>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const pending = useRef(false);
  const mounted = useRef(false);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  useEffect(() => {
    let active = true;
    getTarotOverview().then(
      (result) => {
        if (!active) return;
        if (typeof result?.generation_enabled !== "boolean") setLoadError(true);
        else {
          setOverview(result);
          setLoadError(false);
        }
      },
      () => {
        if (active) setLoadError(true);
      },
    );
    return () => {
      active = false;
    };
  }, [load]);

  const selected = overview?.profiles.find((item) => item.id === profile)?.id;
  const needsSelection = overview?.profile_status === "select";
  const canSubmit =
    overview?.generation_enabled &&
    (overview.profile_status === "ready" || (needsSelection && selected));
  const fieldsBlocked = busy || Boolean(replay);

  async function send(submission: Submission) {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    setRepeat(null);
    setProblem(null);
    try {
      const accepted = await createTarotReading(
        submission.key,
        submission.body,
      );
      if (mounted.current) {
        stageTarotReading(accountId, accepted);
        router.push(tarotReadingHref(accepted.id));
      }
      return;
    } catch (error) {
      if (!mounted.current) return;
      const detail =
        error instanceof ApiError
          ? (
              error.data as
                | {
                    detail?: {
                      code?: string;
                      previous_id?: string;
                      reading_id?: string;
                      resets_at?: string;
                    };
                  }
                | undefined
            )?.detail
          : undefined;
      const code = detail?.code;
      if (error instanceof ApiError && error.status < 500) {
        setReplay(null);
        if (
          error.status === 409 &&
          code === "repeat_question" &&
          detail?.previous_id
        ) {
          setRepeat({ id: detail.previous_id, body: submission.body });
        } else if (error.status === 429 && code === "daily_limit") {
          setProblem({
            text: "На сегодня обычный расклад уже сделан.",
            readingId: detail?.reading_id,
            previousId: submission.body.repeat_of,
            resetsAt: detail?.resets_at,
          });
        } else if (code === "profile_required") {
          setProblem({
            text: "Проверьте натальный профиль перед отправкой вопроса.",
            confirmProfile: true,
          });
          setLoad((value) => value + 1);
        } else if (code === "repeat_stale") {
          setProblem({
            text: "Предыдущий расклад изменился. Отправьте вопрос заново, чтобы проверить повтор.",
          });
        } else {
          setProblem({
            text: "Не удалось сделать расклад. Попробуйте ещё раз.",
          });
        }
      } else if (code === "generation_unavailable") {
        setReplay(null);
        setProblem({
          text: "Создание раскладов сейчас недоступно. Дневник можно открыть.",
        });
      } else {
        setReplay(submission);
        setProblem({
          text: "Связь прервалась. Повторите тот же запрос, чтобы не создавать ещё один расклад.",
        });
      }
    }
    pending.current = false;
    setBusy(false);
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending.current || repeat) return;
    if (replay) {
      void send(replay);
      return;
    }
    if (!canSubmit || !question.trim()) return;
    void send({
      key: crypto.randomUUID(),
      body: {
        question,
        spread,
        ...(needsSelection && selected ? { profile_id: selected } : {}),
      },
    });
  }

  function cancelRepeat() {
    setRepeat(null);
    requestAnimationFrame(() => input.current?.focus());
  }

  if (!overview)
    return (
      <div className={surface}>
        <p role={loadError ? "alert" : "status"}>
          {loadError ? "Нейротаро недоступно." : "Проверяем доступ…"}
        </p>
        {loadError && (
          <button
            className={`${control} justify-self-start`}
            type="button"
            onClick={() => {
              setLoadError(false);
              setLoad((value) => value + 1);
            }}
          >
            Обновить
          </button>
        )}
      </div>
    );

  return (
    <div className={surface}>
      <header className="space-y-3">
        <p className="text-sm font-medium tracking-wide text-accent-gold">
          Нейротаро
        </p>
        <h1 className={heading}>Сделать расклад</h1>
        <nav className="flex flex-wrap gap-2" aria-label="Разделы Нейротаро">
          <Link className={control} href={tarotDailyHref}>
            Таро дня
          </Link>
          <Link className={control} href={tarotJournalHref}>
            Мой дневник
          </Link>
        </nav>
      </header>
      <form className={`${panel} grid gap-5`} onSubmit={submit}>
        <label className="grid gap-2" htmlFor="tarot-question">
          <span className="font-medium">Ваш вопрос</span>
          <textarea
            id="tarot-question"
            ref={input}
            value={question}
            onChange={(event) => {
              setQuestion(event.target.value);
              setProblem(null);
            }}
            aria-describedby="tarot-question-privacy"
            readOnly={fieldsBlocked}
            rows={4}
            className="w-full min-w-0 rounded-2xl border border-border-default bg-surface p-3 text-base focus-visible:outline-2 focus-visible:outline-accent-gold"
          />
          <span id="tarot-question-privacy" className={label}>
            Не указывайте пароли, контакты и чужие личные данные.
          </span>
        </label>
        <fieldset disabled={fieldsBlocked} className="grid min-w-0 gap-3">
          <legend className="mb-2 font-medium">Схема расклада</legend>
          <div className="grid gap-2 sm:grid-cols-3">
            {(Object.keys(layouts) as TarotQuestion["spread"][]).map((id) => (
              <label
                key={id}
                className={`grid content-start gap-1 rounded-2xl border p-3 ${spread === id ? "border-accent-gold" : "border-border-default"}`}
              >
                <span className="flex items-center gap-2 font-medium">
                  <input
                    type="radio"
                    name="tarot-spread"
                    value={id}
                    checked={spread === id}
                    onChange={() => {
                      setSpread(id);
                      setProblem(null);
                    }}
                  />
                  {spreadName[id]}
                </span>
                <span className={label}>{layouts[id].join(" · ")}</span>
              </label>
            ))}
          </div>
        </fieldset>
        {overview.generation_enabled && needsSelection && (
          <label className="grid max-w-sm gap-2">
            <span>Натальный профиль</span>
            <select
              value={selected ?? ""}
              disabled={fieldsBlocked}
              onChange={(event) => setProfile(event.target.value)}
              className="min-h-11 rounded-xl border border-border-default bg-surface px-3"
            >
              <option value="">Выберите профиль</option>
              {overview.profiles.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.label}
                </option>
              ))}
            </select>
          </label>
        )}
        {!overview.generation_enabled && !replay && (
          <p className={label}>Создание новых раскладов сейчас недоступно.</p>
        )}
        {overview.generation_enabled &&
          overview.profile_status === "complete" && (
            <Link className={`${control} justify-self-start`} href="/settings">
              Завершить профиль
            </Link>
          )}
        {overview.generation_enabled &&
          (overview.profile_status === "confirm" ||
            (needsSelection && problem?.confirmProfile)) && (
            <Link
              className={`${control} justify-self-start`}
              href={tarotProfileHref}
            >
              Проверить данные профиля
            </Link>
          )}
        {(replay ||
          (overview.generation_enabled && (canSubmit || needsSelection))) && (
          <button
            type="submit"
            disabled={busy || (!replay && (!canSubmit || !question.trim()))}
            className={`${control} justify-self-start`}
          >
            {busy
              ? "Сохраняем расклад…"
              : replay
                ? "Повторить запрос"
                : "Сделать расклад"}
          </button>
        )}
        {problem && (
          <div className="grid justify-items-start gap-2">
            <p role="alert">{problem.text}</p>
            {problem.resetsAt && (
              <p className={label}>
                Следующий расклад: {formatTarotDate(problem.resetsAt)} в{" "}
                {formatTarotTime(problem.resetsAt)} МСК.
              </p>
            )}
            {problem.readingId && (
              <Link
                className={control}
                href={tarotReadingHref(problem.readingId)}
              >
                Открыть сегодняшний расклад
              </Link>
            )}
            {problem.previousId && problem.previousId !== problem.readingId && (
              <Link
                className={control}
                href={tarotReadingHref(problem.previousId)}
              >
                Открыть предыдущий расклад
              </Link>
            )}
          </div>
        )}
      </form>
      {repeat && (
        <RepeatDialog
          previousId={repeat.id}
          cancel={cancelRepeat}
          confirm={() => {
            void send({
              key: crypto.randomUUID(),
              body: { ...repeat.body, repeat_of: repeat.id },
            });
          }}
        />
      )}
    </div>
  );
}
