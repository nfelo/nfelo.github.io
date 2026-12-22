"""Persistent provider IDs with country-scoped labels and dated-match witnesses.

No fuzzy auto-merges and no date-of-last-result cutoff. An unresolved team holds
its own observations, not every other match in that competition.
"""
from bisect import bisect_right
from collections import Counter,defaultdict
from datetime import date,datetime,timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import json,re,unicodedata
from difflib import SequenceMatcher
from free_sources import eligible
from team_review import apply_review, guard_competition_bindings
import v10_live as live

def norm(text):
 text=unicodedata.normalize('NFKD',text or '').encode('ascii','ignore').decode().lower()
 words=re.findall(r'[a-z0-9]+',text)
 return ' '.join(x for x in words if x not in ('fc','cf','afc','sc','fk','sk','ac','as','cd','club','football','futbol'))

def scoped_label(text):
 # These legal and sporting prefixes are ignored only inside a reviewed
 # competition and with a matching dated appearance on the same side.
 words=norm((text or '').replace('Đ','D').replace('đ','d').replace("'",'').replace('’','')).split()
 while len(words)>1 and words[0] in {'mh','mk','ms','ma','ihoud','kf','af','ks','mks','kks','wks','nk','mfk','pfc','sk','gks','rks','kghm','rc','sv','tsv','vfb','vfl','us','ssd','ss','asd','clb','umf'}:
  words.pop(0)
 while len(words)>1 and words[-1] in {'fa','saudi'}:words.pop()
 return ' '.join(words)


def single_round(r,source):
 if r.get('leg') not in (None,0) or any(r.get(k) is not None for k in ('home_aggregate','away_aggregate','aggregate_before_home','aggregate_after_home')):
  return False
 label=r.get('round_name') or ''
 if re.search(r'\b(?:group|league phase|league stage)\b',label,re.I):return True
 return label.isdigit() and source['id'] in {'fotmob-42','fotmob-73','fotmob-10216','fotmob-525','fotmob-526','fotmob-132'}


