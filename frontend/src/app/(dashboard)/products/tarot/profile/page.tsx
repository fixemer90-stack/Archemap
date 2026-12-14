import { CompleteTarotProfile } from "@/components/tarot/complete-profile";
import { tarotDailyHref, tarotQuestionHref } from "@/lib/tarot";

export default async function TarotProfilePage({
  searchParams,
}: {
  searchParams: Promise<{ from?: string }>;
}) {
  const target =
    (await searchParams).from === "daily" ? tarotDailyHref : tarotQuestionHref;
  return <CompleteTarotProfile target={target} />;
}
