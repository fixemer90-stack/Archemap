import { createHash } from "node:crypto";
import { readFile, readdir } from "node:fs/promises";

const dir = new URL("../public/tarot/deck-v1/", import.meta.url);
const manifest = JSON.parse(
  await readFile(new URL("./tarot-artwork-v1.json", import.meta.url), "utf8"),
);
const ids = [
  ...Array.from({ length: 22 }, (_, i) => `M${String(i).padStart(2, "0")}`),
  ...["C", "K", "S", "W"].flatMap((suit) =>
    Array.from(
      { length: 14 },
      (_, i) => `${suit}${String(i + 1).padStart(2, "0")}`,
    ),
  ),
];
const entries = new Map(manifest.map(({ id, sha256 }) => [id, sha256]));
const expected = new Set(ids.map((id) => `${id}.webp`));
const files = await readdir(dir, { withFileTypes: true });
if (
  manifest.length !== ids.length ||
  entries.size !== ids.length ||
  files.length !== expected.size ||
  files.some((file) => !file.isFile() || !expected.has(file.name))
) {
  throw new Error("Tarot artwork: missing, duplicate or unexpected assets");
}
const hashes = new Set();
for (const id of ids) {
  const data = await readFile(new URL(`${id}.webp`, dir));
  const hash = createHash("sha256").update(data).digest("hex");
  if (
    data.toString("ascii", 0, 4) !== "RIFF" ||
    data.toString("ascii", 8, 12) !== "WEBP" ||
    data.length < 20 ||
    data.readUInt32LE(4) !== data.length - 8 ||
    entries.get(id) !== hash ||
    hashes.has(hash)
  ) {
    throw new Error(
      `Tarot artwork: invalid, mismatched or duplicate WebP: ${id}`,
    );
  }
  hashes.add(hash);
}
console.log(`Tarot artwork verified: ${ids.length} WebP files`);
