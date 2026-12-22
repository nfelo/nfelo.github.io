"""Reconcile the French play-off ladders against their published draws."""
# https://ligue1.com/en/articles/l1_article_510-
# https://ligue1.com/fr/articles/l1_article_4966-programmation-tv-des-play-offs-et-des-barrages-de-ligue-2-bkt-2526
# https://ligue1.com/fr/articles/l1_article_4968-
ESPN = 'espn-fra.1.promotion.relegation'
FOT = 'fotmob-9666'
NATIONAL = 'fotmob-9667'
ROUTES = (ESPN,FOT,NATIONAL)

# The two preliminary rounds are one-off matches even when their provider
# groups them with the subsequent home-and-away tie.
SINGLES = (
    ('735731','4787019','2025-05-14','7732','171',1,0,'F'),
    ('735732','4788549','2025-05-17','177','7732',1,0,'F'),
    ('401871810','5498785','2026-05-12','11884','7719',2,3,'F'),
    ('401871811','5529917','2026-05-15','178','7719',0,0,'P'),
)
NATIONAL_PAIRS = (
    (('4790525','2025-05-20','4170','8311',1,3),('4790526','2025-05-25','8311','4170',1,2)),
    (('5627418','2026-05-19','8582','7853',1,1),('5627419','2026-05-24','7853','8582',1,0)),
)


def verified(row,day,hg,ag,phase='F'):
    if not row or row.get('kind')!='playoff' or row.get('neutral') is not False:
        return False
    if (row.get('lifecycle')!='result' and not (row.get('lifecycle')=='unresolved'
            and row.get('reasons')==['knockout_leg_context_missing'])):
        return False
    return (all(isinstance(row.get(k),int) for k in ('home','away','home_tier','away_tier'))
            and row['home']!=row['away']
            and tuple(row.get(k) for k in ('date','home_goals','away_goals','status'))==(day,hg,ag,phase))


def paired(a,b,reverse=False):
    return ((a['home'],a['away'])==((b['away'],b['home']) if reverse else (b['home'],b['away']))
            and a['competition_key']==b['competition_key'])


def apply(observations):
    """Update the working copies only. Preserve the original scoreboards for rechecks."""
    index = {(s,r['id']):r for s,r in observations if s in ROUTES}
    for eid,fid,day,h,a,hg,ag,status in SINGLES:
        primary,other = index.get((ESPN,eid)),index.get((FOT,fid))
        if not all(verified(r,day,hg,ag,status) and r.get('leg') in (None,0) and
                   r.get('aggregate_before_home') is None and r.get('aggregate_after_home') is None
                   for r in (primary,other)):
            continue
        if not paired(primary,other) or (primary['home_id'],primary['away_id'])!=(h,a):
            continue
        if status=='P' and (primary.get('home_shootout'),primary.get('away_shootout'))!=(7,6):
            continue
        for row in (primary,other):
            row.update(lifecycle='result',reasons=[],leg=0,tie_key=None,round_name='Play-off')

    for first,second in NATIONAL_PAIRS:
        legs = [index.get((NATIONAL,k[0])) for k in (first,second)]
        if not all(verified(row,day,hg,ag) and (row['home_id'],row['away_id'])==(h,a)
                   and row.get('leg') in (None,0,i) and row['season']==int(day[:4])
                   for i,(row,(_,day,h,a,hg,ag)) in enumerate(zip(legs,(first,second)),1)):
            continue
        if not paired(*legs,reverse=True):
            continue
        key = f"{NATIONAL}:{first[0]}:{second[0]}"
        margin = 0
        for i,row in enumerate(legs,1):
            before = -margin
            margin = before+row['home_goals']-row['away_goals']
            row.update(lifecycle='result',reasons=[],leg=i,tie_key=key,
                       aggregate_before_home=before,aggregate_after_home=margin)

    # The stale ESPN return-leg score is 0-0. Preserve it as a held observation.
    # Use the independently confirmed 4-1, attached to the actual first leg.
    first = index.get((ESPN,'401871812'))
    last = index.get((FOT,'5630533'))
    stale = index.get((ESPN,'401871813'))
    if not (verified(first,'2026-05-26',0,0) and first.get('leg')==1 and first.get('tie_key') and
            (first['home_id'],first['away_id'])==('178','2502') and first.get('aggregate_after_home')==0
            and verified(last,'2026-05-29',4,1) and (last['home_id'],last['away_id'])==('9831','9853')
            and last.get('leg') in (None,0,2) and paired(first,last,reverse=True)):
        return
    if stale and verified(stale,'2026-05-29',0,0) and paired(last,stale) and (
            stale.get('home_id'),stale.get('away_id'))==('2502','178'):
        stale.update(lifecycle='unresolved',reasons=['score_conflicts_with_official_return_leg'])
    last.update(leg=2,tie_key=first['tie_key'],season=first['season'],competition=first['competition'],
                aggregate_before_home=0,aggregate_after_home=3,lifecycle='result',reasons=[])
