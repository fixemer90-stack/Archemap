import type { TarotReading } from "@/lib/tarot";

// A route transition can render the committed cards before its first GET.
// This transient result is never written to browser storage or the URL.
let staged: { accountId: string; reading: TarotReading } | undefined;
let expiration: ReturnType<typeof setTimeout> | undefined;

export function stageTarotReading(accountId: string, reading: TarotReading) {
  clearTimeout(expiration);
  staged = { accountId, reading };
  expiration = setTimeout(() => {
    staged = undefined;
  }, 15_000);
}

export function peekTarotReading(accountId: string, readingId: string) {
  return staged?.accountId === accountId && staged.reading.id === readingId
    ? staged.reading
    : null;
}

export function clearStagedTarotReading(accountId: string, readingId: string) {
  if (peekTarotReading(accountId, readingId)) {
    clearTimeout(expiration);
    staged = undefined;
  }
}
