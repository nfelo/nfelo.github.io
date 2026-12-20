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
            ledger_sync.write_json(proof,new)
            sums=Path('club-state/CHECKSUMS.json')
            sh=json.loads(sums.read_text())
            print("FORMAT",sh[proof.name])
            sh[proof.name]=hashlib.sha256(proof.read_bytes()).hexdigest()
            ledger_sync.write_json(sums,sh)
    original=ledger_sync.club_lineage.consolidate
    def track(con):
        result=original(con)
        print("COPIES",con.sql("""select distinct r.match_id,r.day,r.home,r.away,r.competition,r.home_goals,r.away_goals,r.source_ref from raw r join moved m using(match_id)
          where year(r.day)=2026 and (m.old_home in (select unnest(?)) or m.old_away in (select unnest(?))) and r.match_id not in (select match_id from accepted)""",params=[list(ledger_sync.club_lineage.BR_ALIASES)]*2).fetchall())
        return result
    ledger_sync.club_lineage.consolidate=track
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
    print("BRSTATE",report['identities']['brazil_state_matches_2026'])
    print("COUNTS",c.execute("""with sides as (select day,kind,home as code,home_tier as tier from games where hc='brazil'
        union all select day,kind,away,away_tier from games where ac='brazil')
        select tier,count(distinct code),count(distinct code) filter(where kind='league') from sides where year(day)=2026 group by tier order by tier""").fetchall())
    print("CAF",c.execute("select day,leg,status,rating_outcome from games where home in ('ce5f4f46ae4d3','c4613fcba611f') and away in ('ce5f4f46ae4d3','c4613fcba611f') and year(day)=2025").fetchall())
    ids=["live_7724e34f7274715da5c7d27b7ed","live_773eead927f4b96779702332e90","live_6113fef01dde4b3f9cb214fbc99","live_ec46f9423504d4ace6298c2c2b7","live_02ffdfa502cc848d34fc03d5a93","live_af621b3d1ad600a14420e9ba322","live_29d76a903ad7db8fcb4e9f895a5","live_974e38bd64c7ac8388cdc07b2ed","live_f98cec658974d972cf6c8101950","live_ef5fa3612991302bec2bb47a394","live_ea1c8ed8f8113feb52fb6d83313","live_f8926581b45cc370b56e23c6f98","live_7ef19932fd389862c5f3f8c7a64","live_039148ff2de997463492c439dc4","live_f091b4c60b0484d029f0028842a","live_6c27140f6558b71b72dab9a9b79","live_a9e395440b0aa110a250e43a0ab","live_8d3fdf9b3e865cc5e6e128d2da3","live_fb17f65383e3b57bb20a045247b","live_fb2d3390aa43b7dbca350f93cfb","live_49f8a6f10107b8e24e8aa414964","live_99bb8916175c430b033a7916c58","live_47887873a82ed145a9e2d6b696b","live_3de8e96cffed8981af3903626a3","live_11998944d0469c9f88bf7d27c93","live_701e1fac54fe7f588e8a52c76a4","live_ef234f110b05add96703d422f2b","live_e4ddcfbfc13c2de1951a35dca84","live_be9ddc65d269c4d0d4ae3c0d3eb","live_c684662cac0c8da72a374b7b2a6","live_a7f4610850ee5d18ace9ea70284","live_81812d2bac70cdf76bcb849b89f","live_48250d043df6de6b9bfb1736e80","live_0bb502dfb85dad01169469c2579","live_356abdc3a193a901acf68ec8521","live_ed9382363b2159485b5462e5260","live_87d790e62fb08adc03f30a88c3f","live_407af9df2952c96f2abf5ad2bb6","live_0edf5fff281e6e3ca5c987916a8","live_b99b2d2c8bd4f89e50f50da315c","live_12cb57feaff7fc574a4f071319d","live_2b0f2ab14c39e5d9295a24ec21d","live_bed2cd9faaba4d2212925993bb6","live_0faa8f4c9d9679415dd38cbe4b2","live_83829c89ed3751c0976436a0230","live_c13926332ab29f00a2182a57a17","live_6c3479a77f48ff3541cb2aaa6db","live_1c11245f53bf64abbc2a1ea2420","live_e9cd46f577eaa9b11b8db420658","live_3626ab060f0f30ce1922c76f6a4","live_5e6cd5af23e0d317a7249a6e0bc","live_ac1578edbed8ee93066e63b4703","live_cffe328cda21d206ab9dc524c3f","live_d5a40e3c013a30cd8602bc97f38","live_1c53d3557ee12b3758f1b52d953","live_1374a0d147d30510f45026c6fdf","live_593e20600e65f9d87a503361d4c","live_aba2043c2a2e638a0868880a52a","live_6c449901307e285768a903fccd0","live_e2dfc3b40f7631b3796befab6c0","live_f4f366cefc8876accbb6548acfb","live_4e3cd38bef34c9c754e6eac700e","live_a3d059c0e16424efd0ba218612c","live_cbb8e70055a7c3b9787e976e29a","live_9a5b5d485958da4e3bcf4ab5ef8","live_e1c3ee76ab9d4c1c715e32166a6","live_e45d6d6634aaafa753782d07d5f","live_7edec852df60e375e00c1cfb1ca","live_61d8bceacac3c176798c70ec485","live_2b0d47f8d8ca0e05adc27ff557f","live_0495231cff4ca2b0dd58586e3e4","live_99ceb12499d22de529724e6f22d","live_42e8ce00ae36a186bcd864af5fc","live_30c4c0f79f70a575023c9204966","live_1bcaeb195b77b9ab9701051c0fe","live_e06fdd9ce7bef3e4af5fc71a0e1","live_1a6bc1331aad81b7ceaca2d3d45","live_a0008bb5c466f4cfe058c2b2e4b","live_b77306f2bcf9d196284b6d1b6a3","live_b31ed528834b74e7bae49eb92f0","live_438ffeb4ec6a72c7077c771aa6b","live_07b93039c8b2c2405d40142920c","live_599500c1a264027cf9994ca0571","live_19291393d4b902677c2a88ba2be","live_b1048aad278b423e578068185ee","live_ccbf3b311921e3e817ce127e8f2","live_7891ec0838fb0f1bb222e8baa14","live_a915ea9d79a19f59fc5104fb19a","live_d2e85b9b910a057b6f95c4061c4","live_1f28aa14adb5683a22712712772","live_93bfd1577b7f77bf676d37d79b8","live_708d9cb9dc18fcdb638f352938d","live_df063562ed22c982c6c97609cfd","live_c81171a50a3c8bc79591c4d70aa","live_e3201d0e2d09c8e6de41fe30c92","live_329e331efb345fca6a19bc99544","live_572b32722927370bc0a1e1e2a32","live_5ae4bcad7976ed426ec0d063d68","live_12f9f733fd96133e44cc4b8550b","live_81acff4524e70b063eb688efb87","live_4ac31012f04fd43614ce0ea9937","live_08ac27d7978ddfbbd4c6c618119","live_ac8fb39c3ff5e933b2cd7ca8e53","live_79bf1a0df5d38a31dd3c557709a","live_0bfa19fcd831c087785dbed297b","live_07f3e6b9168d49b53c191863165","live_b0fde94e975eba7d7dfd18a6b59","live_2378297e7d3e463b6f7fb244dcd","live_2be119e29281860ba9724026064","live_0845d62375ffe36ea53ca3ee657","live_4d19d33f9996dac612a15ad5689","live_125323beef42188d67af24d2ce9","live_faa530bfc635e224f35ace016ac","live_8714724f50a0786bd300e228cef","live_685cc6d94c55c330ba769de64d5","live_01e35e3c95deab80589e6815d6f","live_7679d955f226c85d5a483adad30","live_8d4f348892cc794655249b01f14","live_46cd9111e279c3a47dfe1d582f1","live_f06660a5d67390f520d78cde4e1","live_d85e85e2f0db5499703c5a4bbed","live_cf328f9a5db5cd58bfa67b77573","live_a29fd4d9321ad91b5f33cbd8ead","live_640214b6d42a9834d16cc017815","live_1546ed6e2b2ab7b4205cb316a39","live_71ea8eee6c986373f97f7d2c7d0","live_b75371a228232ed00f017f7abd8","live_d7c29a17a2767ac587bf1efbf60","live_d7959ef60fe455f68a38f83a60b","live_a2813f2f7df9d929477ce36f14d","live_46d7a176fa888270783efa67694","live_d4dafe5b0651dd4629c2262f1ca","live_d5eb5cfe7477aaf6a7b1f9c3550"]
    print("RESOLVED",c.execute("select result_basis,rating_outcome,count(*) from games where match_id in (select unnest(?)) group by 1,2",[ids]).fetchall())
    print("MISSING",c.execute('select count(*) from games where rating_outcome is null').fetchone())
    log("G", rows("""select match_id,day,hn,an,home_goals,away_goals,rating_outcome from games where day>='2010-09-01' and kind='continental'
         and (month(day)>=9 or month(day)<=6) and (hc='england' or ac='england' or hc='wales' or ac='wales')"""))
    log("N",rows("""WITH earliest as (select code,min(day) debut from (select day,home code from games union all select day,away from games) group by code)
         select g.match_id,g.day,g.hn,g.an,g.competition,h.debut hd,a.debut ad from games g join earliest h on h.code=g.home join earliest a on a.code=g.away
         where g.match_id in ('adbf18d4bd4caddced1681aa5aec3289','aef0e1274a5b1ad3212551f05e4604c9','6a069fb0d8f4f94b4618e2b9b6d66888','63b2fe6fe729e7f1e3070943e55f16b8','88c5b103bd6f46af1c242001805b8974','f7d8c1c8d38944245b0dff9796dbcb07','889579524553fbe6f7cd2e373e16d68f','5d97686123107a33a6f76e5ca4354002','d38034f5d957694f0f4e5cc7ac1fdea4','a330f7757a281ae0c8986732c120680a','a71cbe39fa6a85145120e159051176a1','ab4f385cf103ab0895140db38d4bbc2c','22aaa657aeb2a15f491a3fb4d4218d14','ca7d865b2abaa426807db3bd0d328673','0eab77d2cc144068bd5125930d4d5ff9','75517e85f14ea2f2406716600e02ea47','21bd5dc8f48e4b4aaafdca5859e3a79f','e9f0d1ad77851311574ca79c6053f42d','35f2ec951443740b8a565a00bc34d8e4') order by g.day"""))
    log("BRS",rows("""select distinct t.home,t.hn from games t where t.hc='brazil' and year(day)=2026 and t.home_tier is null"""))
    c.close()
    from world_model import refresh_history
    hist,exc=refresh_history(db,json.load(open('scripts/club_world/evidence/calibration-history.json')),[],None)
    print("HISTORY",len(hist),len(exc),exc[:3])
