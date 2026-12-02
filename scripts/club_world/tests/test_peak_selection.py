import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

kit = Path(__file__).resolve().parents[1]
for folder in ('peakcode','identity_repair/intercontinental','identity_repair','nfelo_review/club_network_research'):
    sys.path.insert(0, str(kit/folder))
from compute import references
from eligibility import rank, select


class TestPeakSelection(unittest.TestCase):
    def test_unsupported_leader_cannot_set_the_benchmark(self):
        clubs = np.repeat(np.arange(11), 2)
        days = np.tile([0,1], 11)
        dates = np.array([0,1])
        permitted = np.array([[False]*11, [True]*10+[False]])
        bits = np.packbits(permitted, axis=1, bitorder='little')
        strength = np.repeat(np.arange(11)*10., 2)
        strength[-2:] = 1000.
        co = references(days,clubs,strength,dates,bits)
        self.assertEqual(co.valid.tolist(), [False,True])
        self.assertEqual(set(co.cohorts[1]), set(range(10)))
        scores = strength-co.baseline(strength)[days]
        scores[~permitted[days,clubs]] = np.nan
        chosen=select(scores,np.full(22,20.),np.full(22,70),co)
        self.assertNotIn(10,chosen)
        self.assertEqual(set(chosen.values()),set(range(1,20,2)))

    def test_domestic_only_archive_returns_an_empty_world_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=Path(tmp)
            np.savez(w/'means.npz',mean=[np.nan,np.nan],days=[0,1],count=[55,56],
                     teams=[['club','Club','country']],signature='test',club=[0,0],dates=[0,1],
                     elite=np.full((2,10),-1,dtype=int))
            np.savez(w/'deviations.npz',signature='test',sd=[np.nan,np.nan],
                     half_sd=np.full((2,2),np.nan),bridge=[np.nan,np.nan])
            (w/'scope.json').write_text('{"first_comparison_date":null}')
            rank('1970-01-02',w)
            result=json.loads((w/'selected.json').read_text())
            self.assertEqual(result['top_twenty'],[])
            self.assertEqual(result['selected'],{})


if __name__=='__main__': unittest.main()
