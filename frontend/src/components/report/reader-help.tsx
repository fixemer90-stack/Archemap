"use client";

import {
  createContext,
  useContext,
  useId,
  useState,
  type ReactNode,
} from "react";
import styles from "./reader-layout.module.css";

type HelpContent = {
  title: string;
  body: ReactNode;
  trigger: HTMLButtonElement;
};

const ShowHelp = createContext<((help: HelpContent) => void) | null>(null);

export function ReaderHelpProvider({ children }: { children: ReactNode }) {
  const id = useId();
  const [help, setHelp] = useState<HelpContent | null>(null);

  return (
    <ShowHelp.Provider value={setHelp}>
      {children}
      {help && (
        <dialog
          className={styles.helpDialog}
          aria-labelledby={id}
          ref={(dialog) => {
            if (dialog && !dialog.open) dialog.showModal();
          }}
          onClose={() => {
            setHelp(null);
            help.trigger.focus({ preventScroll: true });
          }}
        >
          <div className={styles.helpHeader}>
            <strong id={id}>{help.title}</strong>
            <form method="dialog">
              <button type="submit" className={styles.helpClose}>
                Закрыть
              </button>
            </form>
          </div>
          <div className={styles.helpBody}>{help.body}</div>
        </dialog>
      )}
    </ShowHelp.Provider>
  );
}

export function ReaderHelp({
  term,
  label = term,
  title = term,
  kind,
  children,
}: {
  term: string;
  label?: string;
  title?: string;
  kind: "self" | "career";
  children: ReactNode;
}) {
  const showHelp = useContext(ShowHelp);
  return (
    <button
      type="button"
      className={styles.helpTrigger}
      aria-label={`Пояснить термин: ${term}`}
      aria-haspopup="dialog"
      data-glossary-term={kind === "self" ? term : undefined}
      data-career-term={kind === "career" ? term : undefined}
      onClick={(event) =>
        showHelp?.({ title, body: children, trigger: event.currentTarget })
      }
    >
      {label}
    </button>
  );
}
