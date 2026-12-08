import json
import tempfile
import unittest
from pathlib import Path

import duckdb

from scripts.club_world.history_revisions import publish_history_revisions, resolve_fixture_clubs


class ClubHistoryRevisionTests(unittest.TestCase):
    def test_move_within_and_across_years_addition_and_withdrawal(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "matches").mkdir()
            (root / "indexes").mkdir()
            fields = ["id", "date", "home", "away", "home_goals", "away_goals", "home_probability"]
            (root / "matches/index.json").write_text(json.dumps({"schema": fields}))
            (root / "indexes/dates.json").write_text(json.dumps({"dates": [
                {"date": "2024-12-31", "results": 2, "fixtures": 0, "unresolved": 0}]}))
            database = root / "reviewed.duckdb"
            files = {k: [str(root / (k + ".parquet"))] for k in ("clubs", "matches")}
            with duckdb.connect(str(database)) as conn:
                conn.execute("CREATE TABLE clubs(club INTEGER, code VARCHAR)")
                conn.execute("INSERT INTO clubs VALUES (1,'A'),(2,'B'),(3,'C'),(4,'D')")
                conn.execute("""CREATE TABLE matches(match_id VARCHAR, day DATE, home INTEGER, away INTEGER,
                             home_goals INTEGER, away_goals INTEGER, competition VARCHAR, kind VARCHAR,
                             home_tier INTEGER, away_tier INTEGER, neutral BOOLEAN, cross_border BOOLEAN,
                             status VARCHAR, leg INTEGER, tie_key VARCHAR, aggregate_before_home INTEGER,
                             aggregate_after_home INTEGER, source VARCHAR, source_ref VARCHAR, round_name VARCHAR)""")
                insert = "INSERT INTO matches(match_id,day,home,away,home_goals,away_goals) VALUES (?,?,?,?,?,?)"
                conn.executemany(insert, [("stable", "2024-01-03", 1, 2, 1, 0), ("corrected", "2024-12-31", 1, 3, 0, 0),
                                          ("withdrawn", "2024-12-31", 2, 3, 2, 0)])
                for table in files:
                    conn.table(table).write_parquet(files[table][0])
                conn.execute("UPDATE matches SET day='2025-01-02',home=4,home_goals=3 WHERE match_id='corrected'")
                conn.execute("DELETE FROM matches WHERE match_id='withdrawn'")
                conn.execute(insert, ["new", "2025-01-04", 4, 1, 1, 1])
            publish_history_revisions(root, database, files, {"upstream": "example"})
            path = root / "matches/reviewed"
            old = json.loads((path / "2024.json").read_bytes())
            new = json.loads((path / "2025.json").read_bytes())
            index = json.loads((path / "index.json").read_bytes())["clubs"]
            self.assertEqual(old["removed"]["A"], ["corrected"])
            self.assertEqual(set(old["removed"]["C"]), {"corrected", "withdrawn"})
            self.assertEqual(index["C"]["2024"]["delta"], -2)
            self.assertEqual(index["D"]["2025"]["delta"], 2)
            self.assertEqual(new["matches"][new["added"]["C"][0]], ["corrected", "2025-01-02", "D", "C", 3, 0, None])
            self.assertNotIn("stable", json.dumps([old, new]))
            years = json.loads((root / "matches/index.json").read_bytes())["reviewed_years"]
            self.assertEqual([(r["year"], r["count"]) for r in years], [(2024, 1), (2025, 2)])
            self.assertEqual(years[-1]["revision"], index["D"]["2025"]["file"])
            dates = {r["date"]: r for r in json.loads((root / "indexes/dates.json").read_bytes())["dates"]}
            self.assertEqual(dates["2024-12-31"]["reviewed_results"], 0)
            self.assertEqual(dates["2025-01-02"]["reviewed_results"], 1)

    def test_fixture_mapping_uses_scope_and_date_and_keeps_unknown_sides_unlinked(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            tables = {
                "global_rules": "SELECT 'alias' AS code, 'global' AS dest",
                "scope_rules": "SELECT 'alias' AS code, 'cup' AS competition_key, 'cup-club' AS dest",
                "year_rules": "SELECT 'alias' AS code,'cup' AS competition_key,2026 AS y,'year-club' AS dest",
                "recent_rules": "SELECT 'alias' AS code,'league' AS competition_key,2025 AS y,'current' AS dest",
                "ambiguous": "SELECT 'amb' AS code",
            }
            with duckdb.connect() as conn:
                for name, query in tables.items():
                    conn.sql(query).write_parquet(str(root / (name + ".parquet")))
            clubs = {c: {"name": c, "country": "x"} for c in ("year-club", "cup-club", "global", "current")}
            fixtures = [{"date": date, "competition": {"scope": scope},
                         "home": {"club": "alias"}, "away": {"club": "amb", "name": "Unresolved side"}}
                        for date, scope in [("2026-03-01", "cup"), ("2027-03-01", "cup"), ("2026-03-01", "league")]]
            parts = {"month": {"fixtures": fixtures}}
            resolve_fixture_clubs(parts, clubs, root)
            before = json.dumps(parts)
            resolve_fixture_clubs(parts, clubs, root)
            self.assertEqual(before, json.dumps(parts))
            self.assertEqual([r["home"]["club"] for r in fixtures], ["year-club", "cup-club", "current"])
            self.assertTrue(all(r["home"]["source_club"] == "alias" for r in fixtures))
            self.assertTrue(all(r["away"]["club"] is None and r["away"]["name"] == "Unresolved side" for r in fixtures))
