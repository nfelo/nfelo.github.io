"""Regressions for transient transport failures and overlapping provider identifiers."""
from datetime import date
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError

import v10_live as live
from club_identity import Resolver
from league_members import confirm_members, prepare_badges, scoped_key
from reconcile_sources import invalid_badge_matches
from wider_sources import collect_gsa, prioritise_rounds


class TransportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root/'objects').mkdir()
        db = live.state_db(root)
        self.addCleanup(db.close)
        self.fetcher = live.Fetcher(root, db)
        self.url = 'https://example.org/public/round'

    @patch('v10_live.time.sleep')
    @patch('v10_live.urllib.request.urlopen')
    def test_read_only_round_retries_both_connection_and_server_failure(self, send, sleep):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b'round 1'
        response.__enter__.return_value.headers = {}
        send.side_effect = [URLError(TimeoutError('handshake timeout')),
                            HTTPError(self.url,503,'Unavailable',{'Retry-After':'6'},None), response]
        self.assertEqual(self.fetcher.text(self.url, {'round':1}), 'round 1')
        self.assertEqual([c.args[0].data for c in send.call_args_list], [b'round=1']*3)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [1,6])
        self.assertEqual((self.fetcher.requests,self.fetcher.html_retries,self.fetcher.html_recovered),(3,2,1))

    @patch('v10_live.time.sleep')
    @patch('v10_live.urllib.request.urlopen')
    def test_permanent_errors_and_long_server_backoff_are_not_retried(self, send, sleep):
        for code in (401,403,404,429):
            send.side_effect = HTTPError(self.url,code,'stop',{'Retry-After':'3600'},None)
            with self.assertRaises(HTTPError):
                self.fetcher.text(self.url)
        self.assertEqual(self.fetcher.requests,4)
        sleep.assert_not_called()

    @patch('v10_live.time.sleep')
    @patch('v10_live.urllib.request.urlopen', side_effect=TimeoutError('timed out'))
    def test_retry_budget_is_finite_and_does_not_report_freshness(self, send, sleep):
        with self.assertRaises(TimeoutError):
            self.fetcher.text(self.url)
        self.assertEqual(self.fetcher.requests,3)
        self.fetcher.retry_seconds = 0
        with self.assertRaises(TimeoutError):
            self.fetcher.text(self.url)
        self.assertEqual((self.fetcher.requests,self.fetcher.html_recovered),(4,0))
        self.assertFalse(self.fetcher.connection.execute('SELECT 1 FROM requests').fetchone())

    def test_round_failures_do_not_block_new_weeks(self):
        keys=['1_'+str(n) for n in range(1,15)]
        page='<div data-current="1_8" data-weeks="{}" data-competition_id="1"/>'
        checked={k:'2026' for k in ('1_5','1_6','1_7','1_8','1_9')}
        selected=prioritise_rounds(page,'1',keys,checked,4)
        self.assertEqual(selected,['1_7','1_1','1_2','1_3'])


class MemberTests(unittest.TestCase):
    def test_badge_numbers_are_not_global_team_ids(self):
        resolver=Resolver.__new__(Resolver)
        resolver.db=sqlite3.connect(':memory:')
        self.addCleanup(resolver.db.close)
        resolver.db.execute('CREATE TABLE provider_clubs(provider,id,club,label,evidence,PRIMARY KEY(provider,id))')
        resolver.clubs={1:{'code':'s'}}
        resolver.bindings={}
        resolver.bind('gsa','12',1,'Team',{})
        resolver.by_date={'2026-01-01':[{'source_ref':'gsa-1:2'},{'source_ref':'gsa-2:2'}]}
        a=dict(id='2',home_id='12',home_name='Team')
        b=dict(id='2',home_id='12',home_name='Team II')
        prepare_badges(resolver,[({'id':'gsa-1','provider':'gsa'},[a]),({'id':'gsa-2','provider':'gsa'},[b])])
        self.assertEqual(resolver.bindings['gsa',a['home_id']],1)
        self.assertNotIn(('gsa',b['home_id']),resolver.bindings)
        self.assertEqual(b['rejected_badge_bindings'],{'home':1})
        self.assertEqual(resolver.by_date['2026-01-01'],[{'source_ref':'gsa-1:2'}])
        self.assertNotEqual(scoped_key('gsa-2','12','Team'),a['home_id'])

    def test_only_exact_wrongly_credited_event_is_quarantined(self):
        e=dict(id='44',rejected_badge_bindings={'away':5},away=7,date='2026-12-10',
               home_goals=3,away_goals=0,status='F')
        ref='gsa-1:44'
        mid='live_'+live.digest(ref.encode())[:27]
        row=dict(source='v10-live',source_ref=ref,away=5,day=date(2026,12,10),home_goals=3,away_goals=0,status='F')
        self.assertEqual(invalid_badge_matches([('gsa-1',e)],{mid:row}),{mid})
        for change in ({'source':'archive'},{'source_ref':'gsa-2:44'},{'away':7},{'home_goals':2},
                       {'day':date(2026,12,7)}):
            self.assertFalse(invalid_badge_matches([('gsa-1',e)],{mid:dict(row,**change)}))

    def test_membership_requires_two_distinct_confirmed_opponents(self):
        roster=[dict(archive=k,name=k,badge=k,label=k) for k in 'abc']
        old=[dict(home_id='a',home_name='a',away_id=k,away_name=k,id=k,status='F',lifecycle='result',
                  date='2026-04-0'+str(i+1),home_goals=2,away_goals=0) for i,k in enumerate('bc')]
        new=[dict(r,home_badge='a',away_badge=r['away_id']) for r in old]
        day=date(2026,4,30)
        self.assertEqual(set(confirm_members(roster,new,old,day)),{'a'})
        for variant in [dict(new[1],home_goals=1),dict(new[1],away_name='b'),
                        dict(new[1],status='P'),dict(new[1],lifecycle='fixture'),new[0]]:
            self.assertFalse(confirm_members(roster,[new[0],variant],old,day))
        self.assertFalse(confirm_members(roster,new,old,date(2026,4,1)))

    def test_member_manifest_is_one_to_one_and_has_valid_home_zones(self):
        from zoneinfo import ZoneInfo
        manifest=json.loads((Path(__file__).parent/'verified_members.json').read_text())
        for members in manifest.values():
            for field in ['badge','archive']:
                self.assertEqual(len(members),len({m[field] for m in members}))
            for member in members:
                if member.get('timezone'):
                    ZoneInfo(member['timezone'])
