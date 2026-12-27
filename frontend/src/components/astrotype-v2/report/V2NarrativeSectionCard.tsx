import type { V2NarrativeSectionViewModel } from "@/lib/astrotype-v2/report-view-model";
import styles from "@/components/report/reader-layout.module.css";
import { V2GlossaryText } from "./V2GlossaryText";

interface V2NarrativeSectionCardProps {
  section: V2NarrativeSectionViewModel;
  children?: React.ReactNode;
}

export function V2NarrativeSectionCard({
  section,
  children,
}: V2NarrativeSectionCardProps) {
  return (
    <article
      id={`self-section-${section.id}`}
      tabIndex={-1}
      data-v2-reader-block="narrative-section"
      data-v2-section-id={section.id}
      data-v2-paragraph-count={section.paragraphCount}
      className={`${styles.anchor} rounded-[22px] border border-border-default bg-[var(--hero-background)] p-[var(--reader-card-padding)] text-text-primary shadow-elevated`}
    >
      <div
        className={
          section.plain
            ? "mx-auto max-w-[70ch] xl:text-lg"
            : "xl:mx-auto xl:w-[calc(66%+23.5rem)]"
        }
      >
        <div className="mb-[14px] flex flex-col gap-3 md:flex-row md:items-start md:justify-between">
          <div className="space-y-2">
            {!section.plain && (
              <div className="text-[13px] font-semibold uppercase tracking-[0.08em] text-accent-gold">
                {section.eyebrow}
              </div>
            )}
            <h2 className="text-[21px] leading-tight font-semibold text-text-primary md:text-[28px]">
              {section.title}
            </h2>
          </div>
          {!section.plain && (
            <div className="rounded-full border border-border-default bg-surface-subtle px-3 py-1 text-[12px] uppercase tracking-[0.08em] text-text-secondary">
              {section.subtitle}
            </div>
          )}
        </div>

        <div
          className={
            section.plain
              ? undefined
              : "grid max-w-[108ch] gap-[18px] lg:grid-cols-[minmax(0,1fr)_minmax(0,20rem)] lg:items-start xl:max-w-none xl:grid-cols-[minmax(0,1fr)_minmax(0,22rem)] xl:gap-6"
          }
        >
          <div
            className={`${styles.prose} min-w-0 space-y-4 text-base leading-[1.6] text-text-secondary xl:text-lg xl:leading-relaxed xl:[--reader-measure:none]`}
          >
            {section.paragraphs.map((paragraph, index) => (
              <p key={`${section.id}-${index}`}>
                <V2GlossaryText text={paragraph} />
              </p>
            ))}
          </div>
          {!section.plain && (
            <aside className="h-fit rounded-[16px] border border-border-default bg-surface-subtle p-4">
              <h3 className="mb-3 text-[13px] font-semibold uppercase tracking-[0.08em] text-accent-gold">
                {section.asideTitle}
              </h3>
              <ul className="space-y-2 text-[13px] leading-[1.5] text-text-secondary">
                {section.asideBullets.map((bullet) => (
                  <li key={bullet} className="flex gap-2">
                    <span aria-hidden="true">·</span>
                    <span>{bullet}</span>
                  </li>
                ))}
              </ul>
            </aside>
          )}
        </div>
        {children}
      </div>
    </article>
  );
}
