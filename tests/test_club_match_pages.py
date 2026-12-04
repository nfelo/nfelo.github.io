import gzip
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import club_match_pages as pages


class ClubMatchPagesTests(unittest.TestCase):
    def test_club_and_year_views_preserve_both_sides_and_canonical_order(self):
        schema = ["date", "home", "away", "competition", "score", "round"]
        rows = [
            ["2026-01-01", "A", "B", "League", 0, None],
            ["2026-01-01", "B", "C", "Cup", 2, "Final"],
            ["2026-01-02", "D", "E", "Cup", 3, None],
            ["2026-01-03", "C", "A", "League", 1, None],
            ["2026-01-04", "D", "A", "League", 4, None],
        ]
        with tempfile.TemporaryDirectory() as tmp, patch.object(pages, "MATCHES_PER_PART", 3):
            root = Path(tmp)
            source = root / "2026.json.gz"
            original = gzip.compress(pages.json_bytes({"year": 2026, "matches": rows}))
            source.write_bytes(original)
            index = {"schema": schema, "years": [{"year": 2026, "file": source.name, "count": len(rows)}]}
            (root / "index.json").write_bytes(pages.json_bytes(index))
            pages.publish_match_pages(root)
            web = root / "web/2026"
            manifest = json.loads((web / "index.json").read_bytes())
            self.assertEqual(len(manifest["parts"]), 2)
            self.assertEqual(manifest["clubs"]["E"], [0])
            self.assertEqual(manifest["clubs"]["A"], [0, 1])
            ordered = {}
            for name in manifest["parts"]:
                packet = json.loads((web / name).read_bytes())
                for pos, row in zip(packet["order"], packet["matches"], strict=True):
                    for column, values in packet["strings"].items():
                        i = int(column)
                        row[i] = values[row[i]]
                    self.assertNotIn(pos, ordered)
                    ordered[pos] = row
            self.assertEqual([ordered[i] for i in range(len(rows))], rows)
            pages.publish_match_pages(root)
            self.assertEqual(json.loads((web / "index.json").read_bytes()), manifest)
            self.assertEqual(source.read_bytes(), original)
            index["years"][0]["count"] += 1
            (root / "index.json").write_bytes(pages.json_bytes(index))
            with self.assertRaisesRegex(ValueError, "differs from its index"):
                pages.publish_match_pages(root)
