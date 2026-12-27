import { recordReportTocClick, useReportOpened } from "@/lib/report-engagement";
import { useEffect, useRef, useState } from "react";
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
  const [active, setActive] = useState(0);
  const rail = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!chapters.length) return;
    const headings = chapters.map(({ id }) =>
      document.getElementById(`self-section-${id}`)?.querySelector("h2"),
    );
    let frame = 0;
    function measure() {
      frame = 0;
      const top = rail.current?.clientWidth ? 32 : 84;
      let index = 0;
      headings.forEach((heading, i) => {
        if (heading && heading.getBoundingClientRect().top <= top) index = i;
      });
      if (
        scrollY > 0 &&
        scrollY + innerHeight >= document.documentElement.scrollHeight - 1
      )
        index = headings.length - 1;
      setActive(index);
    }
    function schedule() {
      if (!frame) frame = requestAnimationFrame(measure);
    }
    schedule();
    const resize = new ResizeObserver(schedule);
    resize.observe(document.body);
    window.addEventListener("scroll", schedule, { passive: true });
    window.addEventListener("resize", schedule);
    return () => {
      resize.disconnect();
      window.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
      cancelAnimationFrame(frame);
    };
  }, [chapters]);
  useEffect(() => {
    const link = rail.current?.querySelector<HTMLElement>(
      '[aria-current="location"]',
    );
    const list = link?.closest("nav");
    if (
      !link ||
      !list ||
      !list.clientHeight ||
      list.contains(document.activeElement)
    )
      return;
    const rect = link.getBoundingClientRect(),
      box = list.getBoundingClientRect();
    if (rect.top < box.top || rect.bottom > box.bottom)
      list.scrollTop += rect.top - box.top - (box.height - rect.height) / 2;
  }, [active]);
  if (!chapters.length) return null;
  const list = (
    <nav className={styles.list} aria-label="Разделы отчёта">
      {chapters.map(({ id, title }, i) => (
        <div key={id}>
          {topics[id] !== topics[chapters[i - 1]?.id] && (
            <strong>{topics[id]}</strong>
          )}
          <a
            aria-current={active === i ? "location" : undefined}
            data-number={i + 1}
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
      <div ref={rail} className={styles.rail}>
        {list}
      </div>
      <details className={styles.compact}>
        <summary>Содержание отчёта</summary>
        {list}
      </details>
    </>
  );
}
