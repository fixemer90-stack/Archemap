"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { apiClient } from "@/lib/api-client";
import {
  searchBirthPlaces,
  type GeocodeSuggestion,
} from "@/lib/api/birth-data-refinement";
import { getTarotOverview, type TarotOverview } from "@/lib/tarot";
import { useAuthStore } from "@/stores/auth-store";
import { control, heading, panel, surface } from "./journal-ui";

export function CompleteTarotProfile({ target }: { target: string }) {
  const owner = useAuthStore((state) => state.user?.id);
  return owner ? <ProfileForm key={owner} target={target} /> : null;
}

const input =
  "min-h-11 rounded-xl border border-border-default bg-surface px-3";

function ProfileForm({ target }: { target: string }) {
  const router = useRouter();
  const [overview, setOverview] = useState<TarotOverview>();
  const [query, setQuery] = useState("");
  const [places, setPlaces] = useState<GeocodeSuggestion[]>([]);
  const [place, setPlace] = useState<GeocodeSuggestion>();
  const [error, setError] = useState("");
  const [searching, setSearching] = useState(false);
  const [saving, setSaving] = useState(false);
  const searchVersion = useRef(0);
  const mutation = useRef<AbortController | null>(null);

  useEffect(() => {
    const request = new AbortController();
    void getTarotOverview(request.signal).then(
      (data) => {
        if (!request.signal.aborted) setOverview(data);
      },
      () => {
        if (!request.signal.aborted) setError("Не удалось проверить профиль.");
      },
    );
    return () => {
      request.abort();
      mutation.current?.abort();
      searchVersion.current += 1;
    };
  }, []);

  async function search() {
    const version = ++searchVersion.current;
    setError("");
    setPlaces([]);
    setPlace(undefined);
    setSearching(true);
    try {
      const { items } = await searchBirthPlaces(query.trim());
      if (searchVersion.current !== version) return;
      setPlaces(items);
      if (!items.length) setError("Место не найдено. Уточните название.");
    } catch {
      if (searchVersion.current === version)
        setError("Не удалось найти место рождения.");
    } finally {
      if (searchVersion.current === version) setSearching(false);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (
      !place ||
      mutation.current ||
      overview?.profile_status !== "complete" ||
      !overview.generation_enabled
    )
      return;
    const fields = new FormData(event.currentTarget);
    const birthTime = String(fields.get("time") ?? "");
    const name = String(fields.get("name") ?? "").trim();
    if (!name) {
      setError("Укажите имя.");
      return;
    }
    const request = new AbortController();
    mutation.current = request;
    setSaving(true);
    setError("");
    try {
      const result = await apiClient<{ id: string }>("/api/v1/profiles", {
        method: "POST",
        retryOnAuthFailure: false,
        signal: request.signal,
        body: {
          name,
          birth_date: fields.get("date"),
          birth_time: birthTime || null,
          birth_time_accuracy: birthTime ? fields.get("accuracy") : "unknown",
          birth_place: place.display_name,
          latitude: place.latitude,
          longitude: place.longitude,
          timezone: place.timezone,
        },
      });
      if (!result?.id) throw new Error("Unconfirmed profile response");
      if (!request.signal.aborted) router.replace(target);
    } catch {
      if (request.signal.aborted) return;
      // A lost response may have created the profile. Read back before another POST.
      try {
        const latest = await getTarotOverview(request.signal);
        if (request.signal.aborted) return;
        setOverview(latest);
        if (latest.profile_status !== "complete") {
          router.replace(target);
          return;
        }
        setError("Не удалось сохранить данные рождения. Попробуйте ещё раз.");
      } catch {
        if (!request.signal.aborted) {
          setOverview(undefined);
          setError(
            "Не удалось проверить сохранение. Перезагрузите страницу перед новой попыткой.",
          );
        }
      } finally {
        if (!request.signal.aborted) {
          mutation.current = null;
          setSaving(false);
        }
      }
    }
  }

  return (
    <div className={surface}>
      <Link href={target} className={`${control} justify-self-start`}>
        Назад в Нейротаро
      </Link>
      <h1 className={heading}>Данные рождения</h1>
      {error && <p role="alert">{error}</p>}
      {!overview && !error && <p role="status">Проверяем профиль…</p>}
      {overview?.generation_enabled === false && (
        <p>Создание новых раскладов сейчас недоступно.</p>
      )}
      {overview?.generation_enabled &&
        overview.profile_status !== "complete" && (
          <p>
            Профиль уже есть. Его данные можно проверить в{" "}
            <Link className="underline" href="/settings">
              настройках
            </Link>
            .
          </p>
        )}
      {overview?.generation_enabled &&
        overview.profile_status === "complete" && (
          <form className={panel} onSubmit={submit}>
            <fieldset disabled={saving} className="grid min-w-0 max-w-lg gap-4">
              <p>
                Заполните профиль для будущих раскладов. Сохранение не создаст
                расклад.
              </p>
              <label className="grid gap-1">
                Имя
                <input required name="name" maxLength={120} className={input} />
              </label>
              <label className="grid gap-1">
                Дата рождения
                <input required name="date" type="date" className={input} />
              </label>
              <label className="grid gap-1">
                Время рождения
                <input name="time" type="time" className={input} />
              </label>
              <label className="grid gap-1">
                Точность указанного времени
                <select name="accuracy" className={input}>
                  <option value="exact">Точное</option>
                  <option value="approximate">Примерное</option>
                </select>
              </label>
              <label className="grid gap-1">
                Место рождения
                <input
                  className={input}
                  value={query}
                  maxLength={150}
                  onChange={(event) => {
                    searchVersion.current += 1;
                    setSearching(false);
                    setQuery(event.target.value);
                    setPlace(undefined);
                    setPlaces([]);
                  }}
                />
              </label>
              <button
                className={`${control} justify-self-start`}
                type="button"
                disabled={searching || query.trim().length < 2}
                onClick={search}
              >
                {searching ? "Ищем…" : "Найти место"}
              </button>
              {places.map((item, index) => (
                <button
                  key={`${item.display_name}:${index}`}
                  type="button"
                  className={`${control} text-left`}
                  onClick={() => {
                    setPlace(item);
                    setPlaces([]);
                    setError("");
                  }}
                >
                  {item.display_name}
                </button>
              ))}
              {place && <p role="status">Выбрано: {place.display_name}</p>}
              <button
                className={`${control} justify-self-start`}
                type="submit"
                disabled={!place}
              >
                {saving ? "Сохраняем…" : "Сохранить профиль"}
              </button>
            </fieldset>
          </form>
        )}
    </div>
  );
}
