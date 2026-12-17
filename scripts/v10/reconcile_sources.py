"""One physical match, one ledger row; conflicts retain the published result."""
from collections import defaultdict
from datetime import date
import v10_live as live
CORE=('home_goals','away_goals','kind','status','neutral','leg','aggregate_before_home','aggregate_after_home')
def invalid_badge_matches(observations,ids):
 """Quarantine only an exact live event credited to an unrelated badge owner.

 Keep its raw observation. A verified replacement is reconciled as a normal
 result below. Other feeds and historical matches cannot be removed here.
 """
 flagged=set()
 for source,e in observations:
  rejected=e.get('rejected_badge_bindings')
  if not source.startswith('gsa-') or not rejected:continue
  ref=source+':'+e['id']
  mid='live_'+live.digest(ref.encode())[:27]
  old=ids.get(mid)
  if not old or old['source_ref']!=ref or old['source']!='v10-live':continue
  if any(old[k]!=e.get(k) for k in ('home_goals','away_goals','status')):continue
  if not e.get('date') or abs((old['day']-date.fromisoformat(e['date'])).days)>1:continue
  if any(old[side]==club and e.get(side)!=club for side,club in rejected.items() if side in ('home','away')):
   flagged.add(mid)
 return flagged


def reviewed_phase_conflict(items):
 """Allow a generic FT flag only for an independently reviewed extra time game."""
 from cup_evidence import phase_outcome, reviewed_extra_time
 if len(items)!=2 or {row['status'] for _,_,row in items}!={'E','F'}:
  return False
 if len({tuple(row[k] for k in CORE if k!='status') for _,_,row in items})!=1:
  return False
 sources={s for s,_,_ in items}
 if sources not in ({'espn-arg.1','fotmob-112'},{'espn-arg.supercopa','fotmob-9381'}):
  return False
 return any(s.startswith('espn-') and reviewed_extra_time(e) and phase_outcome(e)==1
            for s,e,_ in items)


def reconcile(input_path,observations,as_of,pending_clubs=()):
 c=live.duckdb.connect(str(input_path),read_only=True)
 clubs={r['club']:r for r in live.query(c,'SELECT * FROM clubs')}
 for r in pending_clubs:
  if r['club'] in clubs and r!=clubs[r['club']]:raise ValueError('pending_club_identity_conflict')
  clubs[r['club']]=r
 dates=[e.get('date') for _,e in observations if e.get('date')]
 first=min(dates,default=str(as_of));ledger=live.query(c,'SELECT * FROM matches WHERE day>=?',[first]);c.close()
 ids={r['match_id']:r for r in ledger};pairs=defaultdict(list);days=defaultdict(set)
 from team_review import superseded
 invalid=invalid_badge_matches(observations,ids) | superseded(observations,clubs,ids)
 for r in ledger:
  if r['match_id'] in invalid:continue
  pairs[r['day'],r['home'],r['away']].append(r);days[r['day']].update((r['home'],r['away']))
 groups=defaultdict(list);fixtures={};changes=dict.fromkeys(sorted(invalid));exceptions=[];unchanged=0;withdrawals=[]
 def held(source,e,reason,old=False):exceptions.append(dict(source=source,id=e['id'],reason=reason,date=e.get('date'),home=e.get('home_name'),away=e.get('away_name'),previous_result_retained=old,competition=e.get('competition'),competition_key=e.get('competition_key'),season=e.get('season')))
 for source,e in observations:
  mid='live_'+live.digest((source+':'+e['id']).encode())[:27];life=e.get('lifecycle')
  if life in ('fixture','withdrawn','in_progress'):
   withdrawals.append((source,e,mid))
   if life=='fixture' and e.get('date'):fixtures.setdefault((e['date'],e.get('home'),e.get('away')),dict(e,source_key=source))
   continue
  try:
   if life=='unresolved':raise ValueError(';'.join(e.get('reasons') or ['unresolved_source_record']))
   row=live.model_record(source,e,clubs,as_of);groups[row['day'],row['home'],row['away']].append((source,e,row))
  except (KeyError,TypeError,ValueError) as error:held(source,e,str(error),mid in ids and mid not in invalid)
 reserved=defaultdict(set)
 for key,items in sorted(groups.items()):
  signatures={tuple(row[x] for x in CORE) for _,_,row in items};existing=pairs[key]
  if len(signatures)>1 and not reviewed_phase_conflict(items):
   for source,e,_ in items:held(source,e,'cross_source_result_conflict',bool(existing))
   continue
  # On agreement, keep the exact provider event that supplied a verified
  # regulation score. A feed with only the final score cannot reconstruct it.
  from cup_evidence import phase_outcome, reviewed_extra_time
  source,e,row=next((item for item in items if item[0].startswith('espn-')
                     and item[1].get('status') in ('E','P')
                     and (item[1].get('regulation_goals') is not None or phase_outcome(item[1]) is not None)),items[0])
  if source=='espn-arg.supercopa' and reviewed_extra_time(e):
   # Played in Córdoba, away from both clubs.
   row['neutral']=True
  mid=row['match_id']
  if len(existing)>1:
   held(source,e,'existing_match_ambiguous',True);continue
  if existing:
   old=existing[0]
   # The event's date/participants and competition kind identify a physical
   # match. Preserve the historical ID and canonical competition on agreement.
   if all(old[k]==row[k] for k in CORE):unchanged+=len(items);continue
   owners={s+':'+x['id'] for s,x,_ in items}
   if old['source_ref'] not in owners and len({s.split('-')[0] for s,_,_ in items})<2:
    held(source,e,'existing_match_conflict',True);continue
   mid=old['match_id'];row.update(match_id=mid,competition_key=old['competition_key'],competition=old['competition'])
  elif {row['home'],row['away']} & (days[row['day']]|reserved[row['day']]):
   held(source,e,'same_day_order_requires_resolution');continue
  changes[mid]=row;reserved[row['day']].update((row['home'],row['away']));unchanged+=len(items)-1
 for source,e,mid in withdrawals:
  old=ids.get(mid)
  if old and (old['day'],old['home'],old['away']) not in groups:changes[mid]=None
 # A completed result wins over another provider's obsolete fixture listing.
 fixtures=[r for key,r in fixtures.items() if (date.fromisoformat(key[0]),key[1],key[2]) not in groups]
 return changes,fixtures,exceptions,unchanged
