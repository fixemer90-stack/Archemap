"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { ArrowRight } from "lucide-react";
import { Button } from "@/components/ui/button";

interface Profile {
  id: string;
  name: string;
  birth_date: string;
  birth_place: string;
}

type ProfileList =
  { kind: "loading" | "error" } | { kind: "ready"; profiles: Profile[] };

export default function SelfProductPage() {
  const [list, setList] = useState<ProfileList>({ kind: "loading" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    async function fetchProfiles() {
      try {
        const res = await fetch("/api/v1/profiles", {
          credentials: "include",
          signal: controller.signal,
        });
        if (!res.ok) throw new Error("Profiles unavailable");
        const data = await res.json();
        if (!controller.signal.aborted) {
          setList({ kind: "ready", profiles: data.items ?? [] });
        }
      } catch {
        if (!controller.signal.aborted) setList({ kind: "error" });
      }
    }
    void fetchProfiles();
    return () => controller.abort();
  }, [attempt]);

  const profiles = list.kind === "ready" ? list.profiles : [];

  return (
    <div className="min-w-0 space-y-8 [overflow-wrap:anywhere]">
      {/* Header */}
      <div>
        <h1 className="font-[family-name:var(--font-cormorant)] text-3xl font-semibold text-text-primary">
          Astrotype Self
        </h1>
        <p className="text-sm text-text-secondary mt-1">
          Личный отчёт по натальной карте: основные темы и пояснения к расчёту.
        </p>
      </div>

      {/* What you get */}
      <div className="glass p-6 space-y-4">
        <h2 className="font-[family-name:var(--font-cormorant)] text-lg font-semibold text-text-primary">
          Что входит в отчёт
        </h2>
        <div className="grid gap-3 sm:grid-cols-2">
          {[
            "Натальная карта: 12 планет в знаках и домах, аспекты",
            "Факты карты: положения, дома, аспекты и балансы",
            "Синтез: темы, напряжения и смысловая структура",
            "Цепочка доказательств: факты → синтез → разделы отчёта",
          ].map((item) => (
            <div key={item} className="flex items-start gap-2">
              <span className="text-accent-gold mt-0.5 text-xs">✦</span>
              <span className="text-sm text-text-secondary">{item}</span>
            </div>
          ))}
        </div>
      </div>

      {/* My reports */}
      {profiles.length > 0 && (
        <div className="space-y-4">
          <h2 className="font-[family-name:var(--font-cormorant)] text-xl font-semibold text-text-primary">
            Мои отчёты Self
          </h2>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {profiles.map((profile) => (
              <Link
                key={profile.id}
                href={`/report/v2/${profile.id}`}
                className="glass p-5 space-y-2 hover:border-control transition-all group"
              >
                <div className="flex items-center justify-between">
                  <span className="min-w-0 font-medium text-text-primary">
                    {profile.name || "Без имени"}
                  </span>
                  <ArrowRight className="h-4 w-4 shrink-0 text-text-muted group-hover:text-accent-gold transition-colors" />
                </div>
                <p className="text-xs text-text-muted">
                  {profile.birth_date} · {profile.birth_place}
                </p>
              </Link>
            ))}
          </div>
        </div>
      )}

      {list.kind === "loading" && (
        <p role="status" className="glass p-5 text-text-secondary">
          Загружаем ваши профили…
        </p>
      )}
      {list.kind === "error" && (
        <div className="glass space-y-4 p-5 sm:p-8">
          <p role="alert" className="text-text-secondary">
            Не удалось загрузить профили. Попробуйте ещё раз.
          </p>
          <Button
            className="min-h-11"
            onClick={() => {
              setList({ kind: "loading" });
              setAttempt((previous) => previous + 1);
            }}
          >
            Повторить
          </Button>
        </div>
      )}
      {list.kind === "ready" && profiles.length === 0 && (
        <div className="glass space-y-4 p-5 text-center sm:p-8">
          <p className="text-text-secondary">
            У вас пока нет отчётов Self. Введите данные рождения и получите свою
            карту.
          </p>
          <Button asChild className="h-auto min-h-11 whitespace-normal">
            <Link href="/register">
              Построить карту
              <ArrowRight className="h-4 w-4 ml-1" />
            </Link>
          </Button>
        </div>
      )}
    </div>
  );
}
