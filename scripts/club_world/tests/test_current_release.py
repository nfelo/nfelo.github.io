import sys
import unittest
from pathlib import Path
import duckdb
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from club_lineage import RESERVES, consolidate
from world_model import Current, december_contrasts
from review_current import review
from update import compatible_state


class CurrentRelease(unittest.TestCase):
    def test_peak_migration_is_exact_and_directional(self):
        before = 'c148ca2cd3361ffc5825878264949203b6d22c317c08e7965aca148f9b87ab08'
        after = '2912fe253ccc6f4c4362341e2d0cf605789bbb55c40dae1112d86f97c351b78c'
        self.assertTrue(compatible_state(before, after))
        self.assertTrue(compatible_state(after, after))
        self.assertFalse(compatible_state(after, before))
        self.assertFalse(compatible_state('unrelated', after))
        self.assertFalse(compatible_state(before, 'unrelated'))

    def test_eligibility_and_benchmark_use_the_same_teams(self):
        current = Current.__new__(Current)
        current.codes = np.array(['qualifies','few','inactive','too_new',sorted(RESERVES)[0],'second'])
        current.cut = 1000
        current.last = np.array([820,999,819,999,999,998])
        current.matches = np.array([50,99,99,49,100,55])
        current.first = np.zeros(6)
        current.mean = np.array([800,850,870,840,920,700])
        current.draws = np.zeros((128,6))
        teams = {k:dict(code=k,strength_region='Europe') for k in current.codes}
        recent = {k:10 for k in current.codes}
        recent['few'] = 9
        table = current.table(teams,np.zeros(6),np.eye(6),recent)
        self.assertEqual([r['rank'] for r in table],[1,None,None,None,None,2])
        self.assertEqual([r['rating'] for r in table if r['rank']],[2050,1950])

    def test_date_scope_direction_and_two_sided_merger(self):
        with duckdb.connect() as c:
            c.execute('CREATE TABLE clubs(code VARCHAR,country VARCHAR,continent VARCHAR)')
            c.executemany('INSERT INTO clubs VALUES(?,?,?)', [
                (x,'brazil','South America') for x in ['cec28016b8e8e','cf16b595d5bc7','cb065c18063b7','c65c4b3f00eb8']
            ] + [(x,'romania','Europe') for x in ['c509c622089e6','ce7e164e9e330']])
            c.execute("""CREATE TABLE accepted(match_id VARCHAR,day DATE,home VARCHAR,away VARCHAR,
                   home_goals INT,away_goals INT,status VARCHAR,kind VARCHAR,competition VARCHAR,leg INT,source_ref VARCHAR)""")
            a,b = 'cf16b595d5bc7','c65c4b3f00eb8'
            c.executemany("INSERT INTO accepted VALUES(?,?,?,?,?,0,'F','league','Division',0,?)",[
                ('old','2025-05-17','cb065c18063b7','cec28016b8e8e',1,'source:1'),
                ('canonical','2025-05-17',b,a,1,'source:2'),
                ('reverse','2025-05-18',a,b,1,'second:1'),
                ('different_score','2025-05-18',b,a,3,'alt:3'),
                ('utc','2025-05-18',b,a,1,'archive:2'),
                ('repeat','2025-05-21',b,a,1,'espn-test:3'),
                ('past','2001-09-02','c509c622089e6',a,1,'past:1'),
                ('later','2024-09-02','c509c622089e6',a,1,'later:1')])
            consolidate(c)
            seen = dict(c.execute('SELECT match_id,home FROM accepted').fetchall())
            self.assertEqual(seen,{'canonical':b,'reverse':a,'different_score':b,'repeat':b,
                                   'past':'c509c622089e6','later':'ce7e164e9e330'})

    def test_fifa_training_remains_pre_event_and_swap_invariant(self):
        frozen = december_contrasts()
        self.assertEqual(len(frozen),12)
        for (day,home,away),row in frozen.items():
            swapped = frozen[day,away,home]
            self.assertLess(row['origin'],day)
            self.assertEqual(row['origin'],'2026-12-01')
            self.assertEqual(row['mean'],-swapped['mean'])
            self.assertEqual(row['variance'],swapped['variance'])

    def test_archived_forecast_review(self):
        stats = review()
        self.assertEqual(stats['fifa']['games'],136)
        self.assertEqual(stats['england_all']['games'],121)
        self.assertFalse(stats['regional_pass'])
        self.assertFalse(stats['england_all']['improves_both'])
