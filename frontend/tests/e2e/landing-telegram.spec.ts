import { expect, test } from "@playwright/test";

test("landing links to the author's Telegram channel only on activation", async ({
  page,
  context,
}) => {
  const channel = "https://t.me/bezpolisa";
  let requests = 0;
  await context.route("https://t.me/**", async (route) => {
    requests++;
    await route.fulfill({ status: 200, body: "Telegram test destination" });
  });

  await page.goto("/");
  const link = page.getByRole("link", { name: "Канал автора в Telegram" });
  await expect(
    page
      .locator("footer")
      .getByRole("link", { name: "Канал автора в Telegram" }),
  ).toHaveCount(1);
  await expect(link).toHaveCount(1);
  await expect(link).toBeVisible();
  await expect(link).toHaveAttribute("href", channel);
  await expect(link).toHaveAttribute("rel", "noopener noreferrer");
  expect(requests).toBe(0);

  await link.focus();
  await expect(link).toBeFocused();
  const [popup] = await Promise.all([
    page.waitForEvent("popup"),
    link.press("Enter"),
  ]);
  await expect(popup).toHaveURL(channel);
  expect(requests).toBe(1);
});
