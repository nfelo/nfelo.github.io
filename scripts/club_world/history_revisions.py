"""Publish verified match and identity corrections alongside the original match archive."""

from collections import Counter, defaultdict
import gzip
import hashlib
import json
from pathlib import Path

import duckdb

if __package__:
    from .club_lineage import MERGED, MODERN, BR_ALIASES, competition_fallback
else:
    from club_lineage import MERGED, MODERN, BR_ALIASES, competition_fallback


def release_key(generation):
    """Refresh the archive even when the underlying fitted model is unchanged."""
    key = {k: generation[k] for k in ("model", "upstream", "overlay")}
    key["division_history"] = hashlib.sha256(Path(__file__).with_name("division_history.py").read_bytes()).hexdigest()
    return key


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def write(path, content):
    if path.is_file() and path.read_bytes() == content:
        return
    temp = path.with_suffix(".tmp")
    temp.write_bytes(content)
    temp.replace(path)


def revisions(connection, files):
    for table in ("clubs", "matches"):
        parquet = connection.read_parquet(files[table]).sql_query()
        connection.execute(f"CREATE TEMP VIEW native_{table} AS {parquet}")
    for prefix, clubs, matches in [("original", "native_clubs", "native_matches"), ("review", "clubs", "matches")]:
        connection.execute(f"""CREATE TEMP VIEW {prefix} AS
            SELECT m.match_id AS id, CAST(m.day AS VARCHAR) AS date, h.code AS home, a.code AS away,
                   m.home_goals, m.away_goals, m.competition, m.kind, m.home_tier, m.away_tier, m.neutral,
                   m.cross_border, m.status, m.leg, m.tie_key, m.aggregate_before_home, m.aggregate_after_home,
                   m.source, m.source_ref, m.round_name AS round
            FROM {matches} m JOIN {clubs} h ON h.club=m.home JOIN {clubs} a ON a.club=m.away""")
    changed = connection.execute("""
        SELECT o.id AS old_id, o.date AS old_date, o.home AS old_home, o.away AS old_away,
               o.id IS NOT NULL AND r.id IS NOT NULL AND
               struct_update(o, home_tier := r.home_tier, away_tier := r.away_tier)
                   IS NOT DISTINCT FROM r AS tiers_only, r.*
        FROM original o FULL JOIN review r USING(id)
        WHERE o IS DISTINCT FROM r
        ORDER BY coalesce(r.date,o.date), coalesce(r.id,o.id)
    """)
    keys = [field[0] for field in changed.description]
    return (dict(zip(keys, row)) for row in changed.fetchall())


def restore_forecasts(path, schema, packet, positions):
    """Keep the exact archived forecasts only for otherwise identical fixtures."""
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as stream:
        original = json.load(stream)["matches"]
    key = schema.index("id")
    tiers = [schema.index(k) for k in ("home_tier", "away_tier")]
    check = [schema.index(k) for k in ("date", "home", "away", "home_goals", "away_goals")]
    for row in original:
        i = positions.pop(row[key], None)
        if i is None:
            continue
        updated = packet["matches"][i]
        if any(row[k] != updated[k] for k in check):
            raise ValueError("Archived result differs from reviewed tier correction")
        for k in tiers:
            row[k] = updated[k]
        packet["matches"][i] = row
    if positions:
        raise ValueError("Missing archived match for tier correction")


