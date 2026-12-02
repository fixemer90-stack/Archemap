"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import styles from "@/components/report/reader-layout.module.css";

export function V2TableScroller({
  label,
  className,
  children,
}: {
  label: string;
  className?: string;
  children: ReactNode;
}) {
  const scroller = useRef<HTMLDivElement>(null);
  const [scrollable, setScrollable] = useState(false);

  useEffect(() => {
    const area = scroller.current;
    if (!area) return;
    const update = () => setScrollable(area.scrollWidth > area.clientWidth);
    const observer = new ResizeObserver(update);
    observer.observe(area);
    const table = area.querySelector("table");
    if (table) observer.observe(table);
    update();
    return () => observer.disconnect();
  }, []);

  return (
    <div className="min-w-0">
      {scrollable && (
        <p className={styles.tableHint}>Прокрутите таблицу по горизонтали.</p>
      )}
      <div
        ref={scroller}
        className={`${styles.scroller} ${className ?? ""}`}
        tabIndex={scrollable ? 0 : undefined}
        role="region"
        aria-label={label}
      >
        {children}
      </div>
    </div>
  );
}
