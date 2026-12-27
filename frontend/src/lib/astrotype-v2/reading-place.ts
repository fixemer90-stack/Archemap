export type Place = { key: string; paragraph: number };
const prefix = "self:place:";
export function clearPlaces() {
  try {
    for (const key of Object.keys(localStorage))
      if (key.startsWith(prefix)) localStorage.removeItem(key);
  } catch {
    /* Storage is optional. */
  }
}
export function readingPlace(owner: string, profile: string, edition: string) {
  const storageKey = prefix + JSON.stringify([owner, profile, edition]);
  return {
    load(): Place | undefined {
      try {
        const data = JSON.parse(localStorage.getItem(storageKey) ?? "null");
        if (
          typeof data?.key === "string" &&
          Number.isSafeInteger(data.paragraph) &&
          data.paragraph >= 0
        )
          return { key: data.key, paragraph: data.paragraph };
      } catch {
        /* Missing or unavailable bookmark. */
      }
    },
    save(place: Place) {
      try {
        localStorage.setItem(storageKey, JSON.stringify(place));
      } catch {
        /* Reading does not require persistent storage. */
      }
    },
  };
}
