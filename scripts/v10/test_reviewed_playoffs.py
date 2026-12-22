"""Leg order, aggregate signs, shoot-outs and conflicting French play-off scores."""
import unittest
from cup_evidence import phase_outcome
from reviewed_playoffs import apply, ESPN, FOT, NATIONAL


def event(source,key,date,h,a,hg,ag,**extra):
    base=dict(id=key,kind='playoff',competition='Playoffs',competition_key='fr',season=int(date[:4]),
              date=date,home_id=h,away_id=a,home=int(h),away=int(a),home_tier=2,away_tier=2,
              home_goals=hg,away_goals=ag,neutral=False,status='F',leg=0,lifecycle='result')
    return source,dict(base,**extra)


class PlayoffTests(unittest.TestCase):
    def test_pair_requires_both_legs_and_same_clubs(self):
        first = event(NATIONAL,'4790525','2025-05-20','4170','8311',1,3)
        last = event(NATIONAL,'4790526','2025-05-25','8311','4170',1,2)
        for change in [dict(home=55),dict(home_goals=3),dict(date='2025-05-26'),dict(status='P')]:
            apply([first,(NATIONAL,dict(last[1],**change))])
            self.assertEqual(first[1]['leg'],0)
        apply([last,first])
        apply([last,first])
        self.assertEqual(first[1]['tie_key'],last[1]['tie_key'])
        self.assertEqual([(x['leg'],x['aggregate_before_home'],x['aggregate_after_home'])
                          for _,x in (first,last)],[(1,0,-2),(2,2,1)])

    def test_one_off_shootout_does_not_add_seven_goals(self):
        shot = dict(status='P',leg=None,lifecycle='unresolved',reasons=['knockout_leg_context_missing'])
        p = event(ESPN,'401871811','2026-05-15','178','7719',0,0,home_shootout=7,away_shootout=6,
                  raw_status=dict(name='STATUS_FINAL_PEN',completed=True),provider='espn',**shot)
        o = event(FOT,'5529917','2026-05-15','9853','4120',0,0,home=178,away=7719,**shot)
        apply([p])
        self.assertIsNone(p[1]['leg'])
        apply([p,o])
        self.assertEqual(p[1]['leg'],0)
        self.assertEqual(phase_outcome(p[1],ESPN),1)
        self.assertIsNone(phase_outcome(dict(p[1],home_shootout=6),ESPN))

    def test_return_uses_official_score_and_first_leg(self):
        first = event(ESPN,'401871812','2026-05-26','178','2502',0,0,
                      season=2025,leg=1,tie_key='known',aggregate_after_home=0)
        stale = event(ESPN,'401871813','2026-05-29','2502','178',0,0,leg=2)
        result = event(FOT,'5630533','2026-05-29','9831','9853',4,1,home=2502,away=178)
        apply([stale,result])
        self.assertEqual(stale[1]['lifecycle'],'result')
        apply([stale,result,first])
        self.assertEqual(stale[1]['lifecycle'],'unresolved')
        self.assertEqual(result[1]['tie_key'],'known')
        self.assertEqual(result[1]['season'],2025)
        self.assertEqual((result[1]['leg'],result[1]['aggregate_after_home']),(2,3))
