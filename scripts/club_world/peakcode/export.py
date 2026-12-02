"""Join the peak dates to match records and export the complete archive for offline use."""
import csv
from collections import Counter
import json
from pathlib import Path

import duckdb
import numpy as np

from ledger import NEW
from compute import json_write
from match_network import INTERNATIONAL, WINDOW

FIELDS = ["rank", "club_id", "club", "association", "peak_date", "peak_rating",
          "points_above_contemporary_top_ten", "standard_deviation", "pointwise_95_low", "pointwise_95_high",
          "matches_at_peak", "uncertainty_method", "opponent_id", "opponent", "goals_for", "goals_against",
          "competition", "status", "cross_border", "event_id", "fixtures_on_peak_day", "benchmark_associations", "benchmark_clubs",
          "international_matches_730d", "international_opponents_730d"]
RULES = dict(
    title="Historical club peaks",
    measure="Estimated club strength relative to the ten strongest active clubs in the same internationally connected match network on the peak date. Their mean is 2,000.",
    order="Highest eligible mean first. Within a club, equal means use the earliest date. Equal club peaks use the club identifier.",
    eligibility="At least 50 retained matches and a same-date standard deviation of at most 145 points. In the preceding 730 days, including the peak date, the club and benchmark must share a match network that stays connected after any one opponent pairing is removed. It must contain two interregional competition pairings involving four different clubs. The largest such group supplies the reference.",
    interpretation="The model uses the full dated archive to reconstruct past strength. Historical coverage varies by era and association. Intervals describe the score on a selected date."
)

SQL = """
WITH wanted AS (
    SELECT r.code, r.day, c.club, c.country_name FROM peak_requests r JOIN clubs c ON c.code=r.code
), played AS (
    SELECT r.code, r.country_name, m.match_id, m.away AS opponent, m.home_goals AS gf,
           m.away_goals AS ga, m.competition, m.status, m.cross_border
    FROM wanted r JOIN matches m ON m.home=r.club AND m.day=r.day
    UNION ALL
    SELECT r.code, r.country_name, m.match_id, m.home, m.away_goals, m.home_goals,
           m.competition, m.status, m.cross_border
    FROM wanted r JOIN matches m ON m.away=r.club AND m.day=r.day
)
SELECT p.code, p.country_name, p.match_id, o.code, o.name, p.gf, p.ga, p.competition, p.status,
       p.cross_border, count(*) OVER (PARTITION BY p.code)
FROM played p JOIN clubs o ON o.club=p.opponent
QUALIFY row_number() OVER (PARTITION BY p.code ORDER BY p.match_id)=1
"""


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def rows_from_fit(work):
    data = json.loads((work / "selected.json").read_text())
    chosen = data.pop("selected")
    with np.load(work/"means.npz") as z:
        if str(z["signature"]) != data["signature"]:
            raise ValueError("Peak dates differ from the supplied fit")
        mu, dates, counts = z["mean"], z["days"].astype("datetime64[D]"), z["count"]
        teams, ref_days, elite = z["teams"], z["dates"], z["elite"]
        names = {t[0]: t[1] for t in teams}
    ordered = sorted(chosen, key=lambda c: (-mu[chosen[c]["node"]], c))
    if ordered[:20] != data["top_twenty"]:
        raise ValueError("The directly calculated leading group differs")
    with duckdb.connect(str(NEW), read_only=True) as db:
        db.execute("CREATE TEMP TABLE peak_requests AS SELECT unnest(?::VARCHAR[]) code, unnest(?::DATE[]) AS day",
                   [ordered, [str(dates[chosen[c]["node"]]) for c in ordered]])
        events = {r[0]: r[1:] for r in db.execute(SQL).fetchall()}
        links = dict((code, (games, opponents)) for code, games, opponents in db.execute(f"""
            WITH intl AS (
                SELECT m.day, m.home, m.away FROM cup_matches_for_rating m
                JOIN clubs_for_rating h ON h.club=m.home JOIN clubs_for_rating a ON a.club=m.away
                WHERE {INTERNATIONAL}
            ), sides AS (
                SELECT day, home AS team, away AS opponent FROM intl
                UNION ALL SELECT day, away, home FROM intl
            )
            SELECT r.code, count(s.day), count(DISTINCT s.opponent) FROM peak_requests r
            JOIN clubs c ON c.code=r.code LEFT JOIN sides s ON s.team=c.club
            AND s.day > r.day - {WINDOW} AND s.day <= r.day GROUP BY r.code""").fetchall())
        country_names = dict(db.execute("SELECT DISTINCT country, country_name FROM clubs").fetchall())
    if set(ordered) != events.keys():
        raise ValueError("A selected playing date has no corresponding fixture")
    rows = []
    ordered_sds = []
    for pos, code in enumerate(ordered, 1):
        entry = chosen[code]
        node, sd = entry["node"], entry["sd"]
        delta, day = float(mu[node]), str(dates[node])
        score = 2000. + delta
        ct, eid, opp_id, opp, gf, ga, comp, status, cross, fixtures = events[code]
        if not (int(counts[node]) >= 50 and 0 <= sd <= 145 and np.isfinite(score)):
            raise ValueError(f"Invalid peak for {code}")
        num = lambda v: f"{v:.6f}"
        reference = teams[elite[np.searchsorted(ref_days, dates[node].astype(int))]]
        by_country = Counter(country_names[t[2]] for t in reference)
        composition = ", ".join(f"{n} {c}" for c, n in sorted(by_country.items(), key=lambda kv: (-kv[1], kv[0])))
        benchmarks = " | ".join(f"{t[1]} ({country_names[t[2]]})" for t in reference)
        row = [pos, code, names[code], ct, day, num(score), num(delta), num(sd), num(score-1.95996398454*sd),
               num(score+1.95996398454*sd), int(counts[node]), "direct" if entry["direct"] else "128 draws",
               opp_id, opp, gf, ga, comp, status, cross, eid, fixtures, composition, benchmarks, *links[code]]
        rows.append(dict(zip(FIELDS, row, strict=True)))
        ordered_sds.append(entry["direct"])
    return data | {"eligible_clubs": len(rows), "direct_in_table": sum(ordered_sds)}, rows


