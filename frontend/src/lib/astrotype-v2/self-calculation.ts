// Only the saved edition is available here. Never reconstruct a missing position
// from another coordinate, the current profile or a midpoint of a time interval.
type Row = Record<string, unknown>;
const planets = [
  "Sun",
  "Moon",
  "Mercury",
  "Venus",
  "Mars",
  "Jupiter",
  "Saturn",
  "Uranus",
  "Neptune",
  "Pluto",
];
const points = [...planets, "North Node", "Lilith", "Chiron"];
const bodies = new Set([...points, "Ascendant", "MC"]);
const aspects = new Set([
  "conjunction",
  "sextile",
  "square",
  "trine",
  "quincunx",
  "opposition",
]);
const zodiac = new Map([
  ["Aries", "Mars"],
  ["Taurus", "Venus"],
  ["Gemini", "Mercury"],
  ["Cancer", "Moon"],
  ["Leo", "Sun"],
  ["Virgo", "Mercury"],
  ["Libra", "Venus"],
  ["Scorpio", "Mars"],
  ["Sagittarius", "Jupiter"],
  ["Capricorn", "Saturn"],
  ["Aquarius", "Saturn"],
  ["Pisces", "Jupiter"],
]);
const signs = [...zodiac.keys()];

function houseGroups(houses: number[]) {
  const count = (...group: number[]) =>
    houses.filter((h) => group.includes(h)).length;
  return {
    house_mode: {
      angular: count(1, 4, 7, 10),
      succedent: count(2, 5, 8, 11),
      cadent: count(3, 6, 9, 12),
    },
    hemispheres: {
      upper: count(7, 8, 9, 10, 11, 12),
      lower: count(1, 2, 3, 4, 5, 6),
      eastern: count(10, 11, 12, 1, 2, 3),
      western: count(4, 5, 6, 7, 8, 9),
    },
    quadrants: {
      q1: count(1, 2, 3),
      q2: count(4, 5, 6),
      q3: count(7, 8, 9),
      q4: count(10, 11, 12),
    },
  };
}

export function availableFacts(facts: Row[], limits: Row[]) {
  const blocked = new Set(limits.map((x) => `${x.body}:${x.unavailable}`));
  return facts.filter((x) => !blocked.has(`${x.body}:${x.property}`));
}