class Resolver:
 def __init__(self,ledger,connection):
  self.db=connection;self.c=live.duckdb.connect(str(ledger),read_only=True)
  self.clubs={r['club']:r for r in live.query(self.c,'SELECT * FROM clubs')};self.original_ids=set(self.clubs)
  connection.execute('CREATE TABLE IF NOT EXISTS new_provider_clubs(club INTEGER PRIMARY KEY,payload TEXT)')
  for club,payload in connection.execute('SELECT * FROM new_provider_clubs'):
   if club not in self.clubs:self.clubs[club]=json.loads(payload)
  self.countries={norm(r['country_name']):r['country'] for r in self.clubs.values()}
  self.countries.update({norm(r['country']):r['country'] for r in self.clubs.values()})
  for alias,old in [('Turkiye','Turkey'),('Czechia','Czech Republic'),('Bosnia-Herzegovina','Bosnia and Herzegovina'),('United States','USA'),('North Macedonia','Macedonia')]:
   if norm(old) in self.countries:self.countries[norm(alias)]=self.countries[norm(old)]
  self.names=defaultdict(set)
  for r in self.clubs.values():self.names[r['country'],norm(r['name'])].add(r['club'])
  self.home_zones={}
  self.bindings={};self.competitions={};self.witnesses=defaultdict(list)
  connection.execute('CREATE TABLE IF NOT EXISTS provider_clubs(provider TEXT,id TEXT,club INTEGER,label TEXT,evidence TEXT,PRIMARY KEY(provider,id))')
  connection.execute('CREATE TABLE IF NOT EXISTS provider_competitions(source TEXT PRIMARY KEY,payload TEXT)')
  for provider,pid,club,label,evidence in connection.execute('SELECT * FROM provider_clubs'):
   if club in self.clubs:self.bindings[provider,pid]=club
  for sid,payload in connection.execute('SELECT * FROM provider_competitions'):self.competitions[sid]=json.loads(payload)
  # Reuse the previous live updater's already evidenced ESPN identities.
  exists=connection.execute("SELECT 1 FROM sqlite_master WHERE name='identity_bindings'").fetchone()
  if exists:
   for _,payload in connection.execute('SELECT * FROM identity_bindings'):
    for pid,b in json.loads(payload).get('teams',{}).items():
     if b['club'] in self.clubs:self.bindings['espn',str(pid)]=b['club']
  self.by_date=defaultdict(list);self.witness_date=defaultdict(list);self.by_pair=defaultdict(list);self.tiers=defaultdict(list)
  for r in live.query(self.c,"SELECT * FROM matches WHERE day>=DATE '2023-01-01' ORDER BY day,match_id"):
   self.by_date[str(r['day'])].append(r);self.by_pair[r['home'],r['away']].append(r)
   if r['kind']=='league':
    for side in ('home','away'):self.tiers[r[side]].append((r['day'],r[side+'_tier']))
  self.zones=defaultdict(list)
  zonefile=Path('/usr/share/zoneinfo/zone.tab')
  if zonefile.exists():
   for line in zonefile.read_text().splitlines():
    if line and not line.startswith('#'):
     cols=line.split('\t');self.zones[cols[0]].append(cols[2])
  self.zones.update({x:['Europe/London'] for x in ('EN','ENG','SC','SCO','SQ','WA','WAL','NI','NIR','EI','GB')})
  self.zones.update({'XK':['Europe/Belgrade'],'PS':['Asia/Hebron']})
  self.country_zones={country:sorted({z for r in self.clubs.values() if r['country']==country for z in self.zones.get(r['country_code'],[])}) for country in {r['country'] for r in self.clubs.values()}}
 def close(self):self.db.commit();self.c.close()
 def bind(self,provider,pid,club,label,evidence):
  if (provider,pid) in self.bindings and self.bindings[provider,pid]!=club:raise ValueError('provider_identity_conflict')
  self.bindings[provider,pid]=club;self.db.execute('INSERT OR REPLACE INTO provider_clubs VALUES(?,?,?,?,?)',(provider,pid,club,label,json.dumps(evidence)))
 def near(self,r,witness=False):
  stamp=(r.get('kickoff') or r.get('date') or '')[:10]
  try:day=date.fromisoformat(stamp)
  except (ValueError,TypeError):return []
  rows=[m for offset in (-1,0,1) for m in self.by_date[str(day+timedelta(days=offset))]+(self.witness_date[str(day+timedelta(days=offset))] if witness else []) if m['home_goals']==r.get('home_goals') and m['away_goals']==r.get('away_goals')]
  return list({(m['day'],m['home'],m['away']):m for m in rows}.values())
 def review_ids(self,entries):
  # Pin reviewed cross-border clubs and aliases to existing public codes,
  # independent of the database's internal numbering.
  by_code={r['code']:r for r in self.clubs.values()}
  for entry in entries:
   club=by_code.get(entry['code'])
   if not club or any(club[k]!=entry[k] for k in ('country','name')):
    raise ValueError('reviewed_club_changed:'+entry['code'])
   for provider in ('fotmob','espn'):
    if provider in entry:
     self.bind(provider,entry[provider],club['club'],entry['label'],
               dict(rule='reviewed_provider_id',code=entry['code']))

 def link_replacements(self,batches):
  # Treat a change of feed as an identity migration, not a new league or a
  # reason to manufacture new clubs. Keep the evidence on each provider ID.
  index={s['id']:(s,rows) for s,rows in batches}
  for source,rows in batches:
   if not source.get('replaces') or not rows:continue
   prior,previous=index[source['replaces']]
   labels=defaultdict(set);appearances=defaultdict(set);opponents=defaultdict(set)
   for r in previous:
    if r.get('lifecycle') not in ('fixture','result'):continue
    h,a=[self.bindings.get((prior['provider'],str(r.get(side+'_id')))) for side in ('home','away')]
    if h is None or a is None:continue
    try:day=str(self.local_day(r,prior,h))
    except (KeyError,ValueError,TypeError):continue
    for side,club,other in [('home',h,a),('away',a,h)]:
     for name in (r.get(side+'_name'),self.clubs[club]['name']):
      label=scoped_label(name)
      if label:labels[label].add(club)
     appearances[day,side].add(club)
     opponents[day,side,other].add(club)
   provider=source['provider']
   members=defaultdict(list)
   for r in rows:
    if r.get('lifecycle') not in ('fixture','result'):continue
    for side,other in [('home','away'),('away','home')]:
     pid=str(r.get(side+'_id') or '')
     if pid:members[pid].append((r['date'],side,r.get(side+'_name'),str(r.get(other+'_id'))))
   for _ in range(4):
    proposals={};used={self.bindings[provider,pid] for pid in members if (provider,pid) in self.bindings}
    for pid,records in members.items():
     if (provider,pid) in self.bindings:continue
     names=set();evidence=set()
     for day,side,name,other in records:
      match=labels.get(scoped_label(name),set())
      if len(match)==1 and match & appearances[day,side]:names.update(match)
      known=self.bindings.get((provider,other))
      candidates=opponents.get((day,side,known),set())
      if len(candidates)==1:evidence.add((next(iter(candidates)),day,known))
     targets=names|{x[0] for x in evidence}
     if len(targets)!=1 or targets & used:continue
     if not names and (len({x[1] for x in evidence})<2 or len({x[2] for x in evidence})<2):continue
     proposals[pid]=(next(iter(targets)),records[0][2],dict(source=prior['id'],
         rule='dated_league_label' if names else 'two_dated_league_opponents',witnesses=sorted(evidence)))
    counts=Counter(x[0] for x in proposals.values())
    for pid,(club,name,proof) in proposals.items():
     if counts[club]==1:self.bind(provider,pid,club,name,proof)
    if not proposals:break

 def link_rounds(self,batches):
  # Fixtures can establish a stage, never a score. The directed pairing,
  # competition and local match date must all match. Reject conflicting legs.
  scheduled=defaultdict(list);missing=[]
  for source,rows in batches:
   if source['kind'] not in ('continental','domestic_cup'):continue
   for r in rows:
    life=r.get('lifecycle')
    if life=='fixture' and source['provider']=='fotmob':pass
    elif life=='result' and source['provider']=='espn' and not r.get('round_name') and r.get('leg') is None:
     if any(r.get(k) is not None for k in ('home_aggregate','away_aggregate','aggregate_before_home','aggregate_after_home')):continue
    else:continue
    h,a=[self.bindings.get((source['provider'],str(r.get(side+'_id')))) for side in ('home','away')]
    if h is None or a is None:continue
    try:day=self.local_day(r,source,h)
    except (KeyError,TypeError,ValueError):continue
    key=(source['competition_key'],source['kind'],day,h,a)
    if life=='fixture':scheduled[key].append((source,r))
    else:missing.append((key,r))
  for key,r in missing:
   candidates=scheduled.get(key,[])
   if len(candidates)!=1:continue
   source,fixture=candidates[0]
   if not single_round(fixture,source):continue
   r.update(leg=0,round_name=fixture['round_name'],round_source=source['id']+':'+fixture['id'])

 def prepare(self,batches,as_of=None):
  from league_members import prepare_badges,admit_rosters
  as_of=as_of or date.today()
  prepare_badges(self,batches)
  # Resolve saved IDs from both providers before either can act as a witness.
  apply_review(self,batches,norm)
  admit_rosters(self,batches,as_of,norm)
  from competition_members import admit
  admit(self,batches,norm)
  for source,rows in batches:
   provider=source['provider'];country=self.countries.get(norm(source.get('country')))
   for r in rows:
    for side in ('home','away'):
     pid=str(r.get(side+'_id') or '');name=r.get(side+'_name')
     if not pid or (provider,pid) in self.bindings or not country:continue
     if not norm(name):continue
     found=self.names[country,norm(name)]
     if len(found)==1:self.bind(provider,pid,next(iter(found)),name,{'rule':'unique_normalised_country_label'})
  self.link_replacements(batches)
  # Two independent dated fixtures connect spelling variants and foreign clubs
  # in a domestic league. A lone matching score can never merge identities.
  for _ in range(3):
   changed=0
   self.witness_date.clear()
   for source,rows in batches:
    for r in rows:
     if r.get('lifecycle')!='result' or source['kind']!='league':continue
     h=self.bindings.get((source['provider'],str(r.get('home_id'))));a=self.bindings.get((source['provider'],str(r.get('away_id'))))
     if h is None or a is None:continue
     try:day=self.local_day(r,source,h)
     except (ValueError,KeyError,TypeError):continue
     self.witness_date[str(day)].append(dict(day=day,home=h,away=a,home_goals=r['home_goals'],away_goals=r['away_goals']))
   for source,rows in batches:
    provider=source['provider'];country=self.countries.get(norm(source.get('country')))
    evidence=defaultdict(list)
    for r in rows:
     if r.get('lifecycle')!='result':continue
     for side,other in [('home','away'),('away','home')]:
      pid=str(r.get(side+'_id') or '');known=self.bindings.get((provider,str(r.get(other+'_id'))))
      if not pid or (provider,pid) in self.bindings or known is None:continue
      matches=[m for m in self.near(r,True) if m[other]==known and (not country or self.clubs[m[side]]['country']==country)]
      if len(matches)==1:evidence[pid].append((matches[0][side],str(matches[0]['day']),r[side+'_name']))
    for pid,witness in evidence.items():
     targets={x[0] for x in witness}
     if len(targets)==1 and len({x[1] for x in witness})>=2:
      self.bind(provider,pid,next(iter(targets)),witness[0][2],{'rule':'multiple_dated_fixtures','witnesses':witness});changed+=1
   if not changed:break
  # A new senior-league member may be admitted from repeated completed games
  # against resolved opponents. Possible aliases remain held, never duplicated.
  for source,rows in batches:
   country=self.countries.get(norm(source.get('country')));provider=source['provider']
   if source['kind']!='league' or not country or not source.get('tier'):continue
   if source.get('replaces'):
    # During migration, unresolved names may be aliases of archived clubs.
    prior=next(items for src,items in batches if src['id']==source['replaces'])
    last=max((r.get('season') or 0 for r in prior),default=0)
    rows=[r for r in rows if (r.get('season') or 0)>last]
   candidates=defaultdict(list)
   for r in rows:
    if r.get('lifecycle')!='result' or (r.get('kickoff') or r.get('date') or '')[:10]>as_of.isoformat():continue
    for side,other in [('home','away'),('away','home')]:
     pid=str(r.get(side+'_id') or '');label=r.get(side+'_name') or ''
     if pid and (provider,pid) not in self.bindings and (provider,str(r.get(other+'_id'))) in self.bindings and eligible(label):candidates[pid].append((label,(r.get('kickoff') or r.get('date') or '')[:10],str(r.get(other+'_id'))))
   for pid,records in candidates.items():
    labels={norm(r[0]) for r in records};days={r[1] for r in records};opponents={r[2] for r in records}
    if len(labels)!=1 or len(days)<2 or len(opponents)<2:continue
    label=records[0][0];normal=norm(label)
    names=[(n,ids) for (co,n),ids in self.names.items() if co==country and ids]
    exact=self.names.get((country,normal),set())
    if len(exact)==1:
     self.bind(provider,pid,next(iter(exact)),label,{'rule':'unique_normalised_country_label'});continue
    # Any historical fixture with the same known opponent could be an alias.
    possible_alias=False
    for raw in rows:
     for side,other in [('home','away'),('away','home')]:
      if str(raw.get(side+'_id'))!=pid:continue
      known=self.bindings.get((provider,str(raw.get(other+'_id'))))
      if known is not None and any(m[other]==known for m in self.near(raw)):possible_alias=True
    if possible_alias:continue
    if not normal or any(SequenceMatcher(None,normal,n).ratio()>=.68 or set(normal.split())<=set(n.split()) or set(n.split())<=set(normal.split()) for n,_ in names if n):continue
    meta=next(x for x in self.clubs.values() if x['country']==country);club=max(self.clubs)+1;code='p'+live.digest((provider+':'+pid).encode())[:11]
    row={k:v for k,v in meta.items()};row.update(club=club,code=code,name=label,identity=provider+':'+pid,resolution='provider_member_with_dated_opponents')
    self.clubs[club]=row;self.names[country,normal].add(club);self.db.execute('INSERT INTO new_provider_clubs VALUES(?,?)',(club,json.dumps(row)));self.bind(provider,pid,club,label,{'rule':'new_league_member','source':source['id'],'witnesses':records})
  for source,rows in batches:
   votes=Counter();provider=source['provider']
   for r in rows:
    h=self.bindings.get((provider,str(r.get('home_id'))));a=self.bindings.get((provider,str(r.get('away_id'))))
    matches=[m for m in self.near(r) if m['home']==h and m['away']==a and m['kind']==source['kind']]
    if len(matches)==1:votes[matches[0]['competition_key']]+=1
   saved=self.competitions.get(source['id'])
   if source.get('replaces'):
    original=next(s for s,_ in batches if s['id']==source['replaces'])
    source['competition_key']=original['competition_key']
   elif saved:source.update(saved)
   elif votes:
    key,count=votes.most_common(1)[0]
    if count>=3 and count/sum(votes.values())>=.8:
     source['competition_key']=key;self.competitions[source['id']]={'competition_key':key};self.db.execute('INSERT OR REPLACE INTO provider_competitions VALUES(?,?)',(source['id'],json.dumps(self.competitions[source['id']])))
   source.setdefault('competition_key','public:'+source['id'])
   if source['kind']=='league' and source.get('tier'):
    for r in rows:
     for side in ('home','away'):
      club=self.bindings.get((provider,str(r.get(side+'_id'))))
      if club is None:continue
      try:day=date.fromisoformat((r.get('kickoff') or r.get('date') or '')[:10])
      except ValueError:continue
      self.tiers[club].append((day,source['tier']))
  for club in self.tiers:self.tiers[club]=sorted(set(self.tiers[club]))
  self.link_rounds(batches)
  self.timed_days=defaultdict(set)
  replaced={s['replaces'] for s,_ in batches if s.get('replaces')}
  for src,rows in batches:
   if src['id'] not in replaced:continue
   for row in rows:
    if row.get('lifecycle')!='result' or not row.get('kickoff'):continue
    h,a=(self.bindings.get((src['provider'],str(row.get(k+'_id')))) for k in ('home','away'))
    if h is None or a is None:continue
    try:local=self.local_day(row,src,h)
    except (ValueError,KeyError,TypeError):continue
    key=src['id'],h,a,row.get('home_goals'),row.get('away_goals'),row.get('status')
    self.timed_days[key].add(local)
  # Reuse explicit leg/venue facts from an agreeing independent observation.
  facts=defaultdict(list)
  for source,rows in batches:
   for r in rows:
    h=self.bindings.get((source['provider'],str(r.get('home_id'))));a=self.bindings.get((source['provider'],str(r.get('away_id'))))
    if h is None or a is None or r.get('lifecycle')!='result':continue
    try:day=self.local_day(r,source,h)
    except (ValueError,KeyError,TypeError):continue
    facts[source['competition_key'],day,h,a,r.get('home_goals'),r.get('away_goals'),r.get('status')].append(r)
  for records in facts.values():
   explicit=[r for r in records if r.get('leg') is not None]
   signatures={(r.get('leg'),r.get('aggregate_before_home'),r.get('aggregate_after_home')) for r in explicit}
   if len(signatures)==1 and explicit:
    for r in records:
     if r.get('leg') is None:
      for k in ('leg','aggregate_before_home','aggregate_after_home','tie_round'):r[k]=explicit[0].get(k)
   countries={r.get('venue_country') for r in records if r.get('venue_country')}
   if len(countries)==1:
    for r in records:
     if not r.get('venue_country'):r['venue_country']=next(iter(countries))
  # Transfer a reviewed central venue only between matching completed
  # fixtures. The two providers often use different competition keys.
  hubs=defaultdict(set);paired=[]
  for source,rows in batches:
   if source['kind']!='continental':continue
   for r in rows:
    if r.get('lifecycle')!='result' or r.get('leg') not in (0,None):continue
    h,a=(self.bindings.get((source['provider'],str(r.get(k+'_id')))) for k in ('home','away'))
    if h is None or a is None:continue
    try:day=self.local_day(r,source,h)
    except (ValueError,KeyError,TypeError):continue
    key=day,h,a,r.get('home_goals'),r.get('away_goals'),r.get('status')
    if r.get('central_host'):hubs[key].add(r['central_host'])
    if source['id'] in ('fotmob-525','fotmob-9469'):paired.append((key,r))
  for key,r in paired:
   hosts=hubs.get(key,set())
   if len(hosts)==1 and r.get('venue_country') in (None,'',*hosts):
    r['central_host']=next(iter(hosts))
    r['leg']=0
  guard_competition_bindings(self,batches)
  self.db.commit()
 def local_day(self,r,source,home):
  if r.get('date_basis')=='provider_local_date':return date.fromisoformat(r['date'])
  dt=datetime.fromisoformat(r['kickoff'].replace('Z','+00:00'))
  if dt.tzinfo is None:raise ValueError('kickoff_timezone_missing')
  country=self.countries.get(norm(r.get('venue_country'))) or self.clubs[home]['country']
  zones=source.get('timezones') or self.country_zones.get(country,[])
  if home in self.home_zones and not r.get('neutral') and country==self.clubs[home]['country']:
   zones=[self.home_zones[home]]
  if not zones:raise ValueError('unknown_venue_timezone:'+str(country))
  days={dt.astimezone(ZoneInfo(z)).date() for z in zones}
  if len(days)!=1:raise ValueError('ambiguous_physical_local_date')
  return next(iter(days))
 def tier(self,club,day,source):
  if source['kind']=='league' and source.get('tier'):return source['tier']
  if (source.get('id') in ('espn-fra.coupe_de_france','espn-esp.copa_del_rey') and
      date(2026,7,1)<=day<date(2027,7,1) and club in getattr(self,'cup_tiers',{})):
   return self.cup_tiers[club]
  registered=getattr(self,'season_tiers',{})
  # None is reviewed non-membership. A missing key remains unknown.
  if source['kind']!='league' and (club,day.year) in registered and registered[club,day.year] is None:
   return None
  history=self.tiers.get(club,[]);index=bisect_right(history,(day,100))-1
  if index>=0:return history[index][1]
  tier=getattr(self,'season_tiers',{}).get((club,day.year))
  if tier and source['kind']!='league':return tier
  raise ValueError('unknown_current_tier')
 def final_abroad(self,event,venue_country):
  # The first club on an international final's team sheet may just be
  # nominally at home. Require a known third association and a one-off final.
  if (event['kind'] not in ('continental','intercontinental') or event.get('leg')!=0 or
      (event.get('round_name') or '').casefold()!='final' or not venue_country):
   return False
  host=self.countries.get(norm(venue_country))
  return bool(host and host not in {self.clubs[event[side]]['country'] for side in ('home','away')})
 def convert(self,source,r,as_of):
  out=dict(r,competition=source['competition'],competition_key=source['competition_key'],kind=source['kind'],date=(r.get('kickoff') or r.get('date') or '')[:10])
  try:
   if r.get('conflicting_team_ids'):raise ValueError('conflicting_team_ids_in_league')
   if r.get('lifecycle')=='unresolved':raise ValueError(';'.join(r.get('reasons',[])))
   for side in ('home','away'):
    club=self.bindings.get((source['provider'],str(r.get(side+'_id'))))
    if club is None:raise ValueError('unknown_'+side+'_identity:'+str(r.get(side+'_id')))
    out[side]=club
   existing=[m for m in self.near(r) if m['home']==out['home'] and m['away']==out['away'] and m['kind']==source['kind']]
   day=existing[0]['day'] if len(existing)==1 else self.local_day(r,source,out['home'])
   if source.get('replaces') and r.get('lifecycle')=='result' and not existing:
    # Align an undated-time GSA listing with the local kickoff date of an
    # independently timed result. Never move either game when ambiguous.
    key=source['replaces'],out['home'],out['away'],r.get('home_goals'),r.get('away_goals'),r.get('status')
    comparable=[d for d in self.timed_days.get(key,()) if abs((d-day).days)<=1]
    if len(comparable)==1:day=comparable[0]
   if r['lifecycle']=='result' and day>as_of:raise ValueError('future_completed_result')
   out.update(date=str(day),cross_border=self.clubs[out['home']]['country']!=self.clubs[out['away']]['country'])
   for side in ('home','away'):
    out[side+'_tier']=self.tier(out[side],day,source)
    if out[side+'_tier'] is None:out[side+'_membership']='state_only'
   if len(existing)==1:
    for field in ('competition_key','competition','neutral','leg','tie_key','round_name','aggregate_before_home','aggregate_after_home'):out[field]=existing[0][field]
   else:
    final=bool(re.fullmatch(r'final',r.get('round_name',''),re.I))
    out['neutral']=bool(source.get('neutral_all') or (source.get('neutral_final') and final) or r.get('neutral'))
    out['venue_basis']='competition_neutral_rule' if source.get('neutral_all') or (source.get('neutral_final') and final) else 'provider_flag' if type(r.get('neutral')) is bool else 'listed_home_ground_assumption'
    # A league round is single-legged. Cup phases require a bracket or an
    # explicit source leg, so a second leg is never silently weighted as one.
    leg=r.get('leg')
    if leg is None:
     if source['kind']=='league' or r.get('round_name','').isdigit() or re.search('group|league phase|league stage',r.get('round_name',''),re.I) or final:leg=0
     else:raise ValueError('knockout_leg_context_missing')
    out.update(leg=leg,tie_key=None,aggregate_before_home=r.get('aggregate_before_home'),aggregate_after_home=r.get('aggregate_after_home'))
    if leg:
     out['tie_key']=':'.join([source['competition_key'],str(r['season']),(r.get('tie_round') or r.get('round_name') or ''),str(min(out['home'],out['away'])),str(max(out['home'],out['away']))])
    if out['neutral'] and not source.get('timezones') and not r.get('venue_country'):raise ValueError('neutral_venue_country_missing')
   if r.get('central_host') and out.get('leg')==0:
    host=self.countries.get(norm(r['central_host']))
    if not host:raise ValueError('unknown_central_host')
    out['neutral']=host!=self.clubs[out['home']]['country']
    out['venue_basis']='reviewed_central_host'
   if ((not existing or (len(existing)==1 and existing[0].get('source')=='v10-live'))
       and self.final_abroad(out,r.get('venue_country'))):
    out.update(neutral=True,venue_basis='final_in_third_country')
   out['evidence']={'provider':source['provider'],'provider_event':r['id'],'score_excludes_shootout':True,'venue_basis':out.get('venue_basis','existing_verified_ledger'),'raw_status':r.get('raw_status')}
  except (ValueError,KeyError,TypeError) as e:out.update(lifecycle='unresolved',reasons=[str(e)])
  return out
