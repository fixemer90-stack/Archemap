// Compile-only: JSON imports widen literal strings. Narrow discriminants
// without casting away missing fields or replacing fixture values.
import examples from "../../contracts/fixtures/tarot/read-contract-v1.json";
import type {
  createTarotReading,
  getTarotOverview,
  getTarotReading,
  openTarotDaily,
} from "@/lib/tarot";

export function admissionContract() {
  const { overview, create, reading, daily_reading: daily } = examples;
  if (
    overview.profile_status !== "confirm" ||
    create.spread !== "single" ||
    reading.kind !== "question" ||
    reading.spread !== "single" ||
    reading.state !== "queued" ||
    daily.kind !== "daily" ||
    daily.spread !== "daily" ||
    daily.state !== "queued"
  ) {
    throw new Error("Unexpected admission example");
  }
  const response: Awaited<ReturnType<typeof getTarotOverview>> = {
    ...overview,
    profile_status: overview.profile_status,
  };
  const clock: string = response.server_now;
  const request: Parameters<typeof createTarotReading>[1] = {
    ...create,
    spread: create.spread,
  };
  const question: Awaited<ReturnType<typeof createTarotReading>> = {
    ...reading,
    kind: reading.kind,
    spread: reading.spread,
    state: reading.state,
  };
  const card: Awaited<ReturnType<typeof openTarotDaily>> = {
    ...daily,
    kind: daily.kind,
    spread: daily.spread,
    state: daily.state,
  };
  const saved: Awaited<ReturnType<typeof getTarotReading>>[] = [question, card];
  return { clock, request, saved };
}
