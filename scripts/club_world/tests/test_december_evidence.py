from pathlib import Path
import json
import sys
import unittest

import duckdb
import numpy as np
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from club_lineage import BR_STATE, BR_TIERS, brazil_membership, consolidate
from rank_ranges import ranking_ranges
from ledger_sync import historical_returns, link_duplicates


class CompetitionEvidence(unittest.TestCase):
    def test_only_unique_equivalent_results_become_aliases(self):
        for change in (None,"home_goals=3","leg=2","neutral=true","cross_border=true",
                       "status='P'","competition_key='different'","tie_key='tie'","multiple","two_new"):
            with self.subTest(change=change),duckdb.connect() as c:
                c.execute("""CREATE TABLE incoming AS SELECT 'new' match_id, DATE '2026-01-02' AS day,
                    'a' home,'b' away,'league' kind,1 home_goals,1 away_goals,false neutral,false cross_border,
                    'F' status,0 leg,NULL::VARCHAR tie_key,'v10-live' AS source,'ref' source_ref,
                    'Division' competition,'key' competition_key""")
                c.execute("CREATE TABLE seen AS SELECT * REPLACE('kept' AS match_id),false disputed FROM incoming")
                c.execute("CREATE TABLE additions AS SELECT * FROM incoming LIMIT 0")
                if change=='multiple':
                    c.execute("INSERT INTO additions SELECT * REPLACE('second' AS match_id) FROM incoming")
                elif change=='two_new':
                    c.execute("INSERT INTO incoming SELECT * REPLACE('second' AS match_id) FROM incoming")
                elif change:
                    c.execute("UPDATE incoming SET "+change)
                link_duplicates(c)
                self.assertEqual(c.sql('FROM duplicate_links').fetchall(),[] if change else [('new','kept')])

    def test_historical_review_needs_both_original_scores_and_club_ids(self):
        rows=json.loads((Path(__file__).resolve().parents[1]/'evidence/americas-returns.json').read_text())
        self.assertEqual(len(rows),5)
        with duckdb.connect() as c:
            c.execute("""CREATE TABLE accepted(match_id VARCHAR,day DATE,home VARCHAR,away VARCHAR,
                home_goals INT,away_goals INT,status VARCHAR,competition VARCHAR,leg INT,
                tie_key VARCHAR,aggregate_before_home INT,aggregate_after_home INT)""")
            for r in rows:
                f=r['first_leg']
                c.executemany("INSERT INTO accepted VALUES(?,?,?,?,?,?,?,?,0,NULL,NULL,NULL)",[
                    (f['id'],f['day'],r['away'],r['home'],*f['goals'],'F',r['competition']),
                    (r['match_id'],r['day'],r['old_home'],r['away'],*r['old_score'],r['old_status'],r['competition'])])
            c.execute('BEGIN')
            c.execute("UPDATE accepted SET home_goals=home_goals+1 WHERE status='F'")
            self.assertEqual(historical_returns(c),[])
            c.execute('ROLLBACK')
            self.assertEqual(len(historical_returns(c)),5)
            self.assertEqual(c.sql('SELECT count(DISTINCT tie_key) FROM accepted').fetchone()[0],5)
            self.assertEqual(c.sql("""SELECT home,home_goals,away_goals,leg,aggregate_after_home FROM accepted
                           WHERE day='2016-05-25'""").fetchone(),('v10n_0a342fb1281ddb6f7e959b02',2,1,2,0))
            self.assertEqual(historical_returns(c),[])

    def test_scoped_brazil_membership(self):
        with duckdb.connect() as c:
            c.execute('CREATE TABLE clubs(code VARCHAR,country VARCHAR,continent VARCHAR)')
            c.executemany("INSERT INTO clubs VALUES(?,'brazil','South America')",[(code,) for code in (
                'cfc8ac74427a8','cdeca9f1571a0','c77afd8621be6','c257ed1a72e68')])
            c.execute("""CREATE TABLE accepted(match_id VARCHAR,day DATE,home VARCHAR,away VARCHAR,
                home_tier INT,away_tier INT, home_goals INT,away_goals INT,status VARCHAR,kind VARCHAR,
                competition VARCHAR,leg INT,source_ref VARCHAR)""")
            c.executemany("INSERT INTO accepted VALUES(?,?,?,?,4,4,0,1,'F','domestic_cup','Cup',0,'p')",[
                ('archived','2025-01-01','cdeca9f1571a0','c77afd8621be6'),
                ('a','2026-03-01','cdeca9f1571a0','c77afd8621be6'),
                ('b','2026-03-02','c77afd8621be6','c257ed1a72e68'),
                ('future','2027-01-01','cdeca9f1571a0','c77afd8621be6')])
            consolidate(c)
            self.assertEqual(brazil_membership(c),2)
            self.assertEqual(c.sql('SELECT home,home_tier,away_tier FROM accepted ORDER BY day').fetchall(),
                   [('cdeca9f1571a0',4,4),('cfc8ac74427a8',2,None),
                    ('c77afd8621be6',None,4),('cdeca9f1571a0',4,4)])

    def test_shared_uncertainty_does_not_change_within_region_ranks(self):
        state=SimpleNamespace(mean=np.arange(20.,0.,-1),draws=np.ones((128,20))*100,
                 last=np.zeros(20),cut=0,through='2026-12-19',ids={str(i):i for i in range(20)})
        rows=[dict(code=str(i),strength_region='Europe',country='england') for i in range(20)]
        result=ranking_ranges(state,rows,np.zeros(6),np.eye(6)*1e5,256)
        self.assertEqual([r['rank_range'] for r in rows],[[i,i] for i in range(1,21)])
        self.assertEqual(result['counts']['england']['20']['range80'],[20,20])
        rows[-1]['strength_region']='South America'
        ranking_ranges(state,rows,np.zeros(6),np.eye(6)*1e5,256)
        self.assertEqual(rows[-1]['rank_range'],[1,20])
