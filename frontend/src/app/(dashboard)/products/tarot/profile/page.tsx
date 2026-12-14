import { Suspense } from "react";
import { TarotProfile } from "@/components/tarot/profile";

export default function TarotProfilePage() {
  return (
    <Suspense fallback={<p role="status">Проверяем профиль…</p>}>
      <TarotProfile />
    </Suspense>
  );
}
