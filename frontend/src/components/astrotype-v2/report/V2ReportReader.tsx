import Link from "next/link";

import { ReaderHelpProvider } from "@/components/report/reader-help";
import styles from "@/components/report/reader-layout.module.css";
import { ReaderContents } from "@/components/report/reader-navigation";
import { Button } from "@/components/ui/button";
import type { V2ReportReaderViewModel } from "@/lib/astrotype-v2/report-view-model";
import { V2CalculationLayer } from "./V2CalculationLayer";
import { V2NarrativeSectionCard } from "./V2NarrativeSectionCard";
import { V2ReportHero } from "./V2ReportHero";

interface V2ReportReaderProps {
  viewModel: V2ReportReaderViewModel;
  isDownloadingPdf: boolean;
  onDownloadPdf: () => void;
  pdfError?: string | null;
}

export function V2ReportReader({
  viewModel,
  isDownloadingPdf,
  onDownloadPdf,
  pdfError,
}: V2ReportReaderProps) {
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
            sections={[
              ...viewModel.sections.map(({ id, title }) => ({
                id: `self-section-${id}`,
                title,
              })),
              { id: "self-calculation", title: "Карта и ключевые показатели" },
            ]}
          />
          <section data-v2-reader-block="narrative" className="space-y-[18px]">
            {viewModel.sections.map((section) => (
              <V2NarrativeSectionCard key={section.id} section={section} />
            ))}
          </section>

          <V2CalculationLayer layer={viewModel.calculationLayer} />
        </div>
      </ReaderHelpProvider>
    </main>
  );
}
