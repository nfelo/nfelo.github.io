"""Automatic season discovery and bounded, persistent GSA round reconciliation."""
import json,re
from datetime import datetime,timezone,timedelta
from urllib.parse import urljoin
from lxml import html
from free_sources import gsa,years

def season_links(text):
 tree=html.fromstring(text);out=[]
 for node in tree.xpath('//*[contains(@class,"gsa-comp-dropdown__list")]'):
  for a in node.xpath('.//a[contains(@href,"/soccer/competition/")]'):
   label=' '.join(a.text_content().split());url=a.get('href','')
   if re.fullmatch(r'20\d\d(?:[/-](?:20)?\d\d)?',label):out.append((max(years(url),default=0),url))
 return sorted(set(out),reverse=True)

def round_keys(text,season_id):
 keys=[]
 for node in html.fromstring(text).xpath('//*[@data-weeks]'):
  if node.get('data-competition_id')!=str(season_id):continue
  raw=json.loads(node.get('data-weeks') or '{}')
  if isinstance(raw,dict):keys.extend(k for k in raw if re.fullmatch(r'\d+_\d+',k))
 return sorted(set(keys),key=lambda k:tuple(map(int,k.split('_'))))

def prioritise_rounds(page, season, keys, checked, budget):
 """Current rounds are on the page. Fetch nearby weeks, reserving a rotating slot."""
 current=[]
 for node in html.fromstring(page).xpath('//*[@data-weeks and @data-current]'):
  key=node.get('data-current')
  if node.get('data-competition_id')==str(season) and key in keys and key not in current:
   current.append(key)
 rest=[k for k in keys if k not in current]
 def neighbours(step):
  group=[]
  for key in current:
   stage,week=key.split('_')
   target=stage+'_'+str(int(week)+step)
   if target in rest:group.append(target)
  return sorted(group,key=lambda k:checked.get(k,''))
 # Multi-group leagues have several independent current weeks. Rotate them.
 nearby=list(dict.fromkeys(k for d in (-1,-2,1,-3) for k in neighbours(d)))
 ordered=sorted(rest,key=lambda k:checked.get(k,''))
 if not current:return ordered[:budget]
 recent=[k for k in nearby if k not in checked]
 slots=max(0,budget-1) if budget>1 else 1
 priority=(recent+[k for k in nearby if k in checked])[:slots]
 if not checked and len(nearby)>=budget:priority=nearby[:budget]
 elif budget>=4 and not recent and any(k not in checked for k in ordered):
  # Once the neighboring rounds are in hand, recheck the previous round
  # and spend the other slots on as-yet unseen results.
  priority=priority[:1]
 return list(dict.fromkeys(priority+ordered))[:budget]

