"""Identify likely aliases for manual review and print stage labels from ESPN."""
import gzip, json, sqlite3, shutil, tempfile, re, unicodedata, difflib
from pathlib import Path
from collections import Counter, defaultdict
from urllib.request import urlopen,Request
from concurrent.futures import ThreadPoolExecutor
import duckdb

def slug(s):
    k = s.removeprefix('espn-')
    url = f'https://site.api.espn.com/apis/site/v2/sports/soccer/{k}/scoreboard?dates=2026&limit=1000'
    try:
        req = Request(url,headers={'User-Agent':'NFElo club source audit/1.0'})
        d = json.load(urlopen(req,timeout=18))
        groups = defaultdict(Counter)
        sample = {}
        for e in d['events']:
            c=e['competitions'][0]
            key=(e['season'].get('year'),e['season'].get('slug'))
            groups[key][str(c.get('leg'))+'/'+str(c.get('neutralSite'))]+=1
            sample[key]=(e.get('name'),e.get('date'),c.get('notes'))
        for key in groups:
            print('STAGES',k,key,dict(groups[key]),str(sample[key])[:180],flush=True)
    except Exception as er:print('REMOTE',k,str(er),flush=True)

def norm(s):
    return ' '.join(x for x in re.findall('[a-z0-9]+',unicodedata.normalize('NFKD',s).encode('ascii','ignore').decode().lower()) if x not in ('fc','sc','club','cd','as','ca','cf','ac','afc'))

def report():
    targets = ['arg.copa','afc.champions','afc.cup','afc.cup_qual','chi.super_cup','ksa.kings.cup','col.copa','bra.camp.paulista','bra.camp.carioca','bra.camp.gaucho','bra.camp.mineiro','caf.champions','caf.confed','chi.copa_chi']
    with ThreadPoolExecutor(4) as pool:list(pool.map(slug,targets))
    with tempfile.TemporaryDirectory() as t:
        p = Path(t) / 'observations.sqlite'
        with gzip.open('club-state/observations.sqlite.gz') as src, p.open('wb') as dst:
            shutil.copyfileobj(src, dst)
        db = sqlite3.connect(p)
        conn=duckdb.connect()
        conn.execute("""create view matches as from read_parquet('club-state/input/matches/**/*.parquet',hive_partitioning=false)""")
        conn.execute("""create view clubs as from 'club-state/input/clubs.parquet'""")
        clubs=conn.sql("""with all_games as (select day,home as id,home_tier as tier,kind from matches union all select day,away,away_tier,kind from matches)
            select code,name,country,continent,strftime(max(day),'%Y-%m-%d'),arg_max(tier,day) filter(where kind='league' and day>='2023-01-01'),arg_max(tier,day),count(*) from clubs left join all_games on id=club group by all""").fetchall()
        lookup=defaultdict(list)
        for c in clubs:
            for word in set(norm(c[1]).split()):lookup[word].append(c)
        found={}
        known={i for i, in db.execute("select id from provider_clubs where provider='espn'")}
        for sid,payload in db.execute("SELECT source, payload FROM observations WHERE source LIKE 'espn-%'"):
            r=json.loads(payload)
            if r.get('lifecycle')!='unresolved' or (r.get('date') or '')[:4]!='2026':continue
            if r.get('home_goals') is None or r.get('away_goals') is None:continue
            area=sid[5:].split('.')[0]
            co=dict(arg='argentina',bra='brazil',chi='chile',per='peru',col='colombia',chn='china',ksa='saudi-arabia',afc='Asia',caf='Africa').get(area)
            if not co:continue
            for side in ('home','away'):
                pid=r.get(side+'_id')
                if pid in known or not pid:continue
                label=r.get(side+'_name')
                found[pid]=(co,label)
        for pid,(co,label) in sorted(found.items(),key=lambda i:i[1]):
            n=norm(label)
            def score(c):
                x=norm(c[1])
                return max(difflib.SequenceMatcher(None,n,x).ratio(), .87 if (' '+n+' ') in (' '+x+' ') or (' '+x+' ') in (' '+n+' ') else 0)
            pool=[c for c in clubs if co in c[2:4] and c[1] and norm(c[1])]
            options=sorted(((score(c),c) for c in pool),reverse=True,key=lambda v:v[0])[:4]
            print('LOOK',co,pid,label,'>>',json.dumps([c for s,c in options if s>=.48],ensure_ascii=False),flush=True)
        for co in ('Africa','Asia'):
            print('CODES',co,sorted({c[2] for c in clubs if c[3]==co}))
        print('LEAGUES',conn.sql("""select kind,count(*),min(day),max(day) from matches group by kind""").fetchall())
        db.close()
if __name__=='__main__':report()
