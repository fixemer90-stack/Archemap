import type { ReactNode } from "react";
import { ExpertBlocks } from "@/components/astrotype-v2/report/ExpertBlocks";
import { SelfContents } from "@/components/astrotype-v2/report/SelfContents";
import layout from "@/components/astrotype-v2/report/SelfContents.module.css";
import styles from "@/components/report/reader-layout.module.css";
import { expertDocument } from "@/lib/astrotype-v2/expert-document";
import {
  getCareerReportPdfUrl,
  type CareerReportPayload,
} from "@/lib/api/career";
import { Button } from "@/components/ui/button";
import { Download } from "lucide-react";

const version = "career_expert_document_v1";
export function isCareerExpert(payload: CareerReportPayload) {
  return (
    payload.versions?.scoring?.startsWith("career_expert_") ||
    String(payload.assembled_payload?.contract_version).startsWith(
      "career_expert_",
    )
  );
}
function published(payload: CareerReportPayload, reportId: string) {
  const data = payload.assembled_payload;
  if (
    payload.contract_version !== "career_report_read_v1" ||
    payload.status !== "ready" ||
    payload.report_id !== reportId ||
    data?.contract_version !== version
  )
    return null;
  // A saved title, when present, is always the first block; Self validates the complete order.
  const title =
    Array.isArray(data.blocks) &&
    (data.outline as { title_id?: unknown } | null)?.title_id === 1
      ? data.blocks[0]?.text
      : "Карьерный отчёт";
  return expertDocument({ ...data, title });
}
const card =
  "rounded-[22px] border border-border-default bg-[var(--hero-background)] p-[var(--reader-card-padding)] shadow-elevated";
const prose =
  "mx-auto max-w-[70ch] space-y-4 text-base leading-relaxed text-text-secondary xl:text-lg";
export function CareerExpertReader({
  payload,
  reportId,
  children,
}: {
  payload: CareerReportPayload;
  reportId: string;
  children: ReactNode;
}) {
  const doc = published(payload, reportId);
  if (!doc)
    return (
      <main
        className={`${styles.frame} ${styles.stack} mx-auto max-w-2xl py-6`}
      >
        {children}
        <p role="alert">
          Не удалось открыть отчёт. Обновите страницу или вернитесь к списку
          отчётов.
        </p>
      </main>
    );
  const { introduction, chapters } = doc;
  const links = chapters.length
    ? [
        ...(introduction.length
          ? [{ id: String(introduction[0].id), title: "Вступление" }]
          : []),
        ...chapters.flatMap(({ heading, body }) => [
          { id: String(heading.id), title: heading.text },
          ...body
            .filter((b) => "subheading" in b && b.subheading)
            .map((b) => ({
              id: String(b.id),
              title: b.text,
              subheading: true,
            })),
        ]),
      ]
    : [];
  return (
    <article
      className={`${styles.frame} ${styles.stack} mx-auto max-w-[1440px] pt-6 pb-20 text-text-primary`}
    >
      <nav
        aria-label="Действия с отчётом"
        className={`${styles.actions} flex flex-wrap items-center justify-between gap-3 print:hidden`}
      >
        {children}
        <Button asChild variant="outline">
          <a href={getCareerReportPdfUrl(reportId)} download>
            <Download aria-hidden="true" />
            Скачать PDF
          </a>
        </Button>
      </nav>
      <header className={`${card} md:p-10`}>
        <p className="text-xs uppercase tracking-[0.28em] text-accent-gold">
          Astrotype · Карьера
        </p>
        <h1
          data-expert-block={doc.titleId ?? undefined}
          className="mt-4 max-w-4xl font-[family-name:var(--font-cormorant)] text-3xl leading-tight font-semibold sm:text-5xl"
        >
          {doc.title}
        </h1>
      </header>
      <div className={layout.container}>
        <div className={links.length ? layout.book : undefined}>
          <SelfContents product="career" chapters={links} reportId={reportId} />
          <div className="min-w-0 space-y-[18px]">
            {!!introduction.length && (
              <article
                className={card}
                tabIndex={-1}
                id={`career-block-${introduction[0].id}`}
              >
                <div className={prose}>
                  <ExpertBlocks career blocks={introduction} />
                </div>
              </article>
            )}
            {chapters.map(({ heading, body }) => (
              <article
                key={heading.id}
                className={card}
                tabIndex={-1}
                id={`career-block-${heading.id}`}
              >
                <div className={prose}>
                  <h2
                    className="text-[21px] leading-tight font-semibold text-text-primary md:text-[28px]"
                    data-expert-block={heading.id}
                  >
                    {heading.text}
                  </h2>
                  <ExpertBlocks career blocks={body} />
                </div>
              </article>
            ))}
          </div>
        </div>
      </div>
    </article>
  );
}
