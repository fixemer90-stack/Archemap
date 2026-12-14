import { Suspense } from "react";
import { TarotTab } from "@/components/tarot/tarot-tab";
import { TarotJournalView } from "@/components/tarot/journal";

export default function TarotProductPage() {
  return (
    <Suspense fallback={<p role="status">Загружаем Нейротаро…</p>}>
      <TarotTab journal={<TarotJournalView />} />
    </Suspense>
  );
}
