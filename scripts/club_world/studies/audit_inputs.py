import duckdb, json, sqlite3, tempfile, gzip, shutil
import ledger_sync
from pathlib import Path
from collections import Counter
with tempfile.TemporaryDirectory() as work:
    t=Path(work)
    db=t/'review.duckdb'
    from cup_evidence import checked_scores
    import hashlib
    with gzip.open('club-state/observations.sqlite.gz') as f,(t/'routes.db').open('wb') as out:shutil.copyfileobj(f,out)
    with sqlite3.connect(str(t/'routes.db')) as aux:
        print('TABLES',aux.execute("select name from sqlite_master where type='table'").fetchall())
        if aux.execute("select count(*) from sqlite_master where name='observations'").fetchone()[0]:
            obs=[(sid,json.loads(p)) for sid,p in aux.execute("SELECT source,payload FROM observations ORDER BY source,event_id") if sid.startswith(('espn-','fotmob-'))]
            print('OBS',len(obs))
        else:
            obs=[]
        with duckdb.connect() as u:
            u.execute("create view clubs as from 'club-state/input/clubs.parquet'")
            u.execute("create view matches as from read_parquet('club-state/input/matches/**/*.parquet',hive_partitioning=false)")
            if not obs:
                from club_identity import Resolver
                mapping={sid+':'+e['id']:e for sid,body in aux.execute("select source,payload from raw_routes") if sid.startswith(('espn-','fotmob-')) for e in json.loads(body) if e.get('status') in ('P','E')}
                for row in u.execute("select source_ref,home,away,day::VARCHAR,kind,leg,aggregate_before_home from matches where source='v10-live' and status in ('P','E')").fetchall():
                    ref,h,a,day,kind,leg,before=row
                    if ref not in mapping:continue
                    r=mapping[ref]
                    if any(aux.execute("select club from provider_clubs where provider=? and id=?",(r['provider'],r[side+'_id'])).fetchone()!=(idx,) for side,idx in (('home',h),('away',a))):continue
                    obs.append((ref.split(':')[0],dict(r,home=h,away=a,date=day,kind=kind,leg=leg,aggregate_before_home=before)))
            new=checked_scores(obs,u)
            old=json.load(open('club-state/cup-evidence.json'))
            print('UPDATED',len(new),len(old),len(set(new)-set(old)),len(set(old)-set(new)))
            for key in new:
                if new[key]!=old.get(key):print("EVIDENCE",key,new[key]['ref'],new[key].get('phase_outcome'))
            proof=Path('club-state/cup-evidence.json')
            ledger_sync.write_json(proof,{**old,**new})
            sums=Path('club-state/CHECKSUMS.json')
            sh=json.loads(sums.read_text())
            print("FORMAT",sh[proof.name])
            sh[proof.name]=hashlib.sha256(proof.read_bytes()).hexdigest()
            ledger_sync.write_json(sums,sh)
    report=ledger_sync.build(Path('club-state'),db)
    print("REPORT",report['matches'],report['through'],Counter(r['reason'] for r in report['holds']))
    c=duckdb.connect(str(db))
    c.execute("create view source_clubs as from 'club-state/input/clubs.parquet'")
    c.execute("create view src as select m.* replace(h.code as home,a.code as away),h.name hn,a.name an,h.country hc,a.country ac from read_parquet('club-state/input/matches/**/*.parquet',hive_partitioning=false) m join source_clubs h on h.club=m.home join source_clubs a on a.club=m.away")
    c.execute("create view games as select m.* replace(h.code as home,a.code as away),h.name hn,a.name an,h.country hc,a.country ac from cup_matches_for_rating m join clubs h on h.club=m.home join clubs a on a.club=m.away")
    c.execute("create temp table held(id varchar,reason varchar)")
    if report['holds']:c.executemany("insert into held values (?,?)", [(r['match_id'],r['reason']) for r in report['holds']])
    def rows(q):
        result=c.execute(q)
        return [dict(zip([col[0] for col in result.description],r)) for r in result.fetchall()]
    def log(k,items):
        for r in items:print(k,json.dumps(r,default=str,ensure_ascii=False,separators=(',',':')))
    log('H',rows("select m.source_ref,reason,m.hn,m.an,m.day from src m join held on match_id=id order by reason,day"))
    print("ALIASES",len(report["identities"]["linked_duplicates"]))
    log('X',rows("""select s.source_ref,s.day,g.match_id,g.home,g.away,g.status,g.leg,g.rating_outcome,g.result_basis from src s join games g using(match_id) where s.source='v10-live' and s.status in ('P','E') and g.day>='2025-01-01'"""))
    print("ENTRY",c.execute("select * from games where day='2025-09-20' and hn='Rahimo'").fetchone())
