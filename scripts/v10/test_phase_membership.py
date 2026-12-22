"""Regression cases for reviewed final phases and Brazilian registrations."""
from datetime import date
import unittest

import duckdb

from club_identity import Resolver
from competition_members import BRAZIL
from cup_evidence import checked_scores, phase_outcome


def knockout(**change):
    row=dict(id='41',provider='fotmob',date='2026-10-28',status='P',lifecycle='result',
             leg=0,kind='domestic_cup',home=1,away=2,home_goals=1,away_goals=1,round_name='1',
             raw_status=dict(started=True,finished=True,cancelled=False,awarded=False,
                             scoreStr='1 - 1',reason=dict(short='Pen',longKey='afterpenalties')))
    return dict(row,**change)


class PhaseAndRegistrationTests(unittest.TestCase):
    def test_spanish_first_round_extra_time(self):
        # https://www.laliga.com/partido/temporada-2025-2026-copa-del-rey-ud-poblense-ce-sabadell-3
        row=knockout(id='4996012',date='2025-10-29',status='E',away_goals=2)
        row['raw_status'].update(scoreStr='1 - 2',reason=dict(short='AET',longKey='afterextra'))
        self.assertEqual(phase_outcome(row,'fotmob-138'),1)
        for change in (dict(round_name='semifinals'),dict(leg=2),dict(status='P'),dict(away_goals=1)):
            self.assertIsNone(phase_outcome(dict(row,**change),'fotmob-138'))

    def test_strict_phase_marker(self):
        row=knockout()
        self.assertEqual(phase_outcome(row,'fotmob-132'),1)
        self.assertIsNone(phase_outcome(row,'fotmob-99999'))
        for fields in (dict(cancelled=True),dict(started=False),dict(finished=False),dict(awarded=True),
                       dict(scoreStr='4 - 3'),dict(reason={}),dict(reason=dict(short='Pen',longKey='afterextra'))):
            self.assertIsNone(phase_outcome(knockout(raw_status=dict(row['raw_status'],**fields)),'fotmob-132'))
        for fields in (dict(lifecycle='fixture'),dict(status='E'),dict(leg=None),dict(leg=1),dict(home_shootout=3),
                       dict(leg=2),dict(round_name='unreviewed'),dict(home_goals=0),dict(date='2028-04-04')):
            self.assertIsNone(phase_outcome(knockout(**fields),'fotmob-132'))

    def test_prior_leg_controls_outcome_without_inventing_goals_or_kicks(self):
        event=knockout(leg=2,aggregate_before_home=-1,aggregate_after_home=0,home_goals=2,kind='league')
        event['raw_status']['scoreStr']='2 - 1'
        def check():
            return checked_scores([('fotmob-9464',event)],con)
        with duckdb.connect() as con:
            con.execute("""CREATE TABLE clubs AS SELECT 1 club,'a' code UNION ALL SELECT 2,'b'""")
            con.execute("""CREATE TABLE matches AS SELECT 'second' match_id,'fotmob-9464:41' source_ref,
                DATE '2026-10-28' AS day,1 home,2 away,2 home_goals,1 away_goals,'P' status,2 leg,
                -1 aggregate_before_home,0 aggregate_after_home,'v10-live' AS source,'d' competition_key,
                'tie' tie_key,2026 season""")
            self.assertEqual(check(),{})
            con.execute("""INSERT INTO matches VALUES ('first','fotmob-9464:40','2026-10-21',2,1,1,0,
                           'F',1,0,1,'v10-live','d','tie',2026)""")
            fact=check()['second']
            self.assertEqual((fact['phase_outcome'],fact['first_leg'],fact['goals'],fact['kicks']),(0,'first',None,None))
            for change in ("home_goals=2","day='2026-10-29'","tie_key='other'","leg=0","home=1","season=2025"):
                con.execute('BEGIN')
                con.execute('UPDATE matches SET '+change+" WHERE match_id='first'")
                self.assertEqual(check(),{})
                con.execute('ROLLBACK')

    def test_state_entry_is_explicit_and_year_scoped(self):
        tiers=BRAZIL['divisions']
        member=[code for group in tiers.values() for code in group]
        self.assertEqual([len(tiers[str(i)]) for i in range(1,5)],[20,20,20,96])
        self.assertEqual(len(set(member)),156)
        self.assertTrue(set(member).isdisjoint(BRAZIL['state_only']))
        self.assertIn('c77afd8621be6',BRAZIL['state_only'])  # Primavera SP
        self.assertIn('c257ed1a72e68',tiers['4'])             # Primavera MT
        r=Resolver.__new__(Resolver)
        r.tiers={1:[(date(2025,2,1),3)]}
        r.season_tiers={(1,2026):None}
        self.assertIsNone(r.tier(1,date(2026,1,31),dict(kind='state')))
        self.assertEqual(r.tier(1,date(2025,9,10),dict(kind='domestic_cup')),3)
        self.assertEqual(r.tier(1,date(2026,1,31),dict(kind='league',tier=2)),2)
        with self.assertRaises(ValueError):
            r.tier(2,date(2026,1,31),dict(kind='state'))
