"use client";

import { useEffect, useRef } from "react";

export type ReportObservation = {
  product: "self" | "career" | "child";
  reportId: string;
};

const enabled = process.env.NEXT_PUBLIC_REPORT_ENGAGEMENT_ENABLED === "true";
const canonicalId = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;

type ReaderEvent = {
  product: ReportObservation["product"];
  report_id: string;
} & (
  | { event: "report_opened" }
  | { event: "report_interaction"; action: "toc_click"; interaction_id: string }
);

async function send(event: ReaderEvent) {
  try {
    await fetch("/api/v1/analytics/events", {
      method: "POST",
      credentials: "same-origin",
      redirect: "error",
      referrerPolicy: "no-referrer",
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
        "X-Analytics-Request": "1",
      },
      body: JSON.stringify(event),
      signal: AbortSignal.timeout(3000),
    });
  } catch {
    // Best effort: no logging, retry queue, auth refresh or UI changes.
  }
}

export function useReportOpened(observation?: ReportObservation) {
  const { product, reportId } = observation ?? {};
  const sent = useRef<string | null>(null);

  useEffect(() => {
    if (!enabled || !product || !reportId || !canonicalId.test(reportId))
      return;
    const key = `${product}:${reportId}`;
    const observe = () => {
      if (document.visibilityState !== "visible" || sent.current === key)
        return;
      sent.current = key;
      void send({ event: "report_opened", product, report_id: reportId });
    };
    document.addEventListener("visibilitychange", observe);
    observe();
    return () => document.removeEventListener("visibilitychange", observe);
  }, [product, reportId]);
}

export function recordReportTocClick(observation: ReportObservation) {
  if (
    !enabled ||
    document.visibilityState !== "visible" ||
    !canonicalId.test(observation.reportId)
  )
    return;
  // One random nonce per gesture, kept only in the request; never queue or cache it.
  const interactionId = globalThis.crypto?.randomUUID?.();
  if (interactionId) {
    void send({
      event: "report_interaction",
      product: observation.product,
      report_id: observation.reportId,
      action: "toc_click",
      interaction_id: interactionId,
    });
  }
}
