"""Regression tests for the league correction and its publication boundaries."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from league_calibration import Calibration
from league_layer import attach, browser_inputs, evolve, read_basis, update_evidence, STAMP, FEED
from region_fit import INDEX, probabilities
from world_model import Current, day_number


def observation(**fields):
    r = dict(hl='x', al='y', mean=60., variance=2844., y=0,
             origin='2026-01-01', day='2026-01-10')
    return {**r, **fields}


class LeagueLayer(unittest.TestCase):
    def setUp(self):
        self.adj = Calibration(['x','y','z'], 15., 3., '2026-01-01')
        self.rows = [observation(), observation(hl='y',al='z',mean=-15.,y=1)]
        self.packet = dict(state=self.adj.packed(),rows=self.rows,through='2026-01-10')

    def test_strict_dates_and_domestic_exclusion(self):
        before = evolve(self.packet, [], '2026-01-10')
        np.testing.assert_array_equal(before.mean, 0)
        after = evolve(self.packet, [], '2026-01-11')
        self.assertGreater(after.mean[0], after.mean[1])
        with self.assertRaises(ValueError):
            self.adj.assimilate(self.rows, '2026-01-10')
        with self.assertRaises(ValueError):
            self.adj.assimilate([observation(al='x')], '2026-01-11')
        with self.assertRaises(ValueError):
            evolve(self.packet, [observation(origin='2026-01-11')], '2026-01-12')
        with self.assertRaises(ValueError):
            after.advance('2026-01-09')

    def test_batch_is_independent_of_order_and_side(self):
        u = Calibration.load(self.adj.packed())
        v = Calibration.load(self.adj.packed())
        u.assimilate(self.rows,'2026-01-11')
        swapped = [dict(r, hl=r['al'],al=r['hl'],mean=-r['mean'],y=2-r['y']) for r in self.rows[::-1]]
        v.assimilate(swapped,'2026-01-11')
        np.testing.assert_allclose(u.mean,v.mean,atol=1.e-12)
        np.testing.assert_allclose(u.cov,v.cov,atol=1.e-12)
        self.assertGreater(u.cov[0,1],0.)
        p,_,_ = u.forecast([0,2],[2,0],np.array([3.,-3.]),np.array([4.,4.]))
        np.testing.assert_allclose(p[0],p[1,::-1],atol=1.e-12)

    def test_zero_scale_and_unseen_system(self):
        adj = Calibration(['x','y'],0.,1.,'2026-01-01')
        adj.assimilate(self.rows,'2026-02-01')
        p,_,_ = adj.forecast([1],[2],np.array([30.]),np.array([100.]))
        np.testing.assert_array_equal(p,probabilities(30.,100.))
        self.adj.add(['w','x','w'])
        self.assertEqual(self.adj.names,['x','y','z','w'])
        self.assertEqual(self.adj.mean[-1],0.)
        self.assertEqual(self.adj.cov[-1,-1],225.)

    def test_domestic_cancellation_and_browser_covariance(self):
        obj = Current.__new__(Current)
        obj.through = '2026-01-10'
        obj.cut = day_number(obj.through)
        obj.codes = np.array(['a','b','c'])
        obj.ids = {code:i for i,code in enumerate(obj.codes)}
        obj.mean = np.array([4.,6.,13.])
        obj.last = np.array([obj.cut]*3)
        obj.draws = np.random.default_rng(7).normal(size=(128,3))
        adj = evolve(self.packet,[],'2026-01-11')
        system = dict(a='x',b='x',c='y')
        out = attach(obj,system,adj)
        np.testing.assert_array_equal(obj.mean,[4.,6.,13.])
        args = (['a','b'],['b','c'],[obj.through]*2,[0,0])
        m,v = obj.contrast(*args)
        u,w = out.contrast(*args)
        dm,dv = adj.contrast([0,0],[0,1])
        np.testing.assert_allclose([u,w],[m+dm,v+dv],atol=1.e-12)
        np.testing.assert_allclose([u[0],w[0]],[m[0],v[0]],atol=1.e-12)
        reg = np.eye(len(INDEX))*23.
        table = [dict(strength_region='Europe')]*3
        base,group,c = browser_inputs(out,table,reg)
        np.testing.assert_array_equal(base,obj.draws)
        self.assertEqual(group,[0,0,1])
        self.assertAlmostEqual(c[0,0]+c[1,1]-2*c[0,1],dv[1])
        with self.assertRaises(ValueError):
            attach(obj,system,self.adj)

    @patch('league_layer.database_rows')
    def test_future_updates_reuse_forecasts_and_hold_uncertain_results(self,fetch):
        g = dict(match_id='k',day='2026-01-12',home='a',away='b',competition='Cup',
                 copies=1,outcome=2,status='F',basis=None,advantage=0)
        fetch.return_value = [g,dict(g,match_id='p',status='P'),dict(g,match_id='d',copies=2),
                              dict(g,match_id='v',advantage=None)]
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            row = observation(**{k:g[k] for k in ('match_id','day','home','away','competition','advantage')})
            row['origin'] = '2026-01-11'
            (d/FEED).write_text(json.dumps(dict(basis=STAMP,through=g['day'],rows=[row])))
            snaps = [(d,dict(through=g['day']))]
            packet = update_evidence(None,g['day'],{},snaps,self.packet)
            self.assertEqual(packet['rows'], [dict(row,y=2)])
            self.assertEqual(len(packet['held']),3)
            fetch.return_value = [dict(g,advantage=80)]
            self.assertEqual(update_evidence(None,g['day'],{},snaps,self.packet)['rows'],[])
            fetch.return_value = [g]
            (d/FEED).unlink()
            packet = update_evidence(None,g['day'],{},snaps,self.packet)
            self.assertFalse(packet['rows'])
            self.assertEqual(packet['held'],[['k','no earlier club fit']])

    def test_release_checkpoint(self):
        basis = read_basis()
        self.assertEqual(basis['earlier']+len(basis['rows']),49620)
        self.assertLess(basis['selected_through'],'2017-01-01')
        self.assertTrue(all(r['origin']<=r['day']<=basis['through'] for r in basis['rows']))
        adj = evolve(basis,[],'2026-12-28')
        self.assertAlmostEqual(adj.mean.sum(),0.,places=7)
        self.assertGreater(np.linalg.eigvalsh(adj.cov).min(),0.)


if __name__ == '__main__':
    unittest.main()
