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
        for s,payload in db.execute("select source,payload from raw_routes where source like 'espn-%'"):
            if not s.startswith(('espn-caf.','espn-afc.')): continue
            prior=defaultdict(set)
            for e in json.loads(payload):
                if str(e.get('kickoff'))[:4]!='2026':continue
                if e.get('home_id') in found:prior[e['home_id']].add(e.get('venue_country'))
                if e.get('status')=='F' and not e.get('leg') and not e.get('round_name') and e['kickoff'][:7]=='2026-04':
                    print("LEGS",s,e.get('id'),e['home_name'],e['away_name'],e.get('venue_country'),e['kickoff'])
            for pid,v in prior.items():print("HOME",pid,found[pid][-1],v)
        for sid,payload in db.execute("select source,payload from raw_routes where source like 'gsa-%' or source like 'fotmob-%'"):
            matches=set()
            for e in json.loads(payload):
                for k in ('home','away'):
                    name=e.get(k+'_name') or ''
                    if re.search(r'madryn|maip[uú]|[uU]rquiza|[dD]ock [sS]ud|[cC]oncepci[oó]n|moquegua|diriy|dirai|tongliang|chongqing|jujuy|caseros|estudiantes ba|burzaco|merlo|nairobi|scottland|nigelec|[a]fad|canchungo|saudi.*ula|kitchee|al tai |sousa|gama df|sampaio correa rj|ji-paran|capivariano|madureira|velo clube|[bB]angu|[iI]vinhema|[nN]oroeste|[bB]etim|[pP]rimavera|[mM]anaus|[jJ]oinville|[cC]ianorte|[aA]raguai[aâ]|[oO]per.rio MS|[cC]apital DF|[mM]aguary|[aA]lagoinhas|[iI]mperatriz|[fF]errovi.ria|[tT]irol|[gG]alvez|[pP]iau[ií]|[pP]antanal|[cC]astanhal|[oO]ratorio',name,re.I):
                        matches.add((name,str(e.get(k+'_id'))))
            if matches:print("PROVIDER",sid,sorted(matches))
        for c in clubs:
            if re.search(r'madryn|maip[uú]|urquiza|dock sud|concepci[oó]n|moquegua|diriy|dirai|tongliang|chongqing|jujuy|caseros|estudiantes ba|burzaco|merlo|nairobi|scottland|nigelec|afad|canchungo|bentiu|medina united|diarra|atomic|ngome|acad.mie de football|sidama|mighty wanderers|AS PORT$|al arabi|al ula|ashanti gold|manila digger|jamus|al ghazal|douanes|KVZ|AS ZAM|UNAM FC|TP mazembe|^gama$|sousa|gama df|sampaio correa rj|ji-paran|capivariano|madureira|velo clube|bangu|ivinhema|noroeste|betim|primavera|manaus|joinville|cianorte|araguai[aâ]|oper.rio MS|capital DF|maguary|alagoinhas|imperatriz|ferrovi.ria|tirol|galvez|piau[ií]|pantanal|castanhal|oratorio',c[1],re.I):
                print("CLUB",json.dumps(c,ensure_ascii=False))
        db.close()

if __name__=='__main__':report()
