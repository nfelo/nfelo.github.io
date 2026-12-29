import gzip
import json
import tempfile
import unittest
from pathlib import Path

import duckdb

from scripts.club_world.division_history import reconcile
from scripts.club_world.history_revisions import restore_forecasts


class DivisionHistoryTests(unittest.TestCase):
    def setUp(self):
        self.db = duckdb.connect()
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE clubs AS SELECT i AS club, 'club' || i AS code FROM range(1,8) t(i)")
        self.db.execute("CREATE TABLE br_registration(code VARCHAR)")
        self.db.execute("""CREATE TABLE matches(match_id VARCHAR, day DATE, kind VARCHAR,
                           home INT, away INT, home_tier INT, away_tier INT)""")

    def add(self, *games):
        self.db.executemany("INSERT INTO matches VALUES (?,?,?,?,?,?,?)", games)

    def test_each_side_uses_its_own_prior_league_evidence_across_new_year(self):
        self.add(("a", "2025-12-10", "league", 1, 3, 6, 6),
                 ("b", "2025-12-11", "league", 4, 2, 4, 4),
                 ("c", "2025-12-29", "league", 3, 1, 6, 6),
                 ("d", "2025-12-30", "league", 2, 4, 4, 4),
                 ("cup", "2026-01-03", "domestic_cup", 1, 2, 3, 1),
                 ("same", "2026-01-03", "league", 1, 5, 5, 5),
                 ("later", "2026-01-09", "league", 2, 6, 3, 3))
        self.assertEqual(reconcile(self.db), {"matches": 1, "sides": 2})
        self.assertEqual(self.db.sql("SELECT home_tier,away_tier FROM matches WHERE match_id='cup'").fetchone(), (6, 4))
        self.assertEqual(self.db.sql("""SELECT old_tier,new_tier,fixture,earlier_fixture
            FROM division_corrections ORDER BY club""").fetchall(), [(3, 6, "c", "a"), (1, 4, "d", "b")])

    def test_stale_conflicting_or_single_appearance_does_not_fill_a_cup(self):
        self.add(("a", "2025-01-04", "league", 1, 2, 4, 4),
                 ("b", "2025-01-10", "league", 1, 2, 4, 4),
                 ("c", "2025-03-06", "league", 2, 3, 5, 5),
                 ("d", "2025-03-06", "league", 2, 4, 4, 4),
                 ("e", "2025-03-10", "league", 3, 5, 3, 3),
                 ("cup1", "2025-03-11", "continental", 1, 2, 1, 1),
                 ("cup2", "2025-03-11", "super_cup", 3, 4, 2, 2),
                 ("cup3", "2025-03-12", "playoff", 4, 5, 1, 1))
        self.assertEqual(reconcile(self.db), {"matches": 0, "sides": 0})
        self.assertEqual(self.db.sql("SELECT tier FROM profile_divisions WHERE code='club5'").fetchone(), (3,))
        self.assertFalse(self.db.sql("SELECT * FROM profile_divisions WHERE code='club2'").fetchall())

    def test_explicit_registration_missing_tier_and_state_competition_are_protected(self):
        self.db.execute("INSERT INTO br_registration VALUES ('club1')")
        self.add(("a", "2026-03-01", "league", 1, 2, 3, 3),
                 ("b", "2026-03-06", "league", 2, 1, 3, 3),
                 ("c", "2026-03-09", "state", 1, 2, 1, 1),
                 ("d", "2026-03-12", "domestic_cup", 1, 2, 2, None))
        self.assertEqual(reconcile(self.db), {"matches": 0, "sides": 0})

    def test_tier_change_retains_original_forecasts_and_rejects_wrong_identity(self):
        schema = ["id", "date", "home", "away", "home_goals", "away_goals",
                  "home_tier", "away_tier", "home_probability", "pre_away_rating"]
        original = ["a", "2025-11-02", "H", "A", 1, 2, 3, 4, 0.21, 1256]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "2025.json.gz"
            with gzip.open(path, "wt") as out:
                json.dump({"matches": [original]}, out)
            packet = {"matches": [original[:6] + [6, 4, None, None]]}
            restore_forecasts(path, schema, packet, {"a": 0})
            self.assertEqual(packet["matches"][0], original[:6] + [6, 4, 0.21, 1256])
            packet["matches"][0][2] = "other"
            with self.assertRaises(ValueError):
                restore_forecasts(path, schema, packet, {"a": 0})
