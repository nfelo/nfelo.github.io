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
    largest = min(stable.values(), key=lambda group: (-len(group), min(group)))
    ties = [set(edge) for edge in intl if set(edge) <= largest]
    return largest if any(t.isdisjoint(u) for t in ties for u in ties) else set()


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

    def test_skip_smaller_group_during_loss_of_international_links(self):
        # Cycle A has five clubs. Cycle B has four and qualifies throughout.
        # At day 4 A's two interregional results expire, but its domestic cycle remains.
        a = [(2,i,(i+1)%5,0) for i in range(5)]
        b = [(2,5+i,5+(i+1)%4,int(i%2==0)) for i in range(4)]
        links = [(d,i,i+1,1) for d in (1,5) for i in (0,2)]
        # Refresh both cycles on day 5 so only A's international evidence lapses.
        rows = a+b+links+[(5,h,v,f) for _,h,v,f in a+b]
        self.assertEqual(self.run_network(9,rows,[2,3,4,5],3),
                         [set(range(5)),set(range(5)),set(),set(range(5))])

    def test_ties_use_club_order_before_checking_international_links(self):
        cycles = [(1,k+i,k+(i+1)%4,int(k==4 and i%2==0))
                  for k in (0,4) for i in range(4)]
        rows = cycles + [(2,0,1,1),(2,2,3,1)]
        self.assertEqual(self.run_network(8,rows,[1,2],3),[set(),set(range(4))])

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
