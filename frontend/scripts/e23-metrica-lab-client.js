(() => {
  const canonical = `${location.origin}/`;
  const id = Number(document.body.dataset.counter);
  const output = document.querySelector("#state");
  const eligible = () =>
    Number.isSafeInteger(id) &&
    id > 0 &&
    location.href === canonical &&
    performance.getEntriesByType("navigation")[0]?.name === canonical &&
    !document.referrer;
  let phase = "off";
  let generation = 0;
  let script;
  function setPhase(next) {
    phase = next;
    output.textContent = next;
  }
  function stop() {
    generation++;
    const active = phase === "active";
    script?.remove();
    script = undefined;
    setPhase("off");
    if (active) window.ym(id, "destruct");
  }
  document.querySelector("#revoke").addEventListener("click", stop);
  addEventListener("pagehide", stop);
  addEventListener("pageshow", (event) => {
    if (event.persisted) stop();
  });
  document.querySelector("#allow").addEventListener("click", () => {
    if (!eligible() || phase !== "off") return;
    const attempt = ++generation;
    setPhase("loading");
    if (!window.ym) {
      window.ym = (...args) => {
        (window.ym.a ??= []).push(args);
      };
      window.ym.l = Date.now();
    }
    script = document.createElement("script");
    script.src = "https://mc.yandex.ru/metrika/tag.js";
    script.referrerPolicy = "no-referrer";
    script.onload = () => {
      if (attempt !== generation || !eligible()) return;
      setPhase("active");
      window.ym(id, "init", {
        defer: true,
        clickmap: false,
        trackLinks: false,
        accurateTrackBounce: false,
        webvisor: false,
        ecommerce: false,
        disableYtm: true,
      });
      window.ym(id, "hit", canonical, { title: "E23 lab", referer: "" });
    };
    script.onerror = () => {
      if (attempt === generation) stop();
    };
    document.head.append(script);
  });
  setPhase("off");
})();
