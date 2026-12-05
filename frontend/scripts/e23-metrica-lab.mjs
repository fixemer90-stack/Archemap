// Local-only S05 lab. Not imported by the application or its build.
import { createServer } from "node:http";
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const client = readFileSync(
  new URL("./e23-metrica-lab-client.js", import.meta.url),
);
const sdk = "https://mc.yandex.ru";

export function createLab(counter = null) {
  if (
    counter !== null &&
    (!/^[1-9][0-9]{0,15}$/.test(counter) ||
      !Number.isSafeInteger(Number(counter)) ||
      counter === "114705818")
  )
    throw new Error("Use an approved test counter, not the production counter");
  return createServer((req, res) => {
    res.setHeader("Cache-Control", "no-store");
    res.setHeader("Referrer-Policy", "no-referrer");
    res.setHeader("X-Robots-Tag", "noindex, nofollow");
    res.setHeader("X-Content-Type-Options", "nosniff");
    res.setHeader(
      "Content-Security-Policy",
      `default-src 'none'; script-src 'self' ${sdk}; connect-src ${sdk}; img-src ${sdk}; frame-ancestors 'none'; base-uri 'none'; form-action 'none'`,
    );
    if (
      req.method !== "GET" ||
      req.headers.host !== `127.0.0.1:${res.socket.localPort}`
    ) {
      res.writeHead(404).end();
      return;
    }
    if (req.url === "/lab.js") {
      res
        .writeHead(200, { "Content-Type": "text/javascript; charset=utf-8" })
        .end(client);
      return;
    }
    if (req.url !== "/" && !req.url?.startsWith("/?")) {
      res.writeHead(404).end();
      return;
    }
    res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" })
      .end(`<!doctype html>
<html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Стенд E23</title><body data-counter="${counter ?? ""}"><main><h1>Стенд E23</h1>
<p>Только синтетическая проверка. Не вводите личные данные.</p>
<button id="allow" type="button">Разрешить тестовую Метрику</button>
<button id="revoke" type="button">Отозвать согласие</button><output id="state" aria-live="polite"></output>
</main><script src="/lab.js" defer></script></body></html>`);
  });
}

if (
  process.argv[1] &&
  pathToFileURL(process.argv[1]).href === import.meta.url
) {
  // Without an explicit lab counter the page remains off.
  const server = createLab(process.env.E23_LAB_TEST_COUNTER ?? null);
  server.listen(0, "127.0.0.1", () =>
    console.log(`http://127.0.0.1:${server.address().port}/`),
  );
}
