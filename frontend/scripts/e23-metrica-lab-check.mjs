import assert from "node:assert/strict";
import { once } from "node:events";
import { chromium } from "@playwright/test";
import { createLab } from "./e23-metrica-lab.mjs";

const sdk = "https://mc.yandex.ru/metrika/tag.js";
assert.throws(() => createLab("114705818"));
const enabled = createLab("123");
const disabled = createLab();
const browser = await chromium.launch();
const deadline = setTimeout(() => {
  void browser.close();
}, 20_000);
try {
  const origins = await Promise.all(
    [enabled, disabled].map(async (s) => {
      s.listen(0, "127.0.0.1");
      await once(s, "listening");
      return `http://127.0.0.1:${s.address().port}/`;
    }),
  );
  const [origin, off] = origins;
  const context = await browser.newContext();
  const attempted = [];
  const leaked = [];
  let entered;
  let unblock;
  let pending;
  const ready = () =>
    new Promise((resolve) => {
      entered = resolve;
    });
  await context.route("**/*", async (route) => {
    const req = route.request();
    if (origins.some((base) => req.url().startsWith(base)))
      return route.continue();
    attempted.push(req.url());
    if (
      /SYNTHETIC_PRIVATE/.test(
        req.url() + JSON.stringify(req.headers()) + req.postData(),
      )
    )
      leaked.push(req.url());
    if (req.url() !== sdk) return route.abort();
    entered?.();
    await pending;
    return route
      .fulfill({
        contentType: "application/javascript",
        body: `
      window.calls = [];
      window.ym = (...args) => window.calls.push(args);
    `,
      })
      .catch(() => {});
  });
  const page = await context.newPage();
  let response = await page.goto(off);
  assert.equal(response.headers()["referrer-policy"], "no-referrer");
  assert.match(
    response.headers()["content-security-policy"],
    /form-action 'none'/,
  );
  assert.equal(
    (await context.request.get(off + "api/v1/users/me")).status(),
    404,
  );
  await page.click("#allow");
  assert.equal(await page.textContent("#state"), "off");
  assert.deepEqual(attempted, []);
  await page.evaluate(() => {
    localStorage.setItem("auth", "SYNTHETIC_PRIVATE");
  });
  await page.goto(origin);
  assert.equal(await page.evaluate(() => localStorage.getItem("auth")), null);
  assert.deepEqual(attempted, []);
  await page.goto(origin + "?q=SYNTHETIC_PRIVATE#SYNTHETIC_PRIVATE");
  await page.evaluate(() => history.replaceState(null, "", "/"));
  await page.click("#allow");
  assert.equal(await page.textContent("#state"), "off");
  assert.deepEqual(attempted, []);
  await page.goto(origin);
  pending = new Promise((resolve) => {
    unblock = resolve;
  });
  const waiting = ready();
  await page.click("#allow");
  await waiting;
  assert.equal(await page.textContent("#state"), "loading");
  await page.click("#revoke");
  unblock();
  pending = undefined;
  // Wait for the browser to process the intercepted SDK; stale onload cannot initialize it.
  await page.waitForFunction(() => Array.isArray(window.calls));
  assert.deepEqual(await page.evaluate(() => window.calls), []);
  await page.click("#allow");
  await page.waitForFunction(
    () => document.querySelector("#state").textContent === "active",
  );
  assert.deepEqual(await page.evaluate(() => window.calls.map((c) => c[1])), [
    "init",
    "hit",
  ]);
  assert.equal(await page.evaluate(() => window.calls[1][2]), origin);
  await page.click("#allow");
  await page.click("#revoke");
  assert.deepEqual(await page.evaluate(() => window.calls.map((c) => c[1])), [
    "init",
    "hit",
    "destruct",
  ]);
  assert.deepEqual(attempted, [sdk, sdk]);
  assert.deepEqual(leaked, []);
  await context.close();
  console.log(
    "PASS: loopback isolation, default-off, dirty URL, delayed revoke, opt-in and destruct (intercepted SDK)",
  );
} finally {
  clearTimeout(deadline);
  await browser.close();
  enabled.close();
  disabled.close();
}
