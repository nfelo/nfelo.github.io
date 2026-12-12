"""Provider retirement, scheduled round context and public league pages."""
from datetime import date
import json
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import Mock, patch

from club_identity import Resolver
from free_sources import espn, gsa
from free_update import collect, replacement_routes, prefer_live_schedules
from wider_sources import prioritise_rounds, collect_gsa
import v10_live as live


def match(panel):
    return f'''<a data-match_id="111"><p>05.12.2026</p>
        <img alt="logo of KF Tirana" src="https://www.dsg-images.com/sport_entity/50x50/286.png"/>
        <div class="gsa-match-row__score">{panel}</div>
        <img alt="logo of KF Laçi" src="https://dsg-images.com/clubs/50x50/808.png"/>
        </a>'''


class ReplacementTests(unittest.TestCase):
    def test_config_inherits_exact_reviewed_league(self):
        config=json.loads((Path(__file__).resolve().parents[2]/'config/club_sources.json').read_text())
        self.assertTrue(config['fotmob_archive_only'])
        routes=list(replacement_routes(config['sources'],config['league_replacements']))
        israel=next(x for x in routes if x['id']=='gsa-80377')
        self.assertEqual((israel['country'],israel['tier'],israel['replaces']),('Israel',1,'fotmob-127'))
        with self.assertRaises(ValueError):
            list(replacement_routes(config['sources'],{'fotmob-42':[israel['url']]}))

    def test_archived_routes_are_not_refetched_or_redated(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            db=live.state_db(root)
            stamp='2026-11-30T17:29:48+00:00'
            db.execute('CREATE TABLE raw_routes(source TEXT PRIMARY KEY,payload TEXT,checked_at TEXT)')
            db.execute('INSERT INTO raw_routes VALUES(?,?,?)',('fotmob-127','[]',stamp))
            db.commit()
            db.close()
            live.atomic(root/'current.json',{'input':'unused'})
            cfg=dict(fotmob_archive_only=True,sources=[dict(id='fotmob-127',kind='league',
                competition='League',provider='fotmob',provider_id='127')])
            fetcher=Mock(requests=0,unchanged=0)
            with patch('free_update.Resolver') as resolver:
                resolver.return_value.clubs={}
                _,health,report=collect(root,cfg,date(2026,12,12),fetcher)
            fetcher.get.assert_not_called()
            fetcher.text.assert_not_called()
            self.assertEqual((health[0]['status'],health[0]['last_success']),('archived',stamp))
            self.assertEqual(report['http_requests'],0)

    def test_scores_and_times_are_distinct(self):
        for panel,expect in [
            ('<div class="gsa-match-played"><div>3</div> : <div>1</div></div>','result'),
            ('<p>13:30</p>','fixture'),('<p>25:00</p>','unresolved'),
            ('<p>2:1</p>','unresolved'),('<p>Postp.</p>','unresolved'),
            ('<div class="gsa-match-played">3:1</div><p>AWD</p>','unresolved'),
            ('<div class="gsa-match-played">1:1</div><p>PSO</p>','unresolved')]:
            row=gsa(match(panel),{'kind':'league','season_year':2027})[0]
            self.assertEqual((row['home_id'],row['away_id'],row['season']),('286','808',2027))
            self.assertEqual(row['lifecycle'],expect)
            self.assertEqual(row['home_goals'],3 if expect=='result' else None)

    def test_current_page_and_recent_rounds_precede_backfill(self):
        keys=['10_'+str(i) for i in range(1,20)]
        page='<div data-competition_id="1" data-current="10_14" data-weeks="{}"></div>'
        first=prioritise_rounds(page,'1',keys,{},4)
        self.assertEqual(first,['10_13','10_12','10_15','10_11'])
        second=prioritise_rounds(page,'1',keys,dict.fromkeys(first,'earlier'),4)
        self.assertIn('10_1',second)
        self.assertIn('10_13',second)
        self.assertNotIn('10_14',second)

    def test_earlier_final_survives_reversion_to_a_clock(self):
        page='<div data-competition_id="1">'+match('<p>19:00</p>')+'</div>'
        source=dict(id='gsa-1',provider_id='1',kind='league',url='https://example.org/2026/1',replaces='fotmob-1')
        prior=gsa(match('<div class="gsa-match-played">2:0</div>'),source)
        with sqlite3.connect(':memory:') as db:
            rows=collect_gsa(source,Mock(text=Mock(return_value=page)),date(2026,12,6),db,prior)
        self.assertEqual(rows,prior)
        self.assertEqual(source['_warnings'][0]['error'],'prior_final_retained')

    def test_explicit_espn_stage_does_not_guess_a_knockout_leg(self):
        game=dict(id='2',season=dict(year=2026,slug='league-phase'),competitions=[dict(
            status=dict(type=dict(name='STATUS_FULL_TIME',completed=True)),
            competitors=[dict(homeAway=side,score='1',team=dict(id=i)) for i,side in enumerate(('home','away'))])])
        self.assertEqual(espn(dict(events=[game]),{})[0]['round_name'],'League Phase')
        game['season']['slug']='round-of-16'
        self.assertEqual(espn(dict(events=[game]),{})[0]['round_name'],'')

    def test_context_requires_exact_day_scope_order_and_unambiguous_round(self):
        resolver=Resolver.__new__(Resolver)
        resolver.bindings={(p,i):int(i) for p in ('fotmob','espn') for i in ('1','2')}
        original=dict(id='fotmob-42',provider='fotmob',competition_key='ucl',kind='continental')
        other=dict(original,id='espn-uefa.champions',provider='espn')
        f=dict(id='33',date_basis='provider_local_date',date='2026-12-08',home_id='1',
               away_id='2',round_name='6',leg=None,lifecycle='fixture')
        def resolve(archive,source=other,**extra):
            result=dict(f,lifecycle='result',round_name='',home_goals=3,away_goals=0)
            result.update(extra)
            resolver.link_rounds([(original,archive),(source,[result])])
            self.assertEqual(result['home_goals'],3)
            return result
        self.assertEqual(resolve([f])['round_source'],'fotmob-42:33')
        for held in (resolve([f],date='2026-12-09'),resolve([f],home_id='2',away_id='1'),
                     resolve([f],dict(other,competition_key='cup')),resolve([dict(f,leg=2)]),
                     resolve([f,f]),resolve([dict(f,round_name='Final')]),resolve([f],home_aggregate=2)):
            self.assertIsNone(held['leg'])

    def test_alias_requires_two_opponents_when_label_does_not_match(self):
        resolver=Resolver.__new__(Resolver)
        resolver.clubs={i:{'name':str(i)} for i in (1,2,3)}
        resolver.bindings={('fotmob',str(i)):i for i in (1,2,3)}
        resolver.bindings.update({('gsa','a'):2,('gsa','b'):3})
        resolver.db=Mock()
        archived=dict(id='fotmob-127',provider='fotmob')
        replacement=dict(id='gsa-test',provider='gsa',replaces=archived['id'])
        prior=[dict(lifecycle='fixture',home_id='1',away_id=str(i),date_basis='provider_local_date',
                    home_name='Name',away_name=str(i),date=f'2026-12-0{i}') for i in (2,3)]
        new=[dict(r,home_id='x',home_name='Different',away_id=i) for r,i in zip(prior,['a','b'])]
        resolver.link_replacements([(archived,prior),(replacement,new[:1])])
        self.assertNotIn(('gsa','x'),resolver.bindings)
        resolver.link_replacements([(archived,prior),(replacement,new)])
        self.assertEqual(resolver.bindings['gsa','x'],1)

    def test_archive_cannot_withdraw_or_duplicate_a_rescheduled_game(self):
        old=dict(date='2026-12-12',home=1,away=2,competition_key='k',kind='league',lifecycle='fixture')
        current=dict(old,date='2026-12-14')
        fixtures=[('fotmob-1',old),('gsa-1',current),('fotmob-1',dict(old,lifecycle='withdrawn')),
                  ('fotmob-1',dict(old,date='2027-02-14')),('fotmob-1',dict(old,competition_key='other'))]
        self.assertEqual(prefer_live_schedules(fixtures),[fixtures[1],fixtures[3],fixtures[4]])

    def test_reviewed_ids_do_not_overwrite_an_existing_identity(self):
        resolver=Resolver.__new__(Resolver)
        resolver.clubs={2:dict(code='a',country='wales',name='Test',club=2)}
        resolver.bindings={('espn','1'):3}
        resolver.db=Mock()
        entry=dict(code='a',country='wales',name='Test',espn='1',label='Test')
        with self.assertRaisesRegex(ValueError,'provider_identity_conflict'):
            resolver.review_ids([entry])
        with self.assertRaisesRegex(ValueError,'reviewed_club_changed'):
            resolver.review_ids([dict(entry,country='england')])

    def test_season_transition_keeps_the_last_populated_page(self):
        final=match('<div class="gsa-match-played">2:0</div>')
        base='https://globalsportsarchive.com/en/soccer/competition/test-'
        current=('<div class="gsa-comp-dropdown__list"><a href="'+base+'2027/2">2027</a></div>'
                 '<div data-competition_id="1">'+final+'</div>')
        good='<div data-competition_id="2">'+match('<p>18:00</p>').replace('05.12.2026','02.01.2027')+'</div>'
        for candidate,expected in [('<div>2027</div>','1'),(OSError('outage'),'1'),(good,'2')]:
            fetch=Mock()
            fetch.text.side_effect=[current,candidate]
            route=dict(id='gsa-1',provider_id='1',kind='league',url=base+'2026/1',replaces='fotmob-1')
            with sqlite3.connect(':memory:') as db:
                rows=collect_gsa(route,fetch,date(2026,12,12),db)
                self.assertEqual(db.execute('SELECT season FROM wider_seasons').fetchone()[0],expected)
                self.assertEqual(rows[0]['lifecycle'],'result' if expected=='1' else 'fixture')

    def test_provider_affixes_stay_scoped_to_dated_league_matching(self):
        from club_identity import scoped_label, norm
        for old,new in [('Al-Adalah','Al Adalah Saudi Club'),('Hà Nội FC','CLB Hà Nội'),('Ararat Armenia','Ararat-Armenia FA')]:
            self.assertEqual(scoped_label(old),scoped_label(new))
            self.assertNotEqual(norm(old),norm(new))