def publish_history_revisions(data, database, files, release):
    directory = data / "matches/reviewed"
    directory.mkdir(exist_ok=True)
    archive_path = data / "matches/index.json"
    archive = json.loads(archive_path.read_bytes())
    schema = archive["schema"]
    sources = {str(r["year"]): data / "matches" / r["file"] for r in archive.get("years", ())}
    tier_changes = defaultdict(dict)
    years = defaultdict(lambda: {"removed": defaultdict(list), "added": defaultdict(list), "matches": []})
    with duckdb.connect(str(database), read_only=True) as conn:
        conn.execute("SET threads=2")
        daily = dict(conn.execute("SELECT day::VARCHAR,count(*) FROM matches GROUP BY day").fetchall())
        for row in revisions(conn, files):
            if row["old_id"] is not None:
                packet = years[row["old_date"][:4]]
                for code in (row["old_home"], row["old_away"]):
                    packet["removed"][code].append(row["old_id"])
            if row["id"] is not None:
                packet = years[row["date"][:4]]
                if row["tiers_only"]:
                    tier_changes[row["date"][:4]][row["id"]] = len(packet["matches"])
                for code in (row["home"], row["away"]):
                    packet["added"][code].append(len(packet["matches"]))
                packet["matches"].append([row.get(field) for field in schema])

    clubs = defaultdict(dict)
    year_files = {}
    keep = {"index.json"}
    for year, packet in sorted(years.items()):
        if year in tier_changes:
            restore_forecasts(sources[year], schema, packet, tier_changes[year])
        raw = encode(packet)
        filename = year + ".json"
        version = hashlib.sha256(raw).hexdigest()[:20]
        write(directory / filename, raw)
        keep.add(filename)
        year_files[year] = filename + "?v=" + version
        for code in sorted(packet["removed"].keys() | packet["added"].keys()):
            delta = len(packet["added"].get(code, ())) - len(packet["removed"].get(code, ()))
            clubs[code][year] = {"file": year_files[year], "delta": delta}
    yearly = Counter()
    for day, count in daily.items():
        yearly[day[:4]] += count
    archive["reviewed_years"] = [
        {"year": int(year), "count": count, "revision": year_files.get(year)}
        for year, count in sorted(yearly.items())
    ]
    write(archive_path, encode(archive))
    dates_path = data / "indexes/dates.json"
    if dates_path.is_file():
        dates = json.loads(dates_path.read_bytes())
        dated = {row["date"]: row for row in dates["dates"]}
        for day in daily.keys() | dated.keys():
            row = dated.setdefault(day, {"date": day, "results": 0, "fixtures": 0, "unresolved": 0})
            if daily.get(day, 0) != row["results"]:
                row["reviewed_results"] = daily.get(day, 0)
            else:
                row.pop("reviewed_results", None)
        dates["dates"] = [dated[day] for day in sorted(dated)]
        write(dates_path, encode(dates))
    write(directory / "index.json", encode({"format": 2, "release": release, "clubs": clubs}))
    for old in directory.glob("*.json"):
        if old.name not in keep:
            old.unlink()


def reconcile_recent_results(data, database):
    recent_path = data / "results/recent.json"
    recent = json.loads(recent_path.read_bytes())
    catalog = {c["code"]: c for c in json.loads((data / "clubs.json").read_bytes())["clubs"]}
    ids = [row["id"] for row in recent["results"]]
    with duckdb.connect(str(database), read_only=True) as conn:
        facts = conn.execute("""
            SELECT m.match_id, h.code, a.code, m.home_goals, m.away_goals, m.status, m.day::VARCHAR
            FROM matches m JOIN clubs h ON h.club=m.home JOIN clubs a ON a.club=m.away
            WHERE m.match_id IN (SELECT unnest(?::VARCHAR[]))
        """, [ids]).fetchall()
    by_id = {row[0]: row[1:] for row in facts}
    for event in recent["results"]:
        fact = by_id.get(event["id"])
        event["in_reviewed_history"] = fact is not None
        if fact is None:
            event["rating_eligible"] = False
            continue
        home, away, hg, ag, status, day = fact
        event["date"] = day
        for side, code in (("home", home), ("away", away)):
            club = catalog[code]
            event[side].update(club=code, name=club["name"], association=club["country"])
        if event.get("score") is not None:
            event["score"].update(displayed=[hg, ag], model_status=status)
    recent["results"] = sorted((r for r in recent["results"] if recent["window_start"] <= r["date"] <= recent["as_of"]),
                               key=lambda r: r["date"], reverse=True)
    bootstrap_path = data / "bootstrap.json"
    bootstrap = json.loads(bootstrap_path.read_bytes())
    bootstrap["recent_results"] = recent["results"][:10]
    write(recent_path, encode(recent))
    write(bootstrap_path, encode(bootstrap))


