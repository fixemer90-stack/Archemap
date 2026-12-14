import type { TarotSpread, TarotState } from "@/lib/tarot";

export const surface =
  "mx-auto grid w-full min-w-0 max-w-4xl gap-6 py-3 pb-12 sm:py-7";
export const panel =
  "min-w-0 rounded-3xl border border-border-default bg-surface-subtle p-4 sm:p-6";
export const control =
  "inline-flex min-h-11 items-center justify-center rounded-full border border-border-default px-4 py-2 text-sm font-medium text-text-primary hover:border-accent-gold focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent-gold disabled:opacity-50";
export const heading =
  "font-[family-name:var(--font-cormorant)] text-4xl font-semibold leading-tight text-text-primary sm:text-5xl";
export const label = "text-sm text-text-muted";
export const spreadName: Record<TarotSpread, string> = {
  single: "Одна карта",
  situation: "Ситуация",
  relationship: "Отношения",
  daily: "Карта дня",
};
export const stateName: Record<TarotState, string> = {
  queued: "Готовим трактовку",
  running: "Готовим трактовку",
  ready: "Готово",
  failed: "Не удалось подготовить трактовку",
};
const moscowDate = new Intl.DateTimeFormat("ru-RU", {
  day: "numeric",
  month: "long",
  year: "numeric",
  timeZone: "Europe/Moscow",
});
export const formatTarotDate = (createdAt: string) =>
  moscowDate.format(new Date(createdAt));
const moscowTime = new Intl.DateTimeFormat("ru-RU", {
  hour: "2-digit",
  minute: "2-digit",
  timeZone: "Europe/Moscow",
});
export const formatTarotTime = (createdAt: string) =>
  moscowTime.format(new Date(createdAt));
