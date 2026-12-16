import json
import unittest
from datetime import date
from types import SimpleNamespace
from pathlib import Path

from club_identity import Resolver
from team_review import REVIEW, guard_competition_bindings, superseded


class TeamReview(unittest.TestCase):
    def test_welsh_cross_border_ids_are_distinct(self):
        cfg = json.loads((Path(__file__).resolve().parents[2]/'config/club_sources.json').read_text())
        ids = {r['name']:(r['espn'],r['fotmob']) for r in cfg['reviewed_provider_ids']
               if r['country']=='wales'}
        self.assertEqual(ids['Cardiff City'], ('347','8344'))
        self.assertEqual(ids['Swansea City'], ('318','10003'))
        self.assertEqual(ids['Wrexham FC'], ('352','9841'))

    def test_home_venue_only(self):
        r = SimpleNamespace(countries={}, clubs={1:dict(country='russia')},
            home_zones={1:REVIEW['home_zones']['c028939acd965']},
            country_zones={'russia':['Europe/Kaliningrad','Asia/Yekaterinburg']})
        e = dict(kickoff='2026-11-01T21:30:00Z')
        self.assertEqual(Resolver.local_day(r, e, {}, 1), date(2026,11,1))
        with self.assertRaisesRegex(ValueError,'ambiguous_physical_local_date'):
            Resolver.local_day(r, dict(e,neutral=True), {}, 1)

    def test_reserve_withdrawal_requires_matching_provider_id_score_date_and_parent(self):
        s = next(t for t in REVIEW['splits'] if t['name']=='Sevilla Atlético')
        clubs = {1:dict(club=1,code=s['former']), 2:dict(club=2,code=s['code']), 3:dict(club=3,code='other')}
        e = dict(id='1',lifecycle='result',date='2026-12-13',home_id=s['gsa'],home=2,away=3,
                 home_goals=1,away_goals=0,status='F')
        old = dict(e,day=date(2026,12,13),home=1,source='v10-live',source_ref='gsa-80500:1',match_id='x')
        def moved(event):
            return superseded([('gsa-80500',event)],clubs,{'x':old})
        self.assertEqual(moved(e),{'x'})
        for change in [dict(home_id='other'), dict(date='2026-12-10'), dict(away_goals=2),
                       dict(away=1), dict(lifecycle='unresolved')]:
            self.assertEqual(moved(dict(e, **change)),set())

    def test_sevilla_reserve_recovers_an_existing_fotmob_binding(self):
        team = next(t for t in REVIEW['splits'] if t['name']=='Sevilla Atlético')
        clubs = {1:dict(club=1,code='c3c9dba592610'),2:dict(club=2,code=team['code']),3:dict(club=3,code='other')}
        e = dict(id='42',lifecycle='result',date='2026-11-25',away_id='91431',home=3,away=2,
                 home_goals=1,away_goals=2,status='F')
        old = dict(e,day=date(2026,11,25),away=1,source='v10-live',source_ref='fotmob-9138:42',match_id='x')
        self.assertEqual(superseded([('fotmob-9138',e)],clubs,{'x':old}),{'x'})
        self.assertFalse(superseded([('fotmob-9138',dict(e,away_id='8302'))],clubs,{'x':old}))

    def test_badges_in_one_competition_cannot_collapse(self):
        resolver = SimpleNamespace(bindings={('gsa','a'):9,('gsa','b'):9,('gsa','c'):12})
        src = dict(provider='gsa',kind='league')
        rows = [dict(home_id=x,home_badge=x) for x in 'abc']
        guard_competition_bindings(resolver,[(src,rows)])
        self.assertEqual([bool(r.get('conflicting_team_ids')) for r in rows],[True,True,False])
        rows = [dict(home_id=x,home_badge=x) for x in 'ab']
        guard_competition_bindings(resolver,[(src,[r]) for r in rows])
        self.assertFalse(any(r.get('conflicting_team_ids') for r in rows))
