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
        codes = {i: (code,name,country) for i,code,name,country in conn.sql('select club,code,name,country from clubs').fetchall()}
        ids = {(p,i): codes.get(c) for p,i,c in db.execute('select provider,id,club from provider_clubs')}
        for row in db.execute("select payload from identity_bindings"):
            for pid,item in json.loads(row[0]).get('teams',{}).items():ids['espn',str(pid)] = codes.get(item['club'])
        for sid,payload in db.execute("select source,payload from raw_routes where source like 'espn-%' or source like 'fotmob-%' or source like 'gsa-%'"):
            if sid not in ('gsa-78169','fotmob-9305','gsa-77984','gsa-78160','gsa-78166','gsa-81177','fotmob-8965','fotmob-9213','fotmob-9468','fotmob-10619','fotmob-131','fotmob-120','fotmob-536','fotmob-9942','fotmob-273','fotmob-9464','fotmob-9067','gsa-77978','gsa-78170','gsa-77985','espn-caf.champions','espn-caf.confed','espn-afc.champions','espn-afc.cup','espn-afc.cup_qual','espn-arg.copa','espn-arg.2','espn-arg.3','espn-bra.copa_do_brazil','espn-bra.camp.paulista','espn-bra.camp.gaucho','espn-bra.camp.carioca','espn-bra.camp.mineiro','espn-chi.1','espn-chn.1','espn-ksa.1','espn-per.1'):continue
            pp=sid.split('-')[0]
            teams={}
            for e in json.loads(payload):
                for k in ('home','away'):
                    i=str(e.get(k+'_id'))
                    lab = e.get(k+'_name') or ''
                    if pp=='gsa':i=json.dumps([sid,i,' '.join(unicodedata.normalize('NFKC',lab).casefold().split())],ensure_ascii=False,separators=(',',':'))
                    teams[i]=(lab,ids.get((pp,i)))
                if sid in ('espn-afc.champions','espn-afc.cup','espn-afc.cup_qual') and str(e.get('kickoff',''))[:7] in ('2026-04','2026-05','2026-08'):
                    print('ASIA',sid,e['id'],e['kickoff'],e.get('venue_country'),e['home_name'],e.get('home_id'),e['away_name'],e.get('away_id'),e.get('status'),e.get('lifecycle'),e.get('leg'))
                if sid=='espn-bra.copa_do_brazil' and (str(e.get('home_id')) in found or str(e.get('away_id')) in found):
                    print('BRA',e.get('kickoff'),e['home_name'],e.get('home_id'),e['away_name'],e.get('away_id'))
            for i,(label,binding) in teams.items():
                print('LINK',json.dumps([sid,i,label,binding],ensure_ascii=False))
        for c in clubs:
            if c[2] in ('brazil','argentina','chile','colombia','saudi-arabia','china-pr','peru','zambia','guinea-bissau','gambia','south-sudan','zanzibar','congo-dr','comoros','kenya','equatorial-guinea','gabon','mozambique','niger','angola','lesotho','cameroon','burkina-faso'):
                print('ALT',json.dumps(c,ensure_ascii=False))
        db.close()

if __name__=='__main__':report()
