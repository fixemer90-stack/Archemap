import { recordReportTocClick, useReportOpened } from "@/lib/report-engagement";
import styles from "./SelfContents.module.css";
const topics: Record<string, string> = {
  core: "Личность",
  impression: "Личность",
  perception: "Восприятие и чувства",
  emotions: "Восприятие и чувства",
  desires: "Желания и поступки",
  action: "Желания и поступки",
  closeness: "Близость и противоречия",
  conflict: "Близость и противоречия",
  blindspots: "Взгляд на себя",
  potential: "Взгляд на себя",
};
type Chapter = { id: string; title: string };
export function SelfContents({
  chapters,
  reportId,
}: {
  chapters: Chapter[];
  reportId?: string;
}) {
  const observation =
    reportId && chapters.length
      ? { product: "self" as const, reportId }
      : undefined;
  useReportOpened(observation);
  if (!chapters.length) return null;
  const list = (
    <nav className={styles.list} aria-label="Разделы отчёта">
      {chapters.map(({ id, title }, i) => (
        <div key={id}>
          {topics[id] !== topics[chapters[i - 1]?.id] && (
            <strong>{topics[id]}</strong>
          )}
          <a
            href={`#self-section-${encodeURIComponent(id)}`}
            onClick={(e) => {
              if (observation && e.nativeEvent.isTrusted)
                recordReportTocClick(observation);
            }}
          >
            {title}
          </a>
        </div>
      ))}
      <a href="#self-calculation">Карта и расчёты</a>
    </nav>
  );
  return (
    <>
      <div className={styles.rail}>{list}</div>
      <details className={styles.compact}>
        <summary>Содержание отчёта</summary>
        {list}
      </details>
    </>
  );
}
