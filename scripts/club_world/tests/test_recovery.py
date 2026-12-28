import json
from pathlib import Path
import sys
import unittest
from collections import Counter
import numpy as np
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import prospective as p
import history_import as hist


class ReviewedHistory(unittest.TestCase):
    def test_calendar_and_identity(self):
        teams, rows = hist.load()
        self.assertEqual(len(rows),34810)
        self.assertEqual(len(set(r[0] for r in rows)),len(rows))
        self.assertEqual(sum(r['new']=='True' for r in teams.values()),50)
        self.assertEqual(len(set((r[7],r[2]) for r in rows if r[9]=='league')),80)
        counts = Counter((r[7],r[2]) for r in rows)
        self.assertEqual(counts['Supercopa Libertadores',1997],59)
        self.assertEqual(counts['Copa Mercosur',1998],74)
        self.assertEqual(sum(r[9]=='intercontinental' for r in rows),20)
        self.assertEqual(counts['Copa Sudamericana',2002],40)
        self.assertEqual(sum(r[7]=='Saudi Super Cup' for r in rows),17)

    def test_two_leg_context(self):
        _, rows = hist.load()
        ties = {}
        for r in rows:
            if r[15]:
                self.assertNotIn((r[16],r[15]),ties)
                ties[r[16],r[15]] = r
        for (pair,leg),r in ties.items():
            first = ties.get((pair,1))
            if leg==2 and first:
                self.assertLess(first[1],r[1])
                self.assertEqual(first[3:5],r[3:5][::-1])
                self.assertEqual(first[-1],-r[-2])


class Prospective(unittest.TestCase):
    def setUp(self):
        self.rows = p.archive([p.ROOT/'prospective-seed.json'])
        self.first = self.rows[min(self.rows)]
        i = self.first
        self.r = dict(day=i['date'],home=i['home'],away=i['away'],competition=i['competition'],
                      advantage=i['advantage'],match_id='test',status='F',basis='normal',outcome=1)

    def test_lock_and_common_probability_rule(self):
        self.assertEqual(len(self.rows),97)
        for i in self.rows.values():
            self.assertLess(i['recorded_utc'][:10],i['date'])
            for method,m in [('nfelo',i['nfelo_mean']),('clubelo_signal',i['ratings'][0]-i['ratings'][1]+i['advantage'])]:
                np.testing.assert_allclose(i[method],p.probabilities(np.array([m]),np.array([i['variance']]))[0])
                self.assertAlmostEqual(sum(i[method]),1)
        self.assertEqual(p.score(self.rows,[])['scores']['all'],{'n':0})

    def test_no_replacement_or_late_forecast(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'lock.json'
            for change in (dict(cutoff=self.first['date']),dict(fixture='changed')):
                path.write_text(json.dumps({'fixtures':[dict(self.first,**change)]}))
                with self.assertRaises(ValueError):
                    p.archive([p.ROOT/'prospective-seed.json',path])

    def test_reviewed_results_only(self):
        for rows in ([self.r,self.r],[dict(self.r,advantage=0)],[dict(self.r,competition='other')],
                     [dict(self.r,status='P')],[dict(self.r,day='2027-02-01')]):
            self.assertEqual(p.score(self.rows,rows)['scores']['all']['n'],0)
        s = p.score(self.rows,[dict(self.r,status='P',basis='reviewed_90_minutes')])['scores']['all']
        self.assertEqual(s['n'],1)
        self.assertAlmostEqual(s['nfelo']['log_loss'],-np.log(self.first['nfelo'][1]))

    def test_redirect_is_rejected(self):
        with self.assertRaises(ValueError):
            p.snapshot(b'<h1>2026-12-27</h1>', '2026-12-26')

    def test_bad_upstream_preserves_every_lock(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d, patch.object(p,'observed',return_value=[]):
            path = Path(d)
            p.publish(path,[],type('State',(),{'through':'2026-12-27'})(),None,None,None,None,raw=b'<h1>2000-01-01</h1>')
            self.assertEqual(p.archive([path/'world'/p.LOCK]),self.rows)
            out=p.read(path/'world'/p.RESULTS)
            self.assertEqual(out['scores']['all']['n'],0)
            self.assertTrue(out['collection'].startswith('skipped'))


class FixtureCorrections(unittest.TestCase):
    def test_guarded_score_changes(self):
        import duckdb
        with duckdb.connect() as c:
            c.execute('CREATE TABLE clubs(code VARCHAR, country VARCHAR, name VARCHAR)')
            c.execute("""CREATE TABLE accepted AS SELECT id AS match_id,competition,old_date::DATE AS day,
                old_home AS home, old_away AS away,old_hg::INTEGER AS home_goals,old_ag::INTEGER AS away_goals,
                old_status AS status,old_neutral::INTEGER::BOOLEAN AS neutral,year(old_date::DATE) AS season,
                ''::VARCHAR AS source_ref FROM read_csv(?, header=true,all_varchar=true)""",[str(hist.HERE/'amendments.csv')])
            self.assertEqual(hist.amend(c),33)
            self.assertEqual(c.execute("SELECT home_goals,away_goals,status FROM accepted WHERE day='1987-03-15'").fetchone(),(1,1,'P'))
            self.assertEqual(c.execute("SELECT count(*) FROM accepted WHERE day='2004-02-22'").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT count(*) FROM accepted WHERE home='cddd671095b3c' OR away='cddd671095b3c'").fetchone()[0],14)
            c.execute('DROP TABLE history_amended')
            c.execute('DROP TABLE amendments')
            c.execute("UPDATE accepted SET home_goals=9 WHERE day='1987-03-15'")
            with self.assertRaises(ValueError):
                hist.amend(c)
