"""Regression tests for stage boundaries, the neutral Saudi draw and stale results."""
from datetime import datetime, date, timedelta, timezone
from unittest import TestCase
from unittest.mock import Mock
from cup_brackets import bracket, hong_kong_draw
from free_update import refresh_due
from test_cup_rounds import match, SOURCES


class CupRefreshTests(TestCase):
    def test_hong_kong_edition_rechecks_archived_result_and_venue(self):
        row=dict(provider='fotmob',id='4882745',season=2025,date='2025-08-19',
                 kickoff='2025-08-19T12:00:00Z',home_id='101918',away_id='8577',
                 home_goals=2,away_goals=1,status='F',leg=None,neutral=False,
                 raw_status=dict(scoreStr='2 - 1',finished=True,cancelled=False,awarded=False),
                 lifecycle='unresolved',reasons=['knockout_leg_context_missing'])
        result,=hong_kong_draw([row])
        self.assertEqual((result['neutral'],result['central_host'],result['leg'],result['lifecycle']),
                         (True,'Hong Kong',0,'result'))
        for change in (dict(leg=2),dict(id='6456725'),dict(date='2026-12-19'),dict(away_goals=2),
                       dict(away_id='2530'),dict(reasons=['wrong_identity']),dict(venue_country='Kuwait')):
            self.assertFalse(list(hong_kong_draw([dict(row,**change)])))

    def test_single_leg_stages_are_scoped(self):
        for route,stage in [('eng.league_cup','quarterfinals'), ('esp.copa_del_rey','round-of-32'),
                            ('ger.dfb_pokal','round-of-16'), ('ita.coppa_italia','round-of-16'),
                            ('fra.coupe_de_france','round-of-64'),('sco.cis','semifinals')]:
            with self.subTest(route=route):
                source=SOURCES['espn-'+route]
                self.assertEqual(match(source,stage)['leg'],0)
                self.assertIsNone(match(source,stage,2024)['leg'])
                self.assertEqual(match(source,stage,leg=2)['lifecycle'],'unresolved')
                self.assertEqual(match(source,stage,notes=['ahead on aggregate'])['lifecycle'],'unresolved')
        for route in ['esp.copa_del_rey','eng.league_cup','por.taca.portugal','ita.coppa_italia']:
            source=SOURCES['espn-'+route]
            self.assertIsNone(match(source,'semifinals')['leg'])
            self.assertEqual(match(source,'semifinals',leg=1)['leg'],1)
        self.assertTrue(match(SOURCES['espn-eng.fa'],'semifinals')['neutral'])

    def test_checked_draw_survives_feed_outage(self):
        source=SOURCES['gsa-81669'].copy()
        rows=bracket(source,Mock(text=Mock(side_effect=TimeoutError())),date(2026,12,22),[])
        self.assertEqual([(v['date'],v['home_goals'],v['away_goals']) for v in rows],
                         [('2026-12-19',0,2),('2026-12-20',2,0),('2026-12-23',None,None)])
        self.assertTrue(all(v['leg']==0 and v['neutral'] and v['venue_country']=='Kuwait' for v in rows))
        self.assertEqual(rows[-1]['lifecycle'],'fixture')
        self.assertTrue(source['_retry'])

    def test_terminal_score_requires_matching_ordered_pair_and_day(self):
        def final(score,day=23,home='2176',when=23):
            page=f"""<a class="gsa-match-rounds-v2__match" href="/en/soccer/match/2026-12-{day}/final/4619097">
              <img src="/sport_entity/50x50/{home}.png" alt="logo of Al Ahli Saudi Club"/>
              <div><div class="gsa-match-played">{score}</div></div>
              <img src="/sport_entity/50x50/4453.png" alt="logo of Al Nassr Saudi Club"/></a>"""
            source=SOURCES['gsa-81669'].copy()
            return bracket(source,Mock(text=Mock(return_value=page)),date(2026,12,when),[])[-1]
        for row in [final('1 : 2',day=24),final('1 : 2',home='4453'),final('2 : 1',when=22),
                    final('1 : 1'),final('2 : 1 AET'),final('1 : 1 (5 : 4)')]:
            self.assertEqual(row['lifecycle'],'fixture')
        row=final('1 : 2')
        self.assertEqual((row['lifecycle'],row['home_goals'],row['away_goals']),('result',1,2))
        self.assertEqual(bracket(SOURCES['gsa-81669'].copy(),None,date(2026,12,24),[row])[-1],row)

    def test_scheduled_refresh_cannot_skip_evening_or_carry_overnight_cache(self):
        source=SOURCES['espn-eng.1']
        t=datetime(2026,12,21,14,45,tzinfo=timezone.utc)
        self.assertFalse(refresh_due(source,t,t+timedelta(hours=1)))
        self.assertTrue(refresh_due(source,t,t+timedelta(hours=8)))
        self.assertTrue(refresh_due(source,t+timedelta(hours=8),t+timedelta(hours=10)))
        self.assertTrue(refresh_due(dict(source,refresh_hours=2),t,t+timedelta(hours=2)))
