"""Stage the historical section in an exported club site's records.json."""
import json
from pathlib import Path


def stage(source, destination, rows, rules, limit=250):
    data = json.loads(Path(source).read_text(encoding="utf-8"))
    if not isinstance(data.get("peaks"), list) or not isinstance(data.get("definitions", {}).get("peaks"), dict):
        raise ValueError("The site records file must contain peaks and definitions.peaks")
    replacements = []
    for r in rows[:limit]:
        replacements.append(dict(
            club=r["club_id"], name=r["club"], country=r["association"],
            rating=round(float(r["peak_rating"]), 2), date=r["peak_date"],
            mean=round(float(r["peak_rating"]), 2), se=round(float(r["standard_deviation"]), 2),
            opponent=r["opponent_id"], opponent_name=r["opponent"],
            goals_for=int(r["goals_for"]), goals_against=int(r["goals_against"]),
            competition=r["competition"], status=r["status"], matches_at_peak=int(r["matches_at_peak"]),
            cross_border=str(r["cross_border"]).lower() == "true", event_id=r["event_id"],
            international_matches_730d=int(r["international_matches_730d"]),
            international_opponents_730d=int(r["international_opponents_730d"])))
    data["peaks"] = replacements
    data["definitions"]["peaks"] = rules
    destination = Path(destination)
    if destination.resolve() == Path(source).resolve():
        raise ValueError("Choose a staging destination separate from the source records")
    destination.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n", encoding="utf-8")
