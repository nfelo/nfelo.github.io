"""Regression cases for season-specific format changes and missing entrants."""
from datetime import date
import unittest

from test_cup_rounds import match, SOURCES
from free_sources import espn_tie
from club_identity import Resolver
from competition_members import REVIEW


class CompetitionMembershipTests(unittest.TestCase):
    def test_argentine_draw(self):
        src = SOURCES['espn-arg.copa']
        for stage in ('round-of-64', 'round-of-16', 'quarterfinals', 'semifinals', 'final'):
            r = match(src, stage, country='Argentina')
            self.assertEqual((r['leg'], r['neutral']), (0, True))
        self.assertIsNone(match(src, 'quarterfinals', year=2025).get('leg'))
        self.assertEqual(match(src, 'semifinals', leg=2)['lifecycle'], 'unresolved')

    def test_asian_hub_does_not_consume_eastern_legs(self):
        src = SOURCES['espn-afc.champions']
        row = dict(season=2025, notes=[], kickoff='2026-04-13T15:00Z', venue_country='Saudi Arabia')
        espn_tie(row, src, 'round-of-16')
        self.assertEqual((row['leg'], row['central_host']), (0,'Saudi Arabia'))
        east = dict(season=2025, notes=[], kickoff='2026-03-11T08:00Z', venue_country='Japan', leg=2)
        espn_tie(east, src, 'round-of-16')
        self.assertEqual(east['leg'], 2)
        self.assertNotIn('central_host', east)
        with self.assertRaises(ValueError):
            espn_tie(dict(row, home_aggregate=2), src, 'round-of-16')
        self.assertIsNone(match(SOURCES['espn-bra.camp.paulista'], 'finals').get('leg'))

    def test_division_is_scoped(self):
        r = Resolver.__new__(Resolver)
        r.tiers = {}
        r.season_tiers = {(8, 2026): 4}
        cup = {'kind':'domestic_cup'}
        self.assertEqual(r.tier(8, date(2026,1,1), cup), 4)
        for k, day in [(8,date(2025,12,31)),(8,date(2027,1,1)),(9,date(2026,2,1))]:
            with self.assertRaisesRegex(ValueError, 'unknown_current_tier'):
                r.tier(k, day, cup)
        r.tiers = {8:[(date(2026,3,1),3)]}
        self.assertEqual(r.tier(8, date(2026,3,2), cup), 3)

    def test_distinct_entrant_identifiers(self):
        for key in ('espn','fotmob'):
            self.assertEqual(len(REVIEW['entries']), len({m[key] for m in REVIEW['entries']}))

    def test_only_two_verified_senior_games_change_identity(self):
        from competition_members import confirmed_castanhal
        e = dict(id='401858660', home_id='19962', away_id='3448', lifecycle='result',
                 kickoff='2026-02-25T18:30Z',home_goals=1,away_goals=1)
        self.assertTrue(confirmed_castanhal(e))
        for change in (dict(id='100'), dict(home_goals=0), dict(away_id='456'), dict(lifecycle='fixture')):
            self.assertFalse(confirmed_castanhal(dict(e, **change)))

    def test_state_tournaments_and_senior_identities(self):
        for state in ('carioca','gaucho','mineiro','paulista'):
            self.assertEqual(SOURCES['espn-bra.camp.'+state]['kind'],'state')
        from team_review import REVIEW as identities
        registrations = {r['espn']:r for r in identities['splits'] if 'espn' in r}
        self.assertEqual(registrations['131683']['fotmob'], '198608')
        self.assertNotEqual(registrations['131683']['code'], registrations['131683']['former'])

    def test_outcome_from_confirmed_phase_only(self):
        from cup_evidence import phase_outcome
        r = dict(leg=0, home_goals=1, away_goals=1, home_shootout=4, away_shootout=5,
                 kind='domestic_cup', status='P', lifecycle='result',
                 raw_status=dict(name='STATUS_FINAL_PEN', completed=True))
        self.assertEqual(phase_outcome(r), 1)
        self.assertEqual(phase_outcome(dict(r,leg=2,aggregate_before_home=-1,home_goals=2)), 0)
        self.assertEqual(phase_outcome(dict(r,leg=2,aggregate_before_home=1,away_goals=2)), 2)
        for change in (dict(leg=None),dict(leg=1),dict(home_goals=0),dict(leg=2),
                       dict(home_shootout=5),dict(raw_status={}),dict(kind='league')):
            self.assertIsNone(phase_outcome(dict(r,**change)))
        et = dict(r,status='E',home_goals=2,raw_status=dict(name='STATUS_FINAL_AET',completed=True))
        self.assertEqual(phase_outcome(et), 1)
        self.assertIsNone(phase_outcome(dict(et,leg=2,aggregate_before_home=-3)))

    def test_confederation_cup_name_is_event_scoped(self):
        from competition_members import rouge_side
        e = dict(id='401909443', home_id='133118', away_id='8062', lifecycle='result',
                 kickoff='2026-09-13T14:30Z',home_goals=0,away_goals=2)
        self.assertEqual(rouge_side(e),'home')
        self.assertIsNone(rouge_side(dict(e,id='1234')))
        self.assertIsNone(rouge_side(dict(e,away_id='456')))
