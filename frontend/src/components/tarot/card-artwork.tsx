"use client";

import Image from "next/image";
import { useState } from "react";

export function CardArtwork({
  id,
  reversed,
  size = "full",
}: {
  id: string;
  reversed: boolean;
  size?: "full" | "daily" | "thumbnail";
}) {
  const [unavailable, setUnavailable] = useState(false);
  if (
    unavailable ||
    !/^(?:M(?:0\d|1\d|2[01])|[CKSW](?:0[1-9]|1[0-4]))$/.test(id)
  )
    return null;

  const width = {
    full: "mx-auto mb-2 w-full max-w-[13rem]",
    daily: "w-full max-w-36",
    thumbnail: "w-9 sm:w-11",
  }[size];
  return (
    <Image
      src={`/tarot/deck-v1/${id}.webp`}
      alt=""
      width={640}
      height={1024}
      unoptimized
      referrerPolicy="no-referrer"
      loading={size === "thumbnail" ? "lazy" : "eager"}
      className={`${width} block h-auto rounded-md border border-current/10 object-contain ${reversed ? "rotate-180" : ""}`}
      onError={() => setUnavailable(true)}
    />
  );
}
