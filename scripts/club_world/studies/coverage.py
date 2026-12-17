"""Count held 2026 club results and identify recurring coverage gaps without downloading anything."""
import gzip, json, sqlite3, shutil, tempfile
from pathlib import Path
from collections import Counter, defaultdict
import duckdb

def report():
    with tempfile.TemporaryDirectory() as t:
        p = Path(t) / 'observations.sqlite'
        with gzip.open('club-state/observations.sqlite.gz') as src, p.open('wb') as dst:
            shutil.copyfileobj(src, dst)
        db = sqlite3.connect(p)
        issues = defaultdict(Counter)
        unknown = defaultdict(Counter)
        tiers = defaultdict(Counter)
        for sid,payload in db.execute("SELECT source, payload FROM observations WHERE source LIKE 'espn-%' OR source LIKE 'gsa-%'"):
            r = json.loads(payload)
            if r.get('lifecycle')!='unresolved' or (r.get('date') or '')[:4]!='2026':continue
            if r.get('home_goals') is None or r.get('away_goals') is None:continue
            why = r['reasons'][0].split(':')[0]
            issues[sid][why]+=1
            if why.startswith('unknown_') and '_identity' in why:
                side = why.split('_')[1]
                unknown[sid][str(r.get(side+'_id'))+'='+str(r.get(side+'_name'))]+=1
            if why=='unknown_current_tier':
                side = 'away' if 'home_tier' in r else 'home'
                tiers[sid][str(r.get(side+'_id'))+'='+str(r.get(side+'_name'))]+=1
        for s in sorted(issues):
            print('HELD',s,dict(issues[s]),flush=True)
            if s.startswith('espn-') and s.split('-')[1].split('.')[0] in ('afc','caf','arg','bra','per','chi','col','chn','ksa','mar','egy','jpn','ecu'):
                for label,bucket in [('ID',unknown),('TIER',tiers)]:
                    if bucket[s]:print(label,s,'|'.join(f'{a} {b}' for a,b in bucket[s].most_common()),flush=True)
        print('COLUMNS',duckdb.sql("SELECT * FROM 'club-state/input/clubs.parquet' LIMIT 1").columns)
        db.close()

if __name__=='__main__':report()