def render(data, rows, output):
    template = Path(__file__).with_name("table.html").read_text(encoding="utf-8")
    packed = [[r["rank"], r["club"], r["association"], r["peak_date"], float(r["peak_rating"]),
               float(r["pointwise_95_low"]), float(r["pointwise_95_high"]), r["matches_at_peak"],
               r["uncertainty_method"], r["opponent"], r["goals_for"], r["goals_against"], r["competition"],
               r["benchmark_associations"], r["benchmark_clubs"], r["international_matches_730d"],
               r["international_opponents_730d"]]
              for r in rows]
    # Escaping every less-than sign prevents closing the inert JSON script element inside a name.
    content = json.dumps(packed, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    date = data["through"].split("-")
    html = (template.replace("@@THROUGH@@", "/".join(reversed(date)))
            .replace("@@COUNT@@", f"{len(rows):,}").replace("@@DATA@@", content))
    (output / "NFElo_Historical_Club_Peaks.html").write_text(html, encoding="utf-8")


def export(work, output, empty_through=None):
    output.mkdir(exist_ok=True, parents=True)
    if empty_through is None:
        data, rows = rows_from_fit(work)
    else:
        rows = []
        data = dict(through=empty_through, eligible_clubs=0, top_twenty=[], checked_clubs=0,
                    direct_in_table=0, reason="No club had 50 retained appearances by the cutoff.")
    write_csv(output / ("NFElo_Historical_Club_Peaks_" + data["through"] + ".csv"), rows)
    json_write(output/"peak-summary.json", data)
    render(data, rows, output)
    return rows
