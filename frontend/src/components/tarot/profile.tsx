"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { ApiError } from "@/lib/api-client";
import {
  confirmTarotProfile,
  getTarotOverview,
  tarotDailyHref,
  tarotJournalHref,
  tarotQuestionHref,
  type TarotOverview,
} from "@/lib/tarot";
import { useAuthStore } from "@/stores/auth-store";
import { control, heading, label, panel, surface } from "./journal-ui";

export function TarotProfile() {
  const account = useAuthStore((state) => state.user?.id);
  return account ? <Profile key={account} /> : null;
}

function Profile() {
  const router = useRouter();
  const target =
    useSearchParams().get("from") === "daily"
      ? tarotDailyHref
      : tarotQuestionHref;
  const [overview, setOverview] = useState<TarotOverview | null>(null);
  const [selected, setSelected] = useState("");
  const [load, setLoad] = useState(0);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const posting = useRef<AbortController | null>(null);

  useEffect(() => {
    const request = new AbortController();
    void getTarotOverview(request.signal).then(
      (data) => {
        if (!request.signal.aborted) setOverview(data);
      },
      () => {
        if (!request.signal.aborted)
          setError("Не удалось загрузить список профилей.");
      },
    );
    return () => request.abort();
  }, [load]);
  useEffect(() => () => posting.current?.abort(), []);

  const profile =
    overview?.profiles.length === 1 ? overview.profiles[0].id : selected;
  const allowed =
    overview?.generation_enabled &&
    ["confirm", "select"].includes(overview.profile_status);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (
      !allowed ||
      posting.current ||
      !overview?.profiles.some((item) => item.id === profile)
    )
      return;
    const request = new AbortController();
    posting.current = request;
    setBusy(true);
    setError("");
    let completed = false;
    try {
      const result = await confirmTarotProfile(profile, request.signal);
      if (request.signal.aborted) return;
      if (result?.status !== "ready" || result.profile_id !== profile)
        throw new Error("Unconfirmed profile response");
      completed = true;
      router.replace(target);
    } catch (fault) {
      if (request.signal.aborted) return;
      if (fault instanceof ApiError && fault.status === 422) {
        setError(
          "Проверьте дату, время и место рождения в настройках, затем вернитесь сюда.",
        );
      } else if (
        fault instanceof ApiError &&
        [401, 403, 404].includes(fault.status)
      ) {
        setOverview(null);
        setSelected("");
        setError("Профиль больше недоступен. Обновите список.");
      } else setError("Не удалось подтвердить профиль. Попробуйте ещё раз.");
    } finally {
      if (!request.signal.aborted && !completed) {
        posting.current = null;
        setBusy(false);
      }
    }
  }

  return (
    <div className={surface}>
      <nav aria-label="Нейротаро" className="flex flex-wrap gap-2">
        <Link href={target} className={control}>
          Назад в Нейротаро
        </Link>
        <Link href={tarotJournalHref} className={control}>
          Мой дневник
        </Link>
      </nav>
      <h1 className={heading}>Подтверждение профиля</h1>
      <div className={`${panel} grid gap-3`}>
        {error && <p role="alert">{error}</p>}
        {!overview ? (
          error ? (
            <button
              type="button"
              className={`${control} justify-self-start`}
              onClick={() => {
                setError("");
                setLoad((value) => value + 1);
              }}
            >
              Обновить список
            </button>
          ) : (
            <p role="status">Проверяем профиль…</p>
          )
        ) : !overview.generation_enabled ? (
          <p>
            Создание новых раскладов сейчас недоступно. Дневник можно открыть.
          </p>
        ) : overview.profile_status === "ready" ? (
          <p>Профиль уже готов. Можно вернуться в Нейротаро.</p>
        ) : allowed && overview.profiles.length ? (
          <form className="grid gap-3" onSubmit={submit}>
            <p>
              Подтвердите, что для раскладов можно использовать дату, время и
              место рождения из выбранного профиля. Это не создаст расклад.
            </p>
            {overview.profiles.length === 1 ? (
              <p className="font-medium">{overview.profiles[0].label}</p>
            ) : (
              <label className="grid gap-2">
                <span>Натальный профиль</span>
                <select
                  value={selected}
                  disabled={busy}
                  onChange={(event) => {
                    setSelected(event.target.value);
                    setError("");
                  }}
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
            <button
              type="submit"
              className={`${control} justify-self-start`}
              disabled={busy || !profile}
            >
              {busy ? "Подтверждаем…" : "Подтвердить профиль"}
            </button>
          </form>
        ) : (
          <p>Сначала добавьте данные рождения в профиль.</p>
        )}
        {overview?.generation_enabled &&
          overview.profile_status !== "ready" && (
            <Link
              className={`${label} justify-self-start underline`}
              href="/settings"
            >
              Проверить данные рождения в настройках
            </Link>
          )}
      </div>
    </div>
  );
}
