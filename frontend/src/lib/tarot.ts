import { ApiError, apiClient } from "@/lib/api-client";

export const tarotJournalHref = "/products/tarot?tab=journal";
export const tarotDailyHref = "/products/tarot?tab=daily";
export const tarotQuestionHref = "/products/tarot";
export const tarotProfileHref = "/products/tarot/profile";
const root = "/api/v1/tarot";

export type TarotFilter = "all" | "question" | "daily" | "favorite";
export type TarotState = "queued" | "running" | "ready" | "failed";
export type TarotSpread = "single" | "situation" | "relationship" | "daily";
export type TarotQuestion = {
  question: string;
  spread: Exclude<TarotSpread, "daily">;
  profile_id?: string;
  repeat_of?: string;
};
export type TarotOverview = {
  generation_enabled: boolean;
  day_msk: string;
  resets_at: string;
  profile_status: "ready" | "select" | "complete" | "confirm";
  profiles: { id: string; label: string }[];
  question_id: string | null;
  daily_id: string | null;
};
type TarotCard = {
  position: number;
  label: string;
  id: string;
  name: string;
  reversed: boolean;
};
type TarotRecord = {
  id: string;
  kind: "question" | "daily";
  spread: TarotSpread;
  question: string | null;
  day_msk: string;
  created_at: string;
  cards: TarotCard[];
  state: TarotState;
};
export type TarotSummary = TarotRecord & { favorite: boolean };
export type TarotJournalPage = {
  items: TarotSummary[];
  next_cursor: string | null;
};
export type TarotJournal = {
  revision: number;
  note: string | null;
  favorite: boolean;
};
export type TarotReading = TarotRecord & {
  attempt: number;
  body: string | null;
  failure: { code: string; retry_after: string } | null;
  journal: TarotJournal;
};
export type TarotJournalChange =
  { note: string | null } | { favorite: boolean };

export const tarotReadingHref = (id: string) =>
  `/products/tarot/readings/${encodeURIComponent(id)}`;
const readingEndpoint = (id: string) =>
  `${root}/readings/${encodeURIComponent(id)}`;

export function getTarotOverview(signal?: AbortSignal) {
  return apiClient<TarotOverview>(`${root}/overview`, { signal });
}

export function confirmTarotProfile(profileId: string, signal: AbortSignal) {
  return apiClient<{ profile_id: string; status: "ready" }>(
    `${root}/context/confirm`,
    {
      method: "POST",
      body: { profile_id: profileId },
      signal,
      retryOnAuthFailure: false,
    },
  );
}

export function openTarotDaily(key: string, profileId?: string) {
  return apiClient<TarotReading>(`${root}/daily`, {
    method: "POST",
    headers: { "Idempotency-Key": key },
    body: profileId ? { profile_id: profileId } : {},
  });
}

export function createTarotReading(key: string, body: TarotQuestion) {
  return apiClient<TarotReading>(`${root}/readings`, {
    method: "POST",
    headers: { "Idempotency-Key": key },
    body,
  });
}

export function listTarotJournal(filter: TarotFilter, cursor?: string) {
  const params = new URLSearchParams({ filter });
  if (cursor) params.set("cursor", cursor);
  return apiClient<TarotJournalPage>(`${root}/journal?${params}`);
}

export function getTarotReading(id: string, signal?: AbortSignal) {
  return apiClient<TarotReading>(readingEndpoint(id), { signal });
}

export function retryTarotReading(
  id: string,
  attempt: number,
  key: string,
  signal: AbortSignal,
) {
  return apiClient<TarotReading>(`${readingEndpoint(id)}/retry`, {
    method: "POST",
    body: { expected_attempt: attempt },
    headers: { "Idempotency-Key": key },
    retryOnAuthFailure: false,
    signal,
  });
}

export function updateTarotJournal(
  id: string,
  revision: number,
  change: TarotJournalChange,
) {
  return apiClient<TarotJournal>(`${readingEndpoint(id)}/journal`, {
    method: "PATCH",
    body: { revision, ...change },
    retryOnAuthFailure: false,
  });
}

export function isTarotRevisionConflict(error: unknown) {
  if (!(error instanceof ApiError) || error.status !== 409) return false;
  const data = error.data as { detail?: { code?: string } } | undefined;
  return data?.detail?.code === "revision_conflict";
}