def collect_gsa(source,fetcher,as_of,connection,old=()):
 connection.execute('CREATE TABLE IF NOT EXISTS gsa_rounds(source TEXT,season TEXT,round TEXT,checked_at TEXT,PRIMARY KEY(source,season,round))')
 connection.execute('CREATE TABLE IF NOT EXISTS gsa_pending(source TEXT,season TEXT,round TEXT,attempts INTEGER,PRIMARY KEY(source,season,round))')
 connection.execute('CREATE TABLE IF NOT EXISTS wider_seasons(source TEXT PRIMARY KEY,url TEXT,season TEXT)')
 saved=connection.execute('SELECT url,season FROM wider_seasons WHERE source=?',(source['id'],)).fetchone()
 url,pid=saved if saved else (source['url'],source['provider_id']);page=fetcher.text(url);links=season_links(page)
 if links and links[0][0]>=max(years(url),default=0) and links[0][0]<=as_of.year+1:
  candidate=urljoin(url,links[0][1]);newpid=candidate.rstrip('/').rsplit('/',1)[-1]
  if newpid!=pid:
   # The season menu can list next year's competition months before it has
   # a schedule. A placeholder or an outage must not displace the active feed.
   try:
    next_page=fetcher.text(candidate)
    identified=html.fromstring(next_page).xpath('//*[@data-competition_id=$pid]',pid=newpid)
    upcoming=gsa(next_page,source) if identified else []
    usable=any(r['lifecycle'] in ('fixture','result') and r['date']<=str(as_of+timedelta(days=35)) for r in upcoming)
    current_pending=any(r['lifecycle']=='fixture' and r['date']>=str(as_of) for r in gsa(page,source))
    if usable and not current_pending:page,url,pid=next_page,candidate,newpid
    else:source.setdefault('_warnings',[]).append({'next_season':newpid,'info':'current_season_retained'})
   except Exception as error:
    source.setdefault('_warnings',[]).append({'next_season':newpid,'error':str(error)})
 if str(pid) not in page:raise ValueError('season_identity_missing')
 if source.get('replaces'):
  if not html.fromstring(page).xpath('//*[@data-competition_id=$pid]',pid=str(pid)):
   raise ValueError('season_identity_missing')
  source['season_year']=max(years(url),default=as_of.year)
 source['provider_id']=pid;connection.execute('INSERT OR REPLACE INTO wider_seasons VALUES(?,?,?)',(source['id'],url,pid))
 rows={r['id']:r for r in old};current=gsa(page,source);keys=round_keys(page,pid)
 def merge(records):
  for r in records:
   # A feed can temporarily revert to a clock or a suspended score.
   # Retain a previously confirmed final until there is a confirmed correction.
   if rows.get(r['id'],{}).get('lifecycle')=='result' and r['lifecycle']!='result':
    source.setdefault('_warnings',[]).append({'event':r['id'],'error':'prior_final_retained'})
    continue
   rows[r['id']]=r
 merge(current)
 checked=dict(connection.execute('SELECT round,checked_at FROM gsa_rounds WHERE source=? AND season=?',(source['id'],pid)))
 budget=source.get('rounds_per_refresh',4)
 selected=prioritise_rounds(page,pid,keys,checked,budget)
 # Retry interrupted rounds before returning to the regular history sweep.
 # Limit consecutive retries so a broken widget cannot starve other rounds.
 pending=dict(connection.execute('SELECT round,attempts FROM gsa_pending WHERE source=? AND season=?',(source['id'],pid)))
 retry=[key for key in keys if pending.get(key) in (1,2)]
 if retry and budget>1:selected=list(dict.fromkeys(retry[:1]+selected))[:budget]
 if current:
  for node in html.fromstring(page).xpath('//*[@data-weeks and @data-current]'):
   key=node.get('data-current')
   if node.get('data-competition_id')==str(pid) and key in keys:
    connection.execute('INSERT OR REPLACE INTO gsa_rounds VALUES(?,?,?,?)',(source['id'],pid,key,datetime.now(timezone.utc).isoformat()))
    checked[key]='on_page'
 for key in selected:
  try:
   text=fetcher.text('https://globalsportsarchive.com/en/widget/match_competition_round_gameweek',{'sport':'soccer','roundKey':key.split('_')[0],'activeSubRoundKey':key,'competitionId':pid,'user_timezone':source.get('timezone','UTC')})
   part=gsa(text,source)
   if not part:raise ValueError('round_returned_no_match_records')
   merge(part)
   connection.execute('DELETE FROM gsa_pending WHERE source=? AND season=? AND round=?',(source['id'],pid,key))
   connection.execute('INSERT OR REPLACE INTO gsa_rounds VALUES(?,?,?,?)',(source['id'],pid,key,datetime.now(timezone.utc).isoformat()));checked[key]='retrieved'
  except Exception as e:
   source.setdefault('_warnings',[]).append({'round':key,'error':str(e)})
   if isinstance(e,OSError):
    attempts=pending.get(key,0)+1
    connection.execute('INSERT OR REPLACE INTO gsa_pending VALUES(?,?,?,?)',(source['id'],pid,key,attempts))
    if attempts<=2:source['_retry']=True
 if source.get('replaces') and not current and not any(v=='retrieved' for v in checked.values()):
  raise ValueError('no_current_season_match_records')
 remaining=len(set(keys)-set(checked))
 if remaining or not keys:source.setdefault('_warnings',[]).append({'rounds_remaining':remaining,'round_enumeration_available':bool(keys)})
 source['_backfill']={'season_id':pid,'rounds_listed':len(keys),'rounds_retrieved':len(set(keys)&set(checked)),'rounds_remaining':remaining};connection.commit()
 return list(rows.values())
