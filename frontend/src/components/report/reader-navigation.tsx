import styles from "./reader-layout.module.css";

export function ReaderContents({
  sections,
}: {
  sections: ReadonlyArray<{ id: string; title: string }>;
}) {
  if (!sections.length) return null;

  return (
    <details className={styles.contents}>
      <summary className={styles.summary}>Содержание отчёта</summary>
      <nav aria-label="Разделы отчёта">
        {sections.map((section) => (
          <a key={section.id} href={`#${encodeURIComponent(section.id)}`}>
            {section.title}
          </a>
        ))}
      </nav>
    </details>
  );
}
