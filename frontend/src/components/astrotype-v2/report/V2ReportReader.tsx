import { ExpertBlocks } from "./ExpertBlocks";
import { QuickThemeToggle } from "@/components/layout/header";
import Link from "next/link";
import { Component, createRef, useEffect, useState } from "react";

import { ReaderHelpProvider } from "@/components/report/reader-help";
import styles from "@/components/report/reader-layout.module.css";
import layout from "./SelfContents.module.css";
import {
  SelfContents,
  Resume,
  ChapterSteps,
  type Place,
  readFrom,
} from "./SelfContents";
import { ReaderContents } from "@/components/report/reader-navigation";
import { Button } from "@/components/ui/button";
import type { V2ReportReaderViewModel } from "@/lib/astrotype-v2/report-view-model";
import { Loader2 } from "lucide-react";
import { V2GlossaryText } from "./V2GlossaryText";
import { V2CalculationLayer } from "./V2CalculationLayer";
import { V2NarrativeSectionCard } from "./V2NarrativeSectionCard";
import { V2ReportHero } from "./V2ReportHero";

export function ReportActions() {
  return (
    <div
      className={`${styles.actions} flex items-center gap-3 [&_button]:min-w-11`}
    >
      <Button variant="outline" asChild>
        <Link href="/dashboard">В кабинет</Link>
      </Button>
      <QuickThemeToggle />
    </div>
  );
}

interface V2ReportReaderProps {
  editions?: React.ReactNode;
  viewModel: V2ReportReaderViewModel;
  reportStatus: string;
  reportId: string;
  isFollowingGeneration: boolean;
  refreshFailed: boolean;
  onRefresh?: () => void;
  onRetry?: () => void;
  isDownloadingPdf: boolean;
  onDownloadPdf: () => void;
  pdfError?: string | null;
}

export function V2ReportReader({
  editions,
  viewModel,
  reportStatus,
  reportId,
  isFollowingGeneration,
  refreshFailed,
  onRefresh,
  onRetry,
  isDownloadingPdf,
  onDownloadPdf,
  pdfError,
}: V2ReportReaderProps) {
  const [place, setPlace] = useState<Place>();
  const readingTargets = viewModel.introduction?.length
    ? [
        {
          id: "introduction",
          title: viewModel.sections.length
            ? "Вступление"
            : viewModel.hero.title,
        },
        ...viewModel.sections,
      ]
    : viewModel.sections;
  const pending =
    reportStatus === "deterministic_ready" ||
    reportStatus === "narrative_generating";
  const [waitingForText] = useState(pending ? reportId : null);
  const [dismissed, setDismissed] = useState(false);
  const justPublished =
    !dismissed &&
    viewModel.selfCalculation &&
    waitingForText === reportId &&
    reportStatus === "complete";
  useEffect(() => {
    if (!justPublished) return;
    // Keep the notice available until the reader closes inline help.
    let timer: number;
    const dismiss = () => {
      if (document.querySelector("dialog[open]")) {
        timer = window.setTimeout(dismiss, 1000);
      } else setDismissed(true);
    };
    timer = window.setTimeout(dismiss, 6500);
    return () => window.clearTimeout(timer);
  }, [justPublished]);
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
          <ReportActions />

          <V2ReportHero
            hero={viewModel.hero}
            allowPdf={!viewModel.selfCalculation || reportStatus === "complete"}
            isDownloadingPdf={isDownloadingPdf}
            onDownloadPdf={onDownloadPdf}
          />

          {editions}
          {pdfError && (
            <div className="rounded-2xl border border-red-300/30 bg-red-950/30 px-4 py-3 text-sm text-red-100">
              {pdfError}
            </div>
          )}

          {viewModel.selfCalculation && !!readingTargets.length && (
            <Resume
              key={reportId}
              edition={reportId}
              chapters={readingTargets}
            />
          )}
          <div
            className={viewModel.selfCalculation ? layout.container : undefined}
          >
            <div
              className={
                viewModel.selfCalculation && viewModel.sections.length
                  ? layout.book
                  : styles.stack
              }
            >
              {viewModel.selfCalculation ? (
                <SelfContents
                  onLeave={setPlace}
                  chapters={viewModel.sections}
                  reportId={reportStatus === "complete" ? reportId : undefined}
                />
              ) : (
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
                    {
                      id: "self-calculation",
                      title: "Карта и ключевые показатели",
                    },
                  ]}
                />
              )}
              <div className={`${styles.stack} min-w-0`}>
                <section
                  data-v2-reader-block="narrative"
                  className="flex flex-col gap-[18px]"
                >
                  {reportStatus === "partial" &&
                    !!viewModel.missingTitles?.length && (
                      <div className="space-y-2 text-text-secondary">
                        <strong>
                          Готово {viewModel.progress.ready_segments} из{" "}
                          {viewModel.progress.total_segments}
                        </strong>
                        <p>Пока недоступны:</p>
                        <ul>
                          {viewModel.missingTitles.map((title) => (
                            <li key={title}>{title}</li>
                          ))}
                        </ul>
                      </div>
                    )}
                  {!!viewModel.introduction?.length && (
                    <article
                      id="self-section-introduction"
                      data-v2-section-id="introduction"
                      tabIndex={-1}
                      className={`${styles.anchor} rounded-[22px] border border-border-default bg-[var(--hero-background)] p-[var(--reader-card-padding)]`}
                    >
                      <div className="mx-auto max-w-[70ch] space-y-4 text-base leading-relaxed text-text-secondary xl:text-lg">
                        <ExpertBlocks blocks={viewModel.introduction} />
                      </div>
                    </article>
                  )}
                  {viewModel.sections.map((section, index) => (
                    <V2NarrativeSectionCard key={section.id} section={section}>
                      {section.plain && (
                        <ChapterSteps
                          chapters={viewModel.sections}
                          index={index}
                        />
                      )}
                    </V2NarrativeSectionCard>
                  ))}
                  <div
                    role="status"
                    className={
                      notice
                        ? undefined
                        : justPublished
                          ? "pointer-events-none fixed inset-x-0 top-3 z-50 mx-auto w-fit rounded-full border border-border-default bg-surface px-4 py-2 text-center text-text-primary shadow-elevated"
                          : "sr-only"
                    }
                  >
                    {notice ? (
                      <p
                        data-self-narrative-status={
                          loading ? "loading" : "notice"
                        }
                        className="flex items-start gap-3 rounded-[22px] border border-border-default bg-surface px-[var(--reader-card-padding)] py-4 text-text-primary [overflow-wrap:normal]"
                      >
                        {loading && (
                          <Loader2
                            aria-hidden="true"
                            className="mt-0.5 size-5 shrink-0 animate-spin text-accent-gold motion-reduce:animate-none"
                          />
                        )}
                        <span>
                          {onRefresh
                            ? "Не удалось проверить готовность отчёта."
                            : notice}
                        </span>
                      </p>
                    ) : reportStatus === "complete" ? (
                      "Текст отчёта готов"
                    ) : null}
                  </div>
                  {onRefresh ? (
                    <Button variant="outline" onClick={onRefresh}>
                      Обновить статус
                    </Button>
                  ) : onRetry ? (
                    <Button onClick={onRetry}>
                      {viewModel.progress.failed_segments === 1
                        ? "Подготовить недостающую главу"
                        : "Продолжить подготовку отчёта"}
                    </Button>
                  ) : null}
                </section>
                {viewModel.selfCalculation ? (
                  <SelfCalculation
                    key={reportId}
                    layer={viewModel.calculationLayer}
                    rows={viewModel.selfCalculation}
                    waiting={pending}
                    first={
                      viewModel.introduction?.length
                        ? "introduction"
                        : viewModel.sections[0]?.id
                    }
                    place={place}
                  />
                ) : (
                  <V2CalculationLayer layer={viewModel.calculationLayer} />
                )}
              </div>
            </div>
          </div>
        </div>
      </ReaderHelpProvider>
    </main>
  );
}

