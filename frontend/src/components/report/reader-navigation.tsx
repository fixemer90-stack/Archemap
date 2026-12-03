import {
  recordReportTocClick,
  useReportOpened,
  type ReportObservation,
} from "@/lib/report-engagement";
import styles from "./reader-layout.module.css";

export function ReaderContents({
  sections,
  observation,
}: {
  sections: ReadonlyArray<{ id: string; title: string }>;
  observation?: ReportObservation;
}) {
  useReportOpened(sections.length ? observation : undefined);
  if (!sections.length) return null;

  return (
    <details className={styles.contents}>
      <summary className={styles.summary}>Содержание отчёта</summary>
      <nav aria-label="Разделы отчёта">
        {sections.map((section) => (
          <a
            key={section.id}
            href={`#${encodeURIComponent(section.id)}`}
            onClick={
              observation
                ? (event) => {
                    if (event.nativeEvent.isTrusted)
                      recordReportTocClick(observation);
                  }
                : undefined
            }
          >
            {section.title}
          </a>
        ))}
      </nav>
    </details>
  );
}