def resolve_fixture_clubs(partitions, clubs, overlay):
    """Apply the ledger's dated competition and identity rules before computing a forecast."""
    participants = defaultdict(list)
    for partition in partitions.values():
        for event in partition["fixtures"]:
            for side in (event["home"], event["away"]):
                original = side.get("source_club", side.get("club"))
                if original:
                    participants[original, event["competition"]["scope"], int(event["date"][:4])].append(side)
    if not participants:
        return
    with duckdb.connect() as conn:
        codes, scopes, years = zip(*participants)
        conn.execute("""CREATE TEMP TABLE sides AS SELECT unnest(?::VARCHAR[]) AS code,
                     unnest(?::VARCHAR[]) AS competition_key, unnest(?::INTEGER[]) AS y""",
                     [list(codes), list(scopes), list(years)])
        for name in ("year_rules", "scope_rules", "recent_rules", "global_rules", "ambiguous"):
            conn.read_parquet(str(overlay / (name + ".parquet"))).create_view(name)
        resolved = conn.execute(f"""
            SELECT s.*, coalesce(y.dest, scope.dest, recent.dest, g.dest,
                       {competition_fallback('')}) AS dest
            FROM sides s LEFT JOIN year_rules y USING(code,competition_key,y)
            LEFT JOIN scope_rules scope USING(code,competition_key)
            LEFT JOIN recent_rules recent ON recent.code=s.code AND recent.competition_key=s.competition_key AND s.y>=recent.y
            LEFT JOIN global_rules g ON g.code=s.code LEFT JOIN ambiguous amb ON amb.code=s.code
        """).fetchall()
    for code, scope, year, dest in resolved:
        dest = MERGED.get(dest, dest)
        if year >= 2022:
            dest = MODERN.get(dest, dest)
        if year == 2026:
            dest = BR_ALIASES.get(dest, dest)
        for side in participants[code, scope, year]:
            if dest == side.get("club"):
                continue
            side["source_club"] = code
            club = clubs.get(dest)
            side["club"] = dest if club else None
            if club:
                side.update(name=club["name"], association=club["country"])


def remove_archived_duplicates(partitions):
    """A dated alias can collapse two distinct provider IDs to one pairing."""
    removed = []
    for part in partitions.values():
        def key(row):
            return row["date"], row["home"].get("club"), row["away"].get("club")

        def archived(row):
            return row["source"]["key"].startswith("fotmob-")

        live = {key(row) for row in part["fixtures"] if not archived(row) and all(key(row))}
        kept = []
        for row in part["fixtures"]:
            if archived(row) and key(row) in live:
                removed.append(row)
            else:
                kept.append(row)
        part["fixtures"] = kept
    return removed


def update_fixture_counts(data, partitions, removed):
    """Reconcile calendar, competition and source totals after identity corrections."""
    if not removed:
        return
    days = Counter()
    scopes = defaultdict(list)
    horizons = {}
    for part in partitions.values():
        for row in part["fixtures"]:
            day, co, source = row["date"], row["competition"], row["source"]["key"]
            days[day] += 1
            scopes[co["scope"], str(co["season_anchor"])].append(day)
            horizons[source] = max(day, horizons.get(source, ""))
    def load(file):
        return json.loads((data / file).read_bytes())

    publication = load("publication.json")
    publication["fixtures"] = sum(days.values())
    write(data / "publication.json", encode(publication))
    calendar = load("indexes/dates.json")
    for day in calendar["dates"]:
        day["fixtures"] = days[day["date"]]
    write(data / "indexes/dates.json", encode(calendar))
    coverage = load("coverage.json")
    for row in coverage["coverage"]:
        dates = scopes.get((row["competition_scope"], str(row["season_anchor"])), [])
        row.update(fixtures=len(dates), latest_fixture=max(dates, default=None))
    write(data / "coverage.json", encode(coverage))
    from datetime import date
    health = load("source-health.json")
    affected = {row["source"]["key"] for row in removed}
    for row in health["source_health"]:
        if row["source_key"] in affected:
            last = horizons.get(row["source_key"])
            row["fixture_horizon_days"] = ((date.fromisoformat(last) - date.fromisoformat(publication["as_of"])).days
                                           if last else None)
    write(data / "source-health.json", encode(health))
