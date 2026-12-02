import random
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1] / 'peakcode'))
from match_network import members, support


def exhaustive(n, records):
    edges = {tuple(sorted((a,b))) for _,a,b,_ in records}
    intl = {tuple(sorted((a,b))) for _,a,b,inter in records if inter}
    def components(removed):
        adjacent = [set() for _ in range(n)]
        for a,b in edges - {removed}:
            adjacent[a].add(b); adjacent[b].add(a)
        groups = {}
        for v in range(n):
            if v in groups: continue
            seen={v}; queue=[v]
            while queue:
                for w in adjacent[queue.pop()] - seen:
                    seen.add(w); queue.append(w)
            groups.update((w,seen) for w in seen)
        return groups
    stable=components(None)
    for e in edges:
        after=components(e)
        stable={k:group & after[k] for k,group in stable.items()}
    eligible=set()
    for group in stable.values():
        ties=[set(e) for e in intl if set(e)<=group]
        if any(t.isdisjoint(u) for t in ties for u in ties):
            eligible.add(tuple(sorted(group)))
    return set(min(eligible,key=lambda x:(-len(x),x[0]))) if eligible else set()


class TestPeakNetwork(unittest.TestCase):
    def setUp(self):
        self.work=tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)

    def run_network(self,n,rows,dates,window):
        rows=sorted(rows)
        d,h,a,i=zip(*rows)
        result=support(Path(self.work.name),n,np.array(dates),d,h,a,i,window)
        return [set(np.flatnonzero(members(row,np.arange(n)))) for row in result]

    def test_paths_and_expiry(self):
        # Two domestic triangles, two independently played interregional ties,
        # one one-opponent visitor who played a return leg, and isolated domestic teams.
        rows=[(1,0,1,0),(1,1,2,0),(1,2,0,0),(1,3,4,0),(1,4,5,0),(1,3,5,0),
              (2,0,3,1),(3,3,0,1),(4,1,4,1),(4,2,6,0),(5,6,2,0),
              (4,7,8,0),(4,8,9,0),(4,7,9,0)]
        dates=[1,2,3,4,5,6]
        self.assertEqual(self.run_network(10,rows,dates,5),
                         [set(),set(),set(),set(range(6)),set(range(6)),set()])

    def test_one_club_cannot_supply_both_interregional_links(self):
        rows=[(1,i,j,int(i==0 and j>2)) for i in range(6) for j in range(i+1,6)]
        self.assertEqual(self.run_network(6,rows,[1],3),[set()])

    def test_domestic_games_do_not_create_international_evidence(self):
        rows=[(1,i,j,0) for i in range(8) for j in range(i+1,8)]
        self.assertEqual(self.run_network(8,rows,[1],5),[set()])

    def test_matches_bruteforce_after_every_pair_is_removed(self):
        rng=random.Random(17813)
        for _ in range(16):
            rows=[]
            for day in range(1,15):
                for _ in range(rng.randrange(2,9)):
                    a,b=rng.sample(range(12),2)
                    rows.append((day,a,b,int(rng.random()<.23)))
            dates=list(range(1,18))
            expected=[exhaustive(12,[r for r in rows if d-6<r[0]<=d]) for d in dates]
            self.assertEqual(self.run_network(12,rows,dates,6),expected)


if __name__=='__main__': unittest.main()
