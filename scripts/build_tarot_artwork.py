#!/usr/bin/env python3
"""Rebuild the versioned frontend artwork from the private source PNGs."""

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, features

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "backend/app/modules/tarot/resources/deck-v1.json"
PUBLIC = ROOT / "frontend/public/tarot/deck-v1"
MANIFEST = ROOT / "frontend/scripts/tarot-artwork-v1.json"


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path, help="directory of original PNGs")
    parser.add_argument("--write", action="store_true", help="update the tracked WebPs and manifest")
    args = parser.parse_args()
    cards = json.loads(REGISTRY.read_text(encoding="utf-8"))
    expected = {f"M{i:02}" for i in range(22)} | {
        f"{suit}{i:02}" for suit in "CKSW" for i in range(1, 15)
    }
    if len(cards) != len(expected) or {row["id"] for row in cards} != expected:
        raise SystemExit("Deck registry has missing, duplicated or unknown IDs")
    for row in cards:
        source = args.sources / row["source_png"]
        if digest(source) != row["source_sha256"]:
            raise SystemExit(f"Source SHA-256 mismatch: {row['id']}")

    with TemporaryDirectory() as tmp:
        output = Path(tmp)
        manifest = []
        for row in sorted(cards, key=lambda row: row["id"]):
            target = output / f"{row['id']}.webp"
            with Image.open(args.sources / row["source_png"]) as original:
                image = original.convert("RGB")
                image.thumbnail((640, 1024), Image.Resampling.LANCZOS)
                image.save(target, "WEBP", quality=84, method=6)
            with Image.open(target) as encoded:
                encoded.load()
                if encoded.format != "WEBP" or encoded.size != image.size:
                    raise SystemExit(f"Unreadable generated artwork: {row['id']}")
            manifest.append({"id": row["id"], "sha256": digest(target)})
        if len({row["sha256"] for row in manifest}) != len(expected):
            raise SystemExit("Generated WebPs contain duplicate artwork")
        text = json.dumps(manifest, indent=2) + "\n"
        if args.write:
            PUBLIC.mkdir(parents=True, exist_ok=True)
            for path in output.iterdir():
                (PUBLIC / path.name).write_bytes(path.read_bytes())
            MANIFEST.write_text(text, encoding="utf-8")
        elif text != MANIFEST.read_text(encoding="utf-8") or any(
            digest(PUBLIC / f"{row['id']}.webp") != row["sha256"] for row in manifest
        ):
            raise SystemExit("Tracked artwork differs from regenerated assets")
    print(f"Verified {len(expected)} original PNGs and WebPs (libwebp {features.version('webp')})")


if __name__ == "__main__":
    main()
