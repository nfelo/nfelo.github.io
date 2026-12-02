"""Reconcile the previously documented FIFA fixture and score the two fixed forecasts."""
import csv
import math
from pathlib import Path
from world_model import database_rows,verified_phase

HERE=Path(__file__).resolve().parent
ORIGINAL=HERE/'evidence/december-original.csv'
REGIONAL=HERE/'evidence/december-regional.csv'
SOURCE='https://legal.fifa.com/tournament-organisation/news/match-schedule-announced-ntercontinental-cup-qatar-2026'


def read_rows(path):
    with path.open(encoding='utf-8',newline='') as f:return list(csv.DictReader(f))


def reviewed_fixtures(months,root,state,clubs):
    supplied=[r for part in months.values() for r in part['fixtures']]
    added=[]
    for f in read_rows(ORIGINAL):
        first,second,day=f['first_id'], f['second_id'], f['day']
        matches=[r for r in supplied if r['date']==day and {r['home']['club'],r['away']['club']}=={first,second}]
        supplied_ids={r['id'] for r in matches if r['id']!='reviewed-fifa-2026-12-09'}
        if supplied_ids:
            for part in months.values():
                part['fixtures'][:]=[r for r in part['fixtures'] if r['id']!='reviewed-fifa-2026-12-09']
        for r in matches:r['neutral']=True
        if matches or f['condition']!='confirmed' or day<=state.through:continue
        side=lambda c:dict(club=c,name=clubs[c]['name'],association=clubs[c]['country'])
        row=dict(id='reviewed-fifa-2026-12-09',date=day,home=side(first),away=side(second),
                 competition=dict(name=f['competition'],scope='fifa:intercontinental-cup',season=2026,season_anchor='2026'),
                 source=dict(key='FIFA',ref=SOURCE),neutral=True,lifecycle='fixture',rating_eligible=False,leg=0,round='Derby of the Americas',score=None)
        path=root/(day[:7]+'.json');months.setdefault(path,{'fixtures':[]})['fixtures'].append(row)
        added.append(row)
    for part in months.values():
        part['fixtures'][:]=[r for r in part['fixtures'] if not (r['id']=='reviewed-fifa-2026-12-09' and r['date']<=state.through)]
    return added


def score(db):
    forecasts=read_rows(ORIGINAL);regional=read_rows(REGIONAL) if REGIONAL.exists() else []
    keys=lambda row:(row['day'],row['first_id'],row['second_id'])
    other={keys(r):r for r in regional}
    days=sorted({r['day'] for r in forecasts})
    actual=database_rows(db,'''SELECT m.match_id,CAST(m.day AS VARCHAR) AS day,m.competition,h.code AS home,a.code AS away,
                m.rating_outcome AS outcome,m.status,m.result_basis AS basis FROM cup_matches_for_rating m
                JOIN clubs h ON h.club=m.home JOIN clubs a ON a.club=m.away WHERE m.day IN (SELECT unnest(?::DATE[]))''',[days])
    played=[]
    for f in forecasts:
        day,home,away=keys(f)
        games=[g for g in actual if g['day']==day and {g['home'],g['away']}=={home,away} and verified_phase(g)
               and ('intercontinental' in g['competition'].lower() or g['competition']==f['competition'])]
        if len(games)!=1:continue
        g=games[0];y=g['outcome'] if g['home']==home else 2-g['outcome']
        metrics={}
        for name,row in (('original',f),('regional',other.get(keys(f)))):
            if row:
                p=[float(row[k]) for k in ('first_win_90','draw_90','second_win_90')]
                metrics[name]={'log_loss':-math.log(p[y]),'brier':sum((v-int(i==y))**2 for i,v in enumerate(p))}
        played.append(dict(day=day,match_id=g['match_id'],first=f['first'],second=f['second'],outcome=y,scores=metrics))
    return dict(scheduled_stages=len(days),scored=len(played),played=played)
