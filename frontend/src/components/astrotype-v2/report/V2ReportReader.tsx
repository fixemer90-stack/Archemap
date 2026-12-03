import Link from "next/link";

import { ReaderHelpProvider } from "@/components/report/reader-help";
import styles from "@/components/report/reader-layout.module.css";
import { ReaderContents } from "@/components/report/reader-navigation";
import { Button } from "@/components/ui/button";
import type { V2ReportReaderViewModel } from "@/lib/astrotype-v2/report-view-model";
import { Loader2 } from "lucide-react";
import { V2CalculationLayer } from "./V2CalculationLayer";
import { V2NarrativeSectionCard } from "./V2NarrativeSectionCard";
import { V2ReportHero } from "./V2ReportHero";

interface V2ReportReaderProps {
  viewModel: V2ReportReaderViewModel;
  reportStatus: string;
  reportId: string;
  isFollowingGeneration: boolean;
  refreshFailed: boolean;
  isDownloadingPdf: boolean;
  onDownloadPdf: () => void;
  pdfError?: string | null;
}

export function V2ReportReader({
  viewModel,
  reportStatus,
  reportId,
  isFollowingGeneration,
  refreshFailed,
  isDownloadingPdf,
  onDownloadPdf,
  pdfError,
}: V2ReportReaderProps) {
  const pending =
    reportStatus === "deterministic_ready" ||
    reportStatus === "narrative_generating";
  const loading = pending && isFollowingGeneration && !refreshFailed;
  const notice =
    reportStatus === "narrative_failed"
      ? "Не удалось подготовить текст отчёта"
      : reportStatus === "partial"
        ? "Часть текстовых разделов недоступна"
        : !pending
          ? null
          : refreshFailed
            ? "Не удалось обновить текст отчёта. Зайдите в отчёт чуть позже"
            : loading
              ? "Готовим текст отчёта. Он появится здесь автоматически"
              : "Текст ещё готовится. Зайдите в отчёт чуть позже";

  return (
    <main
      data-v2-reader="canonical"
      className={`${styles.frame} min-h-screen bg-[var(--hero-background)] py-6 md:py-8`}
    >
      <ReaderHelpProvider>
        <div className={`${styles.stack} mx-auto w-full max-w-[1840px]`}>
          <div className={`${styles.actions} flex justify-start`}>
            <Button variant="outline" asChild>
              <Link href="/dashboard">В кабинет</Link>
            </Button>
          </div>

          <V2ReportHero
            hero={viewModel.hero}
            isDownloadingPdf={isDownloadingPdf}
            onDownloadPdf={onDownloadPdf}
          />

          {pdfError && (
            <div className="rounded-2xl border border-red-300/30 bg-red-950/30 px-4 py-3 text-sm text-red-100">
              {pdfError}
            </div>
          )}

          <ReaderContents
            observation={
              reportStatus === "complete"
                ? { product: "self", reportId }
                : undefined
            }
            sections={[
              ...viewModel.sections.map(({ id, title }) => ({
                id: `self-section-${id}`,
                title,
              })),
              { id: "self-calculation", title: "Карта и ключевые показатели" },
            ]}
          />
          <section
            data-v2-reader-block="narrative"
            className="flex flex-col gap-[18px]"
          >
            {viewModel.sections.map((section) => (
              <V2NarrativeSectionCard key={section.id} section={section} />
            ))}
            <div role="status" className={notice ? undefined : "sr-only"}>
              {notice ? (
                <p
                  data-self-narrative-status={loading ? "loading" : "notice"}
                  className="flex items-start gap-3 rounded-[22px] border border-border-default bg-surface px-[var(--reader-card-padding)] py-4 text-text-primary [overflow-wrap:normal]"
                >
                  {loading && (
                    <Loader2
                      aria-hidden="true"
                      className="mt-0.5 size-5 shrink-0 animate-spin text-accent-gold motion-reduce:animate-none"
                    />
                  )}
                  <span>{notice}</span>
                </p>
              ) : reportStatus === "complete" ? (
                "Текст отчёта готов"
              ) : null}
            </div>
          </section>

          <V2CalculationLayer layer={viewModel.calculationLayer} />
        </div>
      </ReaderHelpProvider>
    </main>
  );
}
