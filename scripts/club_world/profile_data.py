"""Join the published results, fixtures and peak records to individual club profiles."""

from collections import defaultdict
import json
from pathlib import Path


def read(path):
    return json.loads(path.read_bytes())


def write(path, value):
    encoded = (json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n").encode()
    if path.is_file() and path.read_bytes() == encoded:
        return
    tmp = path.with_suffix(".part")
    tmp.write_bytes(encoded)
    tmp.replace(path)


def events_by_club(events):
    grouped = defaultdict(list)
    for event in events:
        participants = (event["home"].get("club"), event["away"].get("club"))
        for code in dict.fromkeys(participants):
            if code:
                grouped[code].append(event)
    return grouped


def publish_reviewed_histories(data: Path, database):
    """Supply match years for identities split out after the original archive was made."""
    import duckdb

    codes = set()
    for club in read(data / "clubs.json")["clubs"]:
        path = data / "club" / (club["code"] + ".json")
        if not path.is_file() or not read(path).get("match_years"):
            codes.add(club["code"])
    schema = read(data / "matches/index.json")["schema"]
    histories = defaultdict(dict)
    with duckdb.connect(str(database), read_only=True) as conn:
        result = conn.execute("""
            SELECT m.match_id AS id, CAST(m.day AS VARCHAR) AS date,
                   h.code AS home, a.code AS away, m.home_goals, m.away_goals,
                   m.competition, m.kind, m.home_tier, m.away_tier, m.neutral, m.cross_border,
                   m.status, m.leg, m.tie_key, m.aggregate_before_home, m.aggregate_after_home,
                   m.source, m.source_ref, m.round_name AS round
            FROM matches m JOIN clubs h ON h.club=m.home JOIN clubs a ON a.club=m.away
            WHERE h.code IN (SELECT unnest(?::VARCHAR[])) OR a.code IN (SELECT unnest(?::VARCHAR[]))
            ORDER BY m.day, m.match_id
        """, [sorted(codes), sorted(codes)])
        columns = [field[0] for field in result.description]
        for values in result.fetchall():
            row = dict(zip(columns, values))
            # The original archive issued no odds for these corrected identities.
            packed = [row.get(field) for field in schema]
            year = row["date"][:4]
            for code in codes.intersection((row["home"], row["away"])):
                histories[code].setdefault(year, []).append(packed)
    write(data / "results/reviewed-club-histories.json", dict(sorted(histories.items())))


def publish_club_profiles(data: Path):
    # Older standalone exports can have profile data without the live feeds.
    recent_path = data / "results/recent.json"
    recent = events_by_club(read(recent_path)["results"]) if recent_path.is_file() else None
    fixture_index = data / "fixtures/index.json"
    fixtures = None
    if fixture_index.is_file():
        months = sorted(read(fixture_index)["months"], key=lambda entry: entry["month"])
        fixtures = events_by_club(
            event for month in months
            for event in read(fixture_index.parent / month["file"])["fixtures"]
        )
    peaks = {
        row["club"]: {"rank": rank, "rating": row["rating"], "date": row["date"]}
        for rank, row in enumerate(read(data / "records.json")["peaks"], 1)
    }
    reviewed_path = data / "results/reviewed-club-histories.json"
    reviewed = read(reviewed_path) if reviewed_path.is_file() else {}
    revision_index = data / "matches/reviewed/index.json"
    revisions = read(revision_index)["clubs"] if revision_index.is_file() else None

    for club in read(data / "clubs.json")["clubs"]:
        code = club["code"]
        path = data / "club" / (code + ".json")
        detail = read(path) if path.is_file() else {"club": {}, "annual": [], "match_years": []}
        detail["club"].update(club)
        if recent is not None:
            detail["recent_results"] = recent.get(code, [])
        if fixtures is not None:
            detail["upcoming_fixtures"] = fixtures.get(code, [])
        if code in peaks:
            detail["historical_peak"] = peaks[code]
        else:
            detail.pop("historical_peak", None)
        if revisions is not None and code in revisions:
            detail["history_revisions"] = revisions[code]
        else:
            detail.pop("history_revisions", None)
        if revisions is None and code in reviewed and not detail["match_years"]:
            detail["reviewed_matches"] = reviewed[code]
        else:
            detail.pop("reviewed_matches", None)
        write(path, detail)
