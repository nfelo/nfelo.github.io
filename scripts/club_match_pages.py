"""Publish small JSON match files for the club browser from the canonical yearly archives."""

from collections import defaultdict
import gzip
import hashlib
import json
from pathlib import Path


MATCHES_PER_PART = 1024
DICTIONARY_FIELDS = ("date", "home", "away", "competition", "kind", "status", "source", "round")


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def publish_file(path, data):
    if path.is_file() and path.read_bytes() == data:
        return
    temp = path.with_suffix(".tmp")
    temp.write_bytes(data)
    temp.replace(path)


def publish_match_pages(archive: Path):
    index = json.loads((archive / "index.json").read_bytes())
    schema = index["schema"]
    home, away, competition = (schema.index(name) for name in ("home", "away", "competition"))
    fields = [schema.index(name) for name in DICTIONARY_FIELDS if name in schema]

    for year in index["years"]:
        source = archive / year["file"]
        opener = gzip.open if source.suffix == ".gz" else open
        with opener(source, "rt", encoding="utf-8") as file:
            payload = json.load(file)
        rows = payload["matches"]
        if payload["year"] != year["year"] or len(rows) != year["count"]:
            raise ValueError(f"Match archive differs from its index: {source.name}")
        directory = archive / "web" / str(year["year"])
        directory.mkdir(parents=True, exist_ok=True)
        # Keep a club's league matches together. Positions restore the original order
        # across competitions, including multiple matches played on the same day.
        ordered = sorted(enumerate(rows), key=lambda item: item[1][competition] or "")
        parts = []
        by_club = defaultdict(list)
        for start in range(0, len(ordered), MATCHES_PER_PART):
            batch = ordered[start:start + MATCHES_PER_PART]
            positions = [pos for pos, _ in batch]
            matches = [row for _, row in batch]
            clubs = {row[side] for row in matches for side in (home, away)}
            for club in sorted(clubs):
                by_club[club].append(len(parts))
            # Repeated strings account for much of the public archive. A lookup
            # table keeps the JSON small while preserving every original field.
            dictionaries = {}
            for col in fields:
                values = list(dict.fromkeys(row[col] for row in matches))
                if 2 * len(values) >= len(matches):
                    continue
                codes = {value: i for i, value in enumerate(values)}
                dictionaries[col] = values
                for row in matches:
                    row[col] = codes[row[col]]
            data = json_bytes({"order": positions, "matches": matches, "strings": dictionaries})
            filename = hashlib.sha256(data).hexdigest()[:20] + ".json"
            publish_file(directory / filename, data)
            parts.append(filename)
        publish_file(directory / "index.json", json_bytes({"parts": parts, "clubs": by_club}))
        keep = set(parts) | {"index.json"}
        for path in directory.glob("*.json"):
            if path.name not in keep:
                path.unlink()
