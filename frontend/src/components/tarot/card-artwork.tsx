"use client";

import { Maximize2, X } from "lucide-react";
import Image from "next/image";
import { useEffect, useRef, useState } from "react";

export function CardArtwork({
  id,
  name,
  reversed,
  size = "full",
}: {
  id: string;
  name: string;
  reversed: boolean;
  size?: "full" | "daily" | "thumbnail";
}) {
  const [unavailable, setUnavailable] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [detailError, setDetailError] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (expanded) closeButton.current?.focus();
  }, [expanded]);
  if (
    unavailable ||
    !/^(?:M(?:0\d|1\d|2[01])|[CKSW](?:0[1-9]|1[0-4]))$/.test(id)
  )
    return null;

  const width = {
    full: "mx-auto mb-2 w-full max-w-60",
    daily: "w-full max-w-44",
    thumbnail: "w-11 shrink-0",
  }[size];
  const artwork = {
    src: `/tarot/deck-v1/${id}.webp`,
    width: 640,
    height: 1024,
    unoptimized: true,
    referrerPolicy: "no-referrer" as const,
  };
  const rotation = reversed ? "rotate-180" : "";
  return (
    <>
      <button
        type="button"
        ref={trigger}
        aria-label={`Увеличить карту: ${name}`}
        aria-haspopup="dialog"
        className={`${width} group relative block cursor-zoom-in rounded-md text-start focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-accent-gold`}
        onClick={() => {
          const node = dialog.current;
          if (!node || node.open) return;
          node.showModal();
          setDetailError(false);
          setExpanded(true);
        }}
      >
        <Image
          {...artwork}
          alt=""
          loading={size === "thumbnail" ? "lazy" : "eager"}
          className={`block h-auto w-full rounded-md border border-current/10 object-contain ${rotation}`}
          onError={() => setUnavailable(true)}
        />
        <span
          aria-hidden="true"
          className={`absolute grid place-items-center rounded-full bg-black/75 text-white group-hover:bg-black ${size === "thumbnail" ? "right-0.5 bottom-0.5 size-5" : "right-2 bottom-2 size-8"}`}
        >
          <Maximize2 className={size === "thumbnail" ? "size-3" : "size-4"} />
        </span>
      </button>
      <dialog
        ref={dialog}
        aria-label={name}
        className="fixed inset-0 m-0 h-dvh max-h-none w-full max-w-none overflow-auto overscroll-contain bg-transparent p-3 text-white backdrop:bg-neutral-950/90 open:grid open:place-items-center sm:p-4"
        onClick={(event) => {
          if (event.target === event.currentTarget) dialog.current?.close();
        }}
        onClose={() => {
          setExpanded(false);
          trigger.current?.focus({ preventScroll: true });
        }}
      >
        {expanded && (
          <figure className="m-0 grid max-w-full justify-items-center gap-3">
            <figcaption className="flex w-full min-w-0 items-center justify-between gap-3">
              <div className="min-w-0 [overflow-wrap:anywhere]">
                <h2 className="font-[family-name:var(--font-cormorant)] text-2xl leading-tight font-semibold sm:text-3xl">
                  {name}
                </h2>
                <p className="text-sm text-neutral-300">
                  {reversed ? "Перевёрнутая" : "Прямая"}
                </p>
              </div>
              <button
                type="button"
                ref={closeButton}
                aria-label="Закрыть"
                className="grid size-11 shrink-0 place-items-center rounded-full border border-white/25 bg-neutral-900 hover:bg-neutral-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent-gold"
                onClick={() => dialog.current?.close()}
              >
                <X aria-hidden="true" className="size-5" />
              </button>
            </figcaption>
            {detailError ? (
              <p role="status">Не удалось загрузить изображение.</p>
            ) : (
              <Image
                {...artwork}
                alt=""
                className={`block h-auto max-h-[min(1024px,calc(100dvh-7rem))] w-auto max-w-full rounded-lg object-contain ${rotation}`}
                onError={() => setDetailError(true)}
              />
            )}
          </figure>
        )}
      </dialog>
    </>
  );
}
