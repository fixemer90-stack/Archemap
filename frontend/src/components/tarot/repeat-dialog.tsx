"use client";

import Link from "next/link";
import { useEffect, useRef } from "react";
import { tarotReadingHref } from "@/lib/tarot";
import { control, panel } from "./journal-ui";

export function RepeatDialog({
  previousId,
  cancel,
  confirm,
}: {
  previousId: string;
  cancel: () => void;
  confirm: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const node = dialog.current;
    node?.showModal();
    return () => node?.close();
  }, []);
  return (
    <dialog
      ref={dialog}
      aria-labelledby="tarot-repeat-title"
      className={`${panel} m-auto w-[min(34rem,calc(100%-2rem))] bg-surface text-text-primary backdrop:bg-black/65`}
      onCancel={(event) => {
        event.preventDefault();
        cancel();
      }}
    >
      <div className="grid gap-4">
        <h2 id="tarot-repeat-title" className="text-xl font-semibold">
          Вы уже задавали этот вопрос
        </h2>
        <p className="text-text-muted">
          Можно вернуться к предыдущему раскладу или сделать новый, если дневной
          лимит ещё не исчерпан.
        </p>
        <div className="flex flex-wrap gap-2">
          <Link
            autoFocus
            className={control}
            prefetch={false}
            href={tarotReadingHref(previousId)}
          >
            Открыть предыдущий расклад
          </Link>
          <button type="button" className={control} onClick={confirm}>
            Всё равно сделать новый
          </button>
          <button type="button" className={control} onClick={cancel}>
            Вернуться к вопросу
          </button>
        </div>
      </div>
    </dialog>
  );
}
