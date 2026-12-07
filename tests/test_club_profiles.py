import json
from pathlib import Path
import tempfile
import unittest

from scripts.club_world.profile_data import publish_club_profiles


class ClubProfileTests(unittest.TestCase):
    def test_profiles_follow_the_published_feeds_across_refreshes(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)

            def put(path, value):
                target = data / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(json.dumps(value), encoding="utf-8")

            def profile(code):
                return json.loads((data / "club" / (code + ".json")).read_bytes())

            def event(key, home, away):
                return {"id": key, "home": {"club": home}, "away": {"club": away}}

            clubs = [{"code": c, "name": "United"} for c in ("A", "B", "C")]
            put("clubs.json", {"clubs": clubs})
            put("club/A.json", {"club": {"code": "A", "identity": "old-A"},
                                "annual": [[2025, 1940]], "match_years": [[2025, 50]]})
            result = event("result", "A", "B")
            future = dict(event("fixture", "B", "C"), forecast={"frozen_after": "2026-01-02"})
            put("results/recent.json", {"results": [result]})
            put("fixtures/index.json", {"months": [{"month": "2026-01", "file": "jan.json"}]})
            put("fixtures/jan.json", {"fixtures": [future]})
            put("records.json", {"peaks": [{"club": "A", "date": "2025-03-01", "rating": 2011.4}]})
            split_history = {"1991": [["m1", "1991-04-03", "C", "A"]]}
            put("results/reviewed-club-histories.json", {"C": split_history})
            publish_club_profiles(data)
            a, b, c = (profile(code) for code in ("A", "B", "C"))
            self.assertEqual(a["recent_results"], [result])
            self.assertEqual(b["recent_results"], [result])
            self.assertEqual(c["recent_results"], [])
            self.assertEqual(a["upcoming_fixtures"], [])
            self.assertEqual(b["upcoming_fixtures"], [future])
            self.assertEqual(c["upcoming_fixtures"], [future])
            self.assertEqual(a["historical_peak"], {"date": "2025-03-01", "rank": 1, "rating": 2011.4})
            self.assertEqual(a["club"]["identity"], "old-A")
            self.assertEqual(a["annual"], [[2025, 1940]])
            self.assertEqual(a["match_years"], [[2025, 50]])
            self.assertNotIn("historical_peak", b)
            self.assertEqual(c["reviewed_matches"], split_history)
            self.assertNotIn("reviewed_matches", a)

            put("results/recent.json", {"results": [event("corrected", None, "C")]})
            put("fixtures/index.json", {"months": []})
            put("records.json", {"peaks": []})
            put("results/reviewed-club-histories.json", {})
            publish_club_profiles(data)
            self.assertEqual(profile("A")["recent_results"], [])
            self.assertNotIn("historical_peak", profile("A"))
            self.assertEqual(profile("B")["upcoming_fixtures"], [])
            self.assertEqual([r["id"] for r in profile("C")["recent_results"]], ["corrected"])
            self.assertNotIn("reviewed_matches", profile("C"))
