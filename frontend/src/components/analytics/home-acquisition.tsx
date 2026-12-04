"use client";

import { useEffect, useRef, useState } from "react";
import { usePathname } from "next/navigation";

const enabled = process.env.NEXT_PUBLIC_HOME_ACQUISITION_ENABLED === "true";
const key = "astrotype.home-acquisition.v1";
type Consent = "granted" | "revoking" | null;

function consent(): Consent {
  try {
    const value = localStorage.getItem(key);
    return value === "granted" || value === "revoking" ? value : null;
  } catch {
    return null;
  }
}

function record(value: Consent) {
  if (value) localStorage.setItem(key, value);
  else localStorage.removeItem(key);
}

function cleanHome() {
  return (
    location.pathname === "/" &&
    !location.search &&
    !location.hash &&
    document.visibilityState === "visible"
  );
}

async function send(action: "grant" | "observe" | "revoke") {
  return fetch("/api/v1/analytics/acquisition", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Analytics-Request": "1" },
    body: JSON.stringify({ action }),
    credentials: "same-origin",
    cache: "no-store",
    referrerPolicy: "no-referrer",
    redirect: "error",
    signal: AbortSignal.timeout(5000),
  });
}

export function HomeAcquisition() {
  const pathname = usePathname();
  const [value, setValue] = useState<Consent>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const sent = useRef(false);
  useEffect(() => {
    function update() {
      const current = consent();
      setValue(current);
      if (
        !enabled ||
        sent.current ||
        pathname !== "/" ||
        current !== "granted" ||
        !cleanHome()
      )
        return;
      sent.current = true;
      void send("observe")
        .then((response) => {
          if (response.status === 404)
            setNotice(
              "Срок разрешения истёк или сбор выключен. Можно отозвать разрешение и дать его заново.",
            );
        })
        .catch(() => undefined);
    }
    update();
    window.addEventListener("storage", update);
    document.addEventListener("visibilitychange", update);
    return () => {
      window.removeEventListener("storage", update);
      document.removeEventListener("visibilitychange", update);
    };
  }, [pathname]);

  async function change(action: "grant" | "revoke") {
    if (busy) return;
    setBusy(true);
    setNotice("");
    try {
      if (!navigator.locks) throw new Error("Browser locking unavailable");
      await navigator.locks.request(key, async () => {
        if (action === "grant") {
          if (!enabled || consent() !== null || !cleanHome()) return;
          // Persist pending cleanup before making a request that could set a cookie.
          record("revoking");
          setValue("revoking");
          if (!(await send("grant")).ok) throw new Error("Grant unavailable");
          record("granted");
          setValue("granted");
          if (cleanHome()) {
            sent.current = true;
            const observation = await send("observe");
            if (!observation.ok)
              setNotice("Разрешение сохранено, но посещение не подтверждено.");
          }
        } else {
          record("revoking");
          setValue("revoking");
          if (!(await send("revoke")).ok)
            throw new Error("Revocation unavailable");
          record(null);
          setValue(null);
        }
      });
    } catch {
      setNotice(
        "Не удалось подтвердить действие. Проверьте подключение и повторите.",
      );
    } finally {
      setBusy(false);
    }
  }

  if (pathname !== "/" || (!enabled && !value)) return null;
  return (
    <section
      aria-label="Подсчёт посещений"
      className="mt-3 text-sm text-text-secondary"
    >
      <p>
        По вашему разрешению мы считаем посещения главной. Случайный номер
        браузера действует до 30 дней и не связывается с аккаунтом.
      </p>
      <button
        className="mt-2 underline underline-offset-4"
        type="button"
        disabled={busy}
        onClick={() => void change(value ? "revoke" : "grant")}
      >
        {value === "revoking"
          ? "Повторить отзыв разрешения"
          : value
            ? "Отозвать разрешение"
            : "Разрешить подсчёт посещений"}
      </button>
      {notice && <p role="status">{notice}</p>}
    </section>
  );
}
