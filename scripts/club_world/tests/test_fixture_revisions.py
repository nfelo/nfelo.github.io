"""Canonical team aliases should not create a second forecast for one match."""
from pathlib import Path
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from history_revisions import remove_archived_duplicates


class FixtureRevisions(unittest.TestCase):
    def test_only_archive_copies_of_the_same_directed_pair_are_removed(self):
        def game(source, home='a', away='b', day='2026-12-16'):
            return dict(date=day, home=dict(club=home), away=dict(club=away), source=dict(key=source))
        live=game('gsa-11')
        old=game('fotmob-1')
        variants=[game('fotmob-1','b','a'),game('fotmob-1',day='2026-12-17'),
                  game('fotmob-1',home=None),game('espn-1',home=None)]
        for rows in ([old,live],[live,old]):
            parts={'month':{'fixtures':rows+variants}}
            self.assertEqual(remove_archived_duplicates(parts),[old])
            self.assertEqual(parts['month']['fixtures'],[live]+variants)
            self.assertEqual(remove_archived_duplicates(parts),[])
