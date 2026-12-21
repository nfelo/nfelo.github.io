"""Published club and national interfaces, including the next automated club refresh."""
from pathlib import Path
import json
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLUB = ROOT / "public/clubs"
TEMPLATE = ROOT / "scripts/v10/assets/clubs"


class LayoutTests(unittest.TestCase):
    def test_numeric_calendar(self):
        for relative in ("public/assets/app.js", "public/clubs/clubs.js", "scripts/v10/assets/clubs/clubs.js"):
            script = (ROOT / relative).read_text(encoding="utf-8")
            date = script.index("  const validDate =")
            timestamp = script.index("  const validTimestamp =", date)
            formatters = script[date:script.index("\n  };", timestamp) + 5]
            probe = """
              const escapeHTML = String;
              const assert = require('node:assert/strict');
              assert.equal(validDate('2026-03-07'), '07/03/2026');
              assert.equal(validDate('2026-03'), '03/2026');
              assert.equal(validDate('1998-06-00'), '06/1998');
              assert.equal(validDate('1901-00-00'), '1901');
              assert.equal(validDate('1872'), '1872');
              assert.equal(validDate(null), '—');
              assert.equal(validTimestamp('2026-12-01T22:30:00-03:00'), '02/12/2026 · 01:30 UTC');
            """
            subprocess.run(["node", "-e", formatters + probe], check=True)

    def test_tablet_ranking_visibility_on_resize(self):
        for relative, start, end in (
            ("public/assets/app.js", "const syncTabletRankingPresentation =", "let q8ResponsiveFrame"),
            ("public/clubs/clubs.js", "function syncTabletRankingPresentation()", "let responsiveFrame"),
        ):
            script = (ROOT / relative).read_text(encoding="utf-8")
            code = script[script.index(start):script.index(end, script.index(start))]
            probe = """
              const assert = require("node:assert/strict");
              const attrs = new Map();
              const cards = {
                setAttribute: (key, value) => attrs.set(key, String(value)),
                removeAttribute: key => attrs.delete(key),
                toggleAttribute: (key, enabled) => enabled ? attrs.set(key, "") : attrs.delete(key),
              };
              const desktop = { toggleAttribute: (key, value) => desktop[key] = value };
              const document = { querySelector: s => s.endsWith(".ranking-cards") ? cards : desktop };
              const window = { matchMedia: () => ({ matches: window.tablet }) };
              for (const tablet of [false, true, true, false]) {
                window.tablet = tablet;
                syncTabletRankingPresentation();
                assert.equal(desktop.hidden, tablet);
                assert.equal(attrs.get("data-q8-tablet"), tablet ? "true" : undefined);
              }
            """
            subprocess.run(["node", "-e", code + probe], check=True)

    def test_club_ui_matches_refresh_template(self):
        generated = (TEMPLATE / "clubs.js").read_text(encoding="utf-8")
        helpers = ROOT / "scripts/club_world"
        generated = generated.replace("  /* Insert regional forecast helpers */",
            "/* NFElo regional club release */\n" + (helpers / "forecast.js").read_text(encoding="utf-8"))
        faq = json.loads((helpers / "faq.json").read_bytes())
        generated = generated.replace("    const edits = {};",
            "    const edits = " + json.dumps(faq, ensure_ascii=False) + ";")
        self.assertTrue(generated == (CLUB / "clubs.js").read_text(encoding="utf-8"))
        self.assertEqual((CLUB / "clubs.css").read_bytes(), (TEMPLATE / "clubs.css").read_bytes())

    def test_comparisons_cover_current_rankings(self):
        data = CLUB / "data"
        trends = json.loads((data / "ranking-trends.json").read_bytes())
        current = json.loads((data / "rankings.json").read_bytes())["clubs"]
        self.assertEqual(trends["through"], json.loads((data / "bootstrap.json").read_bytes())["meta"]["results_through"])
        self.assertLess(trends["previous"], trends["through"])
        self.assertEqual(set(trends["clubs"]), {club["code"] for club in current})
        for rank, rating, form in trends["clubs"].values():
            self.assertRegex(form, r"^[WDL]{5}$")
            self.assertEqual(rank is None, rating is None)
            if rank is not None:
                self.assertGreater(rank, 0)
