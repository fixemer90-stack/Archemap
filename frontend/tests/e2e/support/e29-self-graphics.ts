import type { Page } from "@playwright/test";
import { mockThemeMatrixApi, setStoredTheme } from "./mock-theme";

const sections = [
  ["core", "Ядро вашей личности"],
  // A saved order distinct from the current registry must survive reading.
  ["perception", "Как вы воспринимаете мир и мыслите"],
  ["impression", "Каким вас видят и какой вы внутри"],
  ["emotions", "Ваши эмоции и переживания"],
  ["desires", "Чего вы на самом деле хотите"],
  ["action", "Как вы принимаете решения и действуете"],
  ["closeness", "Близость, доверие и уязвимость"],
  ["conflict", "Ваши внутренние противоречия"],
  ["blindspots", "Что вы можете не замечать в себе"],
  ["potential", "Ваши сильные стороны и нереализованный потенциал"],
].map(([key, title]) => ({
  key,
  title,
  body: `${title}. Пример из повседневной жизни.`,
}));

// Synthetic saved SelfPacket projection, not the legacy infographic DTO.
const planets = [
  ["Jupiter", "Sagittarius", 8, 9],
  ["Mars", "Leo", 13.5, 5],
  ["Mercury", "Aries", 19, 1],
  ["Moon", "Cancer", 11.5, 4],
  ["Neptune", "Capricorn", 20, 10],
  ["Pluto", "Scorpio", 24, 8],
  ["Saturn", "Pisces", 22, 12],
  ["Sun", "Aries", 12.5, 1],
  ["Uranus", "Capricorn", 26, 10],
  ["Venus", "Gemini", 7, 3],
] as const;

function packet(uncertain: boolean) {
  const facts: Record<string, unknown>[] = [];
  const limitations: { body: string; unavailable: string }[] = [];
  function placement(
    body: string,
    property: string,
    value: string | number | boolean,
    unavailable = false,
  ) {
    if (unavailable) limitations.push({ body, unavailable: property });
    else facts.push({ body, property, value });
  }
  for (const [body, sign, degree, house] of planets) {
    placement(body, "sign", sign);
    placement(body, "sign_degree", degree, uncertain);
    placement(body, "house", house, uncertain);
    placement(
      body,
      "retrograde",
      body === "Mercury",
      uncertain && body === "Mercury",
    );
  }
  placement("Ascendant", "sign", "Aries", uncertain);
  placement("Ascendant", "sign_degree", 3.25, uncertain);
  placement("MC", "sign", "Capricorn", uncertain);
  placement("MC", "sign_degree", 5.75, uncertain);
  // No precomputed shares. Nine admitted aspects exceed the eight-edge display cap.
  const links = [
    ["Mars", "Sun", "trine", 1, 7],
    ["Moon", "Sun", "square", 1, 7],
    ["Mercury", "Neptune", "square", 1, 7],
    ["Jupiter", "Venus", "opposition", 1, 8],
    ["Neptune", "Pluto", "sextile", 4, 6],
    ["Pluto", "Saturn", "trine", 2, 7],
    ["Neptune", "Saturn", "sextile", 2, 6],
    ["Jupiter", "Sun", "trine", 4.5, 7],
    ["Jupiter", "Mars", "trine", 5.5, 7],
  ] as const;
  for (const [a, b, aspect, orb, limit] of uncertain
    ? links.slice(0, 1)
    : links) {
    facts.push({ participants: [a, b], aspect, orb, limit, applying: null });
  }
  return { facts, limitations };
}

export async function openSavedSelf(
  page: Page,
  theme: "light" | "dark",
  uncertain = false,
  extras = false,
  document?: Record<string, unknown>,
) {
  const generation_id = "00000000-0000-4000-8000-000000000015";
  const report_id = "00000000-0000-4000-8000-000000000029";
  const root = "/api/v1/astrotype-v2/reports";
  const progress = {
    generation_id,
    report_id,
    status: "complete",
    narrative_version: "self_v3",
    ready_segments: sections.length,
    total_segments: sections.length,
    failed_segments: 0,
    can_retry: false,
    error_code: null,
  };
  const report = {
    id: report_id,
    version: 2,
    status: progress.status,
    narrative_version: progress.narrative_version,
    missing_sections: [],
    deterministic_payload: (() => {
      const saved = packet(uncertain);
      if (extras)
        saved.facts.push(
          { body: "Sun", property: "longitude", value: 12.543216 },
          {
            participants: ["Venus", "Moon"],
            aspect: "square",
            orb: 0.123456,
            applying: false,
          },
          {
            category: "element",
            group: "fire",
            share: 0.4,
            members: ["Sun", "Mercury", "Mars", "Jupiter"],
          },
        );
      return saved;
    })(),
    narrative_payload: document ?? { sections },
  };
  await mockThemeMatrixApi(page);
  await setStoredTheme(page, theme);
  // Resume a completed job: the ordinary profile entry otherwise POSTs for admission.
  await page.addInitScript(
    (id) => sessionStorage.setItem("self:pending:user-1:profile-1", id),
    generation_id,
  );
  const unexpected: string[] = [];
  await page.route("**/*", (route) => {
    const request = route.request();
    const { hostname, pathname } = new URL(request.url());
    if (!["localhost", "127.0.0.1", "[::1]"].includes(hostname))
      return route.abort();
    if (
      request.method() === "GET" &&
      pathname === `${root}/generations/${generation_id}`
    )
      return route.fulfill({
        json: {
          ...progress,
          contract_version: "astrotype_v2_generation_status_v1",
          profile_id: "profile-1",
          sections: [],
          diagnostics: {},
        },
      });
    if (request.method() === "GET" && pathname === `${root}/${report_id}`)
      return route.fulfill({ json: { report, progress } });
    if (
      pathname.startsWith("/api/v1/astrotype-v2/") ||
      pathname.startsWith("/api/v1/reports")
    ) {
      unexpected.push(`${request.method()} ${pathname}`);
      return route.abort();
    }
    return route.fallback();
  });
  await page.goto("/report/v2/profile-1");
  return unexpected;
}