interface CalculationProps {
  layer: V2ReportReaderViewModel["calculationLayer"];
  first?: string;
  place?: Place;
  rows: NonNullable<V2ReportReaderViewModel["selfCalculation"]>;
  waiting: boolean;
}

// Measure before React inserts the chapters, not when the request starts:
// the reader may still be scrolling while a response is in flight.
class SelfCalculation extends Component<CalculationProps> {
  private readonly anchor = createRef<HTMLElement>();
  getSnapshotBeforeUpdate(previous: CalculationProps) {
    const node = this.anchor.current;
    if (!node || !previous.waiting || this.props.waiting) return null;
    const { top, bottom } = node.getBoundingClientRect();
    if (bottom <= 0 || top >= window.innerHeight) return null;
    const reading =
      node.contains(document.activeElement) ||
      document.activeElement?.closest("dialog");
    return reading || top <= 0 ? top : null;
  }
  componentDidUpdate(
    _previous: CalculationProps,
    _state: unknown,
    top: number | null,
  ) {
    const node = this.anchor.current;
    if (node && top != null)
      window.scrollBy({
        top: node.getBoundingClientRect().top - top,
        behavior: "instant",
      });
  }
  render() {
    return (
      <V2CalculationLayer
        layer={this.props.layer}
        fromFacts
        anchorRef={this.anchor}
      >
        {this.props.rows.length > 0 && (
          <details className="rounded-[22px] border border-border-default bg-surface p-[var(--reader-card-padding)]">
            <summary className="cursor-pointer text-[21px] font-semibold">
              Данные расчёта
            </summary>
            <dl className="mt-4 divide-y divide-border-default">
              {this.props.rows.map(({ label, detail }) => (
                <div
                  key={`${label}:${detail}`}
                  className="grid gap-2 py-4 sm:grid-cols-[minmax(10rem,1fr)_3fr]"
                >
                  <dt className="font-medium">
                    <V2GlossaryText text={label} />
                  </dt>
                  <dd className="text-text-secondary">
                    <V2GlossaryText text={detail} />
                  </dd>
                </div>
              ))}
            </dl>
          </details>
        )}
        {this.props.first && (
          <Button
            variant="outline"
            className="mt-4 min-h-11"
            onClick={() =>
              readFrom(
                this.props.place ?? { key: this.props.first!, paragraph: -1 },
              )
            }
          >
            {this.props.place ? "Вернуться к тексту" : "К началу портрета"}
          </Button>
        )}
      </V2CalculationLayer>
    );
  }
}
