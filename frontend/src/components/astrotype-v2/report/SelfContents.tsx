import { recordReportTocClick, useReportOpened } from "@/lib/report-engagement";
import { useEffect, useRef, useState } from "react";
import { useParams } from "next/navigation";
import { useAuthStore } from "@/stores/auth-store";
import { readingPlace, type Place } from "@/lib/astrotype-v2/reading-place";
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
type Chapter = { id: string; title: string; subheading?: boolean };
function navigate(e: React.MouseEvent<HTMLElement>) {
  const link = (e.target as Element).closest("a");
  if (
    !link ||
    e.metaKey ||
    e.shiftKey ||
    e.altKey ||
    e.ctrlKey ||
    e.button !== 0
  )
    return;
  const target = document.getElementById(
    decodeURIComponent(link.hash.slice(1)),
  );
  if (!target) return;
  e.preventDefault();
  link.closest("dialog")?.close();
  if (location.hash !== link.hash) {
    history.replaceState(
      { ...history.state, selfReaderY: scrollY },
      "",
      location.href,
    );
    history.pushState({ selfReaderY: null }, "", link.hash);
  }
  target.focus({ preventScroll: true });
  target.scrollIntoView({ behavior: "instant" });
}
export function ChapterSteps({
  chapters,
  index,
}: {
  chapters: Chapter[];
  index: number;
}) {
  if (chapters.length < 2) return null;
  return (
    <nav
      className={styles.steps}
      aria-label={`Соседние главы: ${chapters[index].title}`}
      onClick={navigate}
    >
      {[-1, 1].map((delta) => {
        const target = chapters[index + delta];
        return target ? (
          <a
            key={target.id}
            href={`#self-section-${encodeURIComponent(target.id)}`}
          >
            <span aria-hidden="true">
              {delta < 0 ? "← Предыдущая" : "Следующая →"}
            </span>
            {target.title}
          </a>
        ) : null;
      })}
    </nav>
  );
}
export type { Place } from "@/lib/astrotype-v2/reading-place";
export function Resume({
  edition,
  chapters,
}: {
  edition: string;
  chapters: Chapter[];
}) {
  const owner = useAuthStore((state) => state.user?.id);
  const { profileId } = useParams<{ profileId: string }>();
  const [saved, dismiss] = useState(() =>
    owner && typeof window !== "undefined" && !location.hash
      ? readingPlace(owner, profileId, edition).load()
      : undefined,
  );

  useEffect(() => {
    if (!owner) return;
    const store = readingPlace(owner, profileId, edition);
    let frame = 0;
    let previous = "";
    function save() {
      frame = 0;
      if (
        !useAuthStore.getState().user ||
        useAuthStore.getState().user?.id !== owner
      )
        return;
      const place = visiblePlace();
      if (!place) return;
      const id = JSON.stringify(place);
      if (previous === id) return;
      previous = id;
      store.save(place);
    }
    function scroll() {
      if (!frame) frame = requestAnimationFrame(save);
    }
    window.addEventListener("scroll", scroll, { passive: true });
    return () => {
      window.removeEventListener("scroll", scroll);
      cancelAnimationFrame(frame);
    };
  }, [owner, profileId, edition]);
  const chapter = chapters.find((c) => c.id === saved?.key);
  if (!saved || !chapter) return null;
  return (
    <button
      type="button"
      className="min-h-11 rounded-xl border border-border-default px-4 py-2 text-left text-text-primary"
      onClick={() => {
        dismiss(undefined);
        requestAnimationFrame(() => readFrom(saved));
      }}
    >
      Продолжить · {chapter.title}
    </button>
  );
}
function visiblePlace() {
  const edge =
    document.querySelector<HTMLElement>("[data-self-toolbar]")?.offsetHeight ??
    0;
  for (const article of document.querySelectorAll<HTMLElement>(
    "[data-v2-section-id]",
  )) {
    const box = article.getBoundingClientRect();
    if (box.bottom <= edge || box.top >= innerHeight) continue;
    const paragraph = Array.from(article.querySelectorAll("p")).findIndex(
      (p) => {
        const rect = p.getBoundingClientRect();
        return rect.bottom > edge && rect.top < innerHeight;
      },
    );
    if (paragraph !== -1)
      return { key: article.dataset.v2SectionId!, paragraph };
  }
}
export function readFrom(place: Place) {
  const article = document.getElementById(`self-section-${place.key}`);
  if (!article) return;
  const el = article.querySelectorAll("p")[place.paragraph] ?? article;
  el.tabIndex = -1;
  const hash = `#${encodeURIComponent(article.id)}`;
  if (location.hash !== hash)
    history.pushState({ selfReaderY: null }, "", hash);
  el.focus({ preventScroll: true });
  el.scrollIntoView({
    block: el === article ? "start" : "center",
    behavior: "instant",
  });
}
export function SelfContents({
  chapters,
  onLeave,
  reportId,
  product = "self",
}: {
  chapters: Chapter[];
  product?: "career" | "self";
  onLeave?: (place: Place) => void;
  reportId?: string;
}) {
  const career = product === "career";
  const prefix = career ? "career-block-" : "self-section-";
  const observation =
    reportId && (chapters.length || product === "career")
      ? { product, reportId }
      : undefined;
  useReportOpened(observation);
  const [active, setActive] = useState(0);
  const sheet = useRef<HTMLDialogElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  function show() {
    const dialog = sheet.current;
    if (!dialog) return;
    dialog.showModal();
    const link = dialog.querySelector<HTMLElement>('[aria-current="location"]');
    const list = link?.closest("nav");
    if (link && list)
      list.scrollTop +=
        link.getBoundingClientRect().top -
        list.getBoundingClientRect().top -
        (list.clientHeight - link.offsetHeight) / 2;
  }
  useEffect(() => {
    const button = trigger.current;
    if (!button) return;
    const resize = new ResizeObserver(() => {
      if (!button.clientWidth && sheet.current?.open) {
        sheet.current.close();
        rail.current
          ?.querySelector<HTMLElement>('[aria-current="location"]')
          ?.focus({ preventScroll: true });
      }
    });
    resize.observe(button);
    return () => resize.disconnect();
  }, [chapters.length]);
  const rail = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!chapters.length) return;
    const headings = chapters.map(({ id }) =>
      career
        ? document.getElementById(`career-block-${id}`)
        : document.getElementById(`self-section-${id}`)?.querySelector("h2"),
    );
    let frame = 0;
    function measure() {
      frame = 0;
      const top = (trigger.current?.parentElement?.offsetHeight ?? 0) + 32;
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
  }, [chapters, career]);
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
  const initialized = useRef(false);
  const ready = chapters.length > 0;
  useEffect(() => {
    if (!ready) return;
    function target() {
      return [
        ...document.querySelectorAll<HTMLElement>(
          career
            ? "[id^=career-block-]"
            : "[data-v2-section-id],#self-calculation",
        ),
      ].find((el) => `#${encodeURIComponent(el.id)}` === location.hash);
    }
    function restore() {
      const el = target();
      const y = history.state?.selfReaderY;
      if (!el && !Number.isFinite(y)) return;
      const url = location.href;
      requestAnimationFrame(() => {
        if (!rail.current || location.href !== url) return;
        el?.focus({ preventScroll: true });
        if (Number.isFinite(y))
          window.scrollTo({ top: y, behavior: "instant" });
        else el?.scrollIntoView();
      });
    }
    if (!initialized.current) {
      initialized.current = true;
      const el = target();
      el?.focus({ preventScroll: true });
      el?.scrollIntoView();
    }
    window.addEventListener("hashchange", restore);
    return () => window.removeEventListener("hashchange", restore);
  }, [ready, career]);
  if (!chapters.length) return null;
  function remember(e: React.MouseEvent) {
    if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    const place = visiblePlace();
    if (place) onLeave?.(place);
  }
  const list = (
    <nav className={styles.list} aria-label="Разделы отчёта" onClick={navigate}>
      {chapters.map(({ id, title }, i) => (
        <div key={id}>
          {topics[id] !== topics[chapters[i - 1]?.id] && (
            <strong>{topics[id]}</strong>
          )}
          <a
            aria-current={active === i ? "location" : undefined}
            className={
              chapters[i].subheading
                ? "ml-5 text-sm text-text-secondary"
                : undefined
            }
            data-number={career ? undefined : i + 1}
            href={`#${prefix}${encodeURIComponent(id)}`}
            onClick={(e) => {
              if (observation && e.nativeEvent.isTrusted)
                recordReportTocClick(observation);
            }}
          >
            {title}
          </a>
        </div>
      ))}
      {!career && (
        <a href="#self-calculation" onClick={remember}>
          Карта и расчёты
        </a>
      )}
    </nav>
  );
  return (
    <>
      <div ref={rail} className={styles.rail}>
        {list}
      </div>
      <div data-self-toolbar className={styles.compact}>
        <button
          ref={trigger}
          type="button"
          aria-haspopup="dialog"
          onClick={show}
        >
          {career ? (
            "Содержание отчёта"
          ) : (
            <>
              Главы · {active + 1}/{chapters.length}
            </>
          )}
        </button>
        {!career && (
          <a
            href="#self-calculation"
            onClick={(e) => {
              remember(e);
              navigate(e);
            }}
          >
            Карта и расчёты
          </a>
        )}
        <dialog
          className={styles.sheet}
          aria-label="Содержание отчёта"
          ref={sheet}
          onClick={(event) => {
            const el = event.currentTarget;
            if (
              event.target === el &&
              event.clientY < el.getBoundingClientRect().top
            )
              el.close();
          }}
        >
          <header>
            <strong>Содержание отчёта</strong>
            <button type="button" onClick={() => sheet.current?.close()}>
              Закрыть
            </button>
          </header>
          {list}
        </dialog>
      </div>
    </>
  );
}
