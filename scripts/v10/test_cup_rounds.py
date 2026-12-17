"""The score feed distinguishes phases, two-leg ties and shootouts."""
import json
from pathlib import Path
import sys
import unittest

import duckdb
from free_sources import espn
from club_identity import Resolver
from cup_evidence import regulation_score

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'scripts/club_world'))
from ledger_sync import confirm_regulation

SOURCES = {s['id']:s for s in json.loads((ROOT/'config/club_sources.json').read_text())['sources']}
BRA = SOURCES['espn-bra.copa_do_brazil']
FIFA = SOURCES['espn-fifa.intercontinental_cup']


def match(source, phase, year=2026, country='Brazil', status='STATUS_FULL_TIME', **extra):
    teams = [dict(homeAway=side,team=dict(id=i,displayName=side),score='0')
             for i,side in enumerate(('home','away'),1)]
    comp = dict(competitors=teams,venue={'address':dict(country=country)},
                status={'type':dict(name=status,completed=status!='STATUS_SCHEDULED',
                                    state='pre' if status=='STATUS_SCHEDULED' else 'post')},
                details=[])
    comp.update(extra)
    e = dict(id='123',season=dict(year=year,slug=phase),competitions=[comp])
    return espn(dict(events=[e]),source)[0]


class KnockoutTests(unittest.TestCase):
    def test_brazil_format_change_applies_only_to_reviewed_stages(self):
        final=match(BRA,'final')
        self.assertEqual((final['leg'],final['round_name'],final['neutral']),(0,'Final',True))
        self.assertIsNone(match(BRA,'final',2025)['leg'])
        self.assertEqual(match(BRA,'fourth-round')['leg'],0)
        self.assertIsNone(match(BRA,'fifth-round')['leg'])
        self.assertIsNone(match({},'final')['leg'])
        self.assertEqual(match(BRA,'semifinals',leg={'value':1})['leg'],1)
        self.assertEqual(match(BRA,'final',leg={'value':2})['lifecycle'],'unresolved')
        self.assertEqual(match(BRA,'semifinals',leg={'value':1},notes=['2nd leg'])['lifecycle'],'unresolved')
        self.assertEqual(match(BRA,'final',notes=['Ahead on aggregate'])['lifecycle'],'unresolved')

    def test_fifa_qatar_stages_and_unplayed_final(self):
        self.assertEqual(FIFA['kind'],'intercontinental')
        self.assertEqual(FIFA['competition_key'],'public:fotmob-10703')
        for slug in ('second-round','playoff','final'):
            r=match(FIFA,slug,country='Qatar')
            self.assertEqual((r['leg'],r['neutral']),(0,True))
        self.assertFalse(match(FIFA,'first-round',country='Saudi Arabia')['neutral'])
        self.assertIsNone(match(FIFA,'unknown',country='Qatar')['leg'])
        self.assertEqual(match(FIFA,'final',country='Qatar',status='STATUS_SCHEDULED')['lifecycle'],'fixture')

    def test_third_country_single_final_has_no_nominal_home_advantage(self):
        resolver=Resolver.__new__(Resolver)
        resolver.clubs={1:dict(country='br'),2:dict(country='ar')}
        resolver.countries={'uruguay':'uy','brazil':'br','argentina':'ar'}
        game=dict(kind='continental',round_name='Final',home=1,away=2,leg=0)
        self.assertTrue(resolver.final_abroad(game,'Uruguay'))
        for site in ['Brazil','Argentina',None,'unknown']:
            self.assertFalse(resolver.final_abroad(game,site))
        for delta in [dict(leg=2),dict(round_name='Semifinal'),dict(kind='league')]:
            self.assertFalse(resolver.final_abroad(dict(game,**delta),'Uruguay'))

    def test_goal_clock_and_separate_penalty_totals(self):
        g=lambda team,clock,shootout=False:dict(scoringPlay=True,scoreValue=1,shootout=shootout,
                                                team=dict(id=team),clock=dict(displayValue=clock))
        r=dict(home_id='1',away_id='2',leg=2,status='P',home_goals=2,away_goals=1,aggregate_before_home=-1)
        details=[g(1,"16'"),g(2,"55'"),g(1,"76'"),g(2,"91'",True)]
        self.assertEqual(regulation_score(r,details),[2,1])
        self.assertIsNone(regulation_score(r,details[1:]))
        self.assertIsNone(regulation_score(dict(r,aggregate_before_home=0),details))
        self.assertIsNone(regulation_score(dict(r,leg=None),details))
        e=dict(r,status='E',leg=0)
        self.assertEqual(regulation_score(e,[g(1,"1'"),g(2,"90'+4'"),g(1,"111'")]),[1,1])
        self.assertEqual(regulation_score(dict(r,leg=0,home_goals=0,away_goals=0),[g(2,"120'",True)]),[0,0])

    def test_only_matching_regulation_evidence_enters_world_ratings(self):
        fact=dict(ref='espn-cup:55',day='2026-12-12',home='a',away='b',hg=0,ag=0,
                  status='P',leg=0,before=None,goals=[0,0])
        variants=[{},dict(day='2026-12-11'),dict(home='b'),dict(hg=1),dict(status='E'),
                  dict(leg=2),dict(goals=[1,1]),dict(ref='espn-cup:56')]
        with duckdb.connect() as con:
            con.execute("""CREATE TABLE incoming AS SELECT CAST(i AS VARCHAR) match_id,'espn-cup:55' source_ref,
                DATE '2026-12-12' AS day,'a' AS home,'b' AS away,0 home_goals,0 away_goals,
                'P' status,0 leg,NULL::INT aggregate_before_home,NULL::INT aggregate_after_home,
                'v10-live' AS source FROM range(?) t(i)""",[len(variants)])
            confirm_regulation(con,{str(i):dict(fact,**v) for i,v in enumerate(variants)})
            self.assertEqual(con.execute("SELECT match_id,outcome_90 FROM live_regulation").fetchall(),[('0',1)])

    def test_confirmed_shootout_uses_exact_pre_redirect_participants(self):
        fact = dict(ref='espn-cup:55', day='2026-03-12', home='tuna', away='juventude',
                    hg=1, ag=1, status='P', leg=0, before=None, goals=None,
                    kicks=[1,4], phase_outcome=1)
        variants = [{}, dict(home='wrong'), dict(away='after_redirect'),
                    dict(phase_outcome=0), dict(kicks=[4,4]), dict(ref='espn-cup:56'),
                    dict(leg=1), dict(day='2026-03-13'), dict(ag=2), dict(kicks=[])]
        with duckdb.connect() as con:
            con.execute("""CREATE TABLE evidence_sides AS
                SELECT CAST(i AS VARCHAR) match_id,'espn-cup:55' source_ref,
                DATE '2026-03-12' AS day,'tuna' AS home,'juventude' AS away,
                1 home_goals,1 away_goals,'P' status,0 leg,NULL::INT aggregate_before_home,
                NULL::INT aggregate_after_home,'v10-live' AS source FROM range(?) t(i)""",
                        [len(variants)])
            confirm_regulation(con, {str(i):dict(fact, **v) for i,v in enumerate(variants)},
                               before_alias=True)
            self.assertEqual(con.sql('SELECT match_id,outcome_90 FROM live_regulation').fetchall(),
                             [('0',1)])

    def test_only_reviewed_argentina_extra_time_overrides_generic_final(self):
        from reconcile_sources import CORE, reviewed_phase_conflict
        from cup_evidence import phase_outcome
        e = dict(provider='espn', id='401871437', leg=0, home_id='5', away_id='10',
                 date='2026-05-09', home_goals=2, away_goals=3, status='E',
                 lifecycle='result', kind='league', neutral=False,
                 raw_status=dict(name='STATUS_FINAL_AET', completed=True))
        score = {k:e.get(k) for k in CORE}
        def pair(event, other, provider='fotmob-112'):
            return [(provider, {}, other),('espn-arg.1', event, score)]
        final = dict(score, status='F')
        self.assertTrue(reviewed_phase_conflict(pair(e, final)))
        self.assertEqual(phase_outcome(e), 1)
        for change in (dict(id='27'),dict(date='2026-05-10'),dict(home_id='10'),
                       dict(leg=1),dict(home_goals=3),dict(raw_status={})):
            self.assertFalse(reviewed_phase_conflict(pair(dict(e, **change), final)))
        self.assertFalse(reviewed_phase_conflict(pair(e,dict(final,away_goals=4))))
        self.assertFalse(reviewed_phase_conflict(pair(e,dict(final,neutral=True))))
        self.assertFalse(reviewed_phase_conflict(pair(e,final,'other')))
