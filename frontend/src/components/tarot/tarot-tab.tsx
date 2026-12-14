"use client";

import { useSearchParams } from "next/navigation";
import type { ReactNode } from "react";
import { DailyCard } from "./daily-card";
import { TarotQuestionForm } from "./question-form";

export function TarotTab({ journal }: { journal: ReactNode }) {
  const params = useSearchParams();
  if (params.get("tab") === "daily") return <DailyCard standalone />;
  if (params.get("tab") === "journal") return journal;
  return <TarotQuestionForm />;
}