export function selfLayer(facts: Row[]) {
  const fields = new Map<string, unknown>();
  const counts: Record<string, number> = {};
  const links: Row[] = [];
  const shownAspects = new Set<Row>();
  for (const row of facts) {
    const { participants, aspect, body, property, value } = row;
    if (Array.isArray(participants)) {
      if (
        participants.length !== 2 ||
        participants[0] === participants[1] ||
        !participants.every((x) => bodies.has(x)) ||
        typeof aspect !== "string" ||
        !aspects.has(aspect)
      )
        continue;
      counts[aspect] = (counts[aspect] ?? 0) + 1;
      shownAspects.add(row);
      links.push({
        body_a: participants[0],
        body_b: participants[1],
        aspect_code: aspect,
        orb_degrees: row.orb,
        applying: row.applying,
      });
    } else if (
      typeof body === "string" &&
      bodies.has(body) &&
      typeof property === "string"
    ) {
      const key = `${body}:${property}`;
      fields.set(
        key,
        fields.has(key) && fields.get(key) !== value ? null : value,
      );
    }
  }
  function position(body: string) {
    const get = (name: string) => fields.get(`${body}:${name}`);
    const s = get("sign"),
      h = get("house"),
      d = get("sign_degree"),
      r = get("retrograde");
    const sign = typeof s === "string" && zodiac.has(s) ? s : "";
    const house_number =
      typeof h === "number" && Number.isInteger(h) && h >= 1 && h <= 12
        ? h
        : null;
    const sign_degree = typeof d === "number" && d >= 0 && d < 30 ? d : null;
    const retrograde = typeof r === "boolean" ? r : null;
    if (
      !sign &&
      house_number === null &&
      sign_degree === null &&
      retrograde === null
    )
      return undefined;
    return {
      body,
      sign,
      house_number,
      sign_degree,
      retrograde,
      degree_label:
        sign_degree === null
          ? ""
          : `${sign_degree.toLocaleString("ru-RU", { maximumFractionDigits: 6 })}°`,
    };
  }
  const ascendant = position("Ascendant");
  const ruler = ascendant && zodiac.get(ascendant.sign);
  const main = planets.map(position);
  const indices = main.map((p) => signs.indexOf(p?.sign ?? ""));
  const completeSigns = indices.every((i) => i >= 0);
  const houses = main
    .map((p) => p?.house_number)
    .filter((h): h is number => typeof h === "number");
  const completeHouses = houses.length === planets.length;
  const balance = (keys: string[]) =>
    keys.map((key, i) => ({
      key,
      value:
        indices.filter((n) => n % keys.length === i).length / planets.length,
    }));
  const elements = balance(["fire", "earth", "air", "water"]);
  const modalities = balance(["cardinal", "fixed", "mutable"]);
  const bars = completeHouses
    ? Array.from({ length: 12 }, (_, i) => {
        const body_count = houses.filter((h) => h === i + 1).length;
        return { house_number: i + 1, body_count, accent_weight: body_count };
      })
    : [];
  const positions = points.map(position).filter((p) => p !== undefined);
  const indicators = {
    ascendant,
    mc: position("MC"),
    sun: position("Sun"),
    moon: position("Moon"),
    ascendant_ruler: ruler
      ? { planet: ruler, position: position(ruler) }
      : undefined,
  };
  return {
    // Compare raw identities and values before localization. The two angle
    // cards show sign and degree only; longitude has no table column.
    additionalFacts: facts.flatMap((fact): Row[] => {
      if (shownAspects.has(fact)) return [];
      const { body, property, value, category, group, share } = fact;
      if (typeof body === "string" && typeof property === "string") {
        const point = position(body);
        if (point && bodies.has(body)) {
          const displayed: Row = {
            sign: point.sign,
            sign_degree: point.sign_degree,
          };
          if (points.includes(body)) {
            displayed.house = point.house_number;
            displayed.retrograde = point.retrograde;
          }
          if (value != null && value !== "" && displayed[property] === value)
            return [];
        }
      }
      if (
        completeSigns &&
        typeof group === "string" &&
        typeof share === "number"
      ) {
        const bars =
          category === "element"
            ? elements
            : category === "modality"
              ? modalities
              : [];
        if (
          bars.some((b) => b.key === group.toLowerCase() && b.value === share)
        ) {
          return Array.isArray(fact.members) && fact.members.length
            ? [{ ...fact, membersOnly: true }]
            : [];
        }
      }
      return [fact];
    }),
    reader_blocks: [
      Object.values(indicators).some(Boolean) && "key_indicators",
      positions.length && "planet_positions",
      completeSigns && "balance_bars",
      completeHouses && "house_emphasis",
      links.length && "aspect_network",
      links.length && "key_aspects",
      (completeHouses || links.length) && "calculation_matrix",
    ].filter(Boolean),
    summary_note:
      completeSigns || completeHouses
        ? "В распределениях учитываются десять планет — от Солнца до Плутона. Остальные точки карты в подсчёт не входят."
        : undefined,
    key_indicators: indicators,
    planet_positions: positions.map((point) => ({
      ...point,
      sampled_aspects: links.filter(
        (link) => link.body_a === point.body || link.body_b === point.body,
      ),
    })),
    balance_bars: completeSigns
      ? {
          elements,
          modalities,
        }
      : {},
    house_emphasis: {
      bars,
      top_houses: bars
        .filter((b) => b.body_count > 0)
        .sort((a, b) => b.body_count - a.body_count)
        .slice(0, 3),
    },
    key_aspects: links,
    aspect_network: {
      nodes: [...bodies].map((id) => ({ id, ...position(id) })),
    },
    calculation_matrix: {
      ...(completeHouses ? houseGroups(houses) : {}),
      // Same groups as infographic_data.py, over every admitted pair, not just the visible edges.
      aspect_profile: {
        counts: links.length
          ? {
              ...counts,
              resource: (counts.trine ?? 0) + (counts.sextile ?? 0),
              tension:
                (counts.square ?? 0) +
                (counts.opposition ?? 0) +
                (counts.quincunx ?? 0),
              conjunction: counts.conjunction ?? 0,
            }
          : {},
      },
    },
  };
}
