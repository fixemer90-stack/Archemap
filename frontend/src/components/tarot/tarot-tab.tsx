"use client";

import { useSearchParams } from "next/navigation";
import type { ReactNode } from "react";
import { DailyCard } from "./daily-card";

export function TarotTab({ journal }: { journal: ReactNode }) {
  const params = useSearchParams();
  return params.get("tab") === "daily" ? <DailyCard standalone /> : journal;
}
