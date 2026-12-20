import duckdb, json, sqlite3, tempfile, gzip, shutil
import ledger_sync
from pathlib import Path
from collections import Counter
with tempfile.TemporaryDirectory() as work:
    t=Path(work)
    db=t/'review.duckdb'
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
    log('D',rows("""select distinct home, hn, away, an, count(*) n from games where day>='2026-01-01' and hc='brazil' and home_tier=4 and kind='league' group by home,hn,away,an"""))
    log('O',rows("""select home,hn,away,an,day,home_goals,away_goals,status,leg,tie_key,source_ref,competition from games where day>='2025-01-01' and ((home='ce5f4f46ae4d3' and away='c4613fcba611f') or (day>='2026-01-29' and day<'2026-02-04' and (lower(hn) like '%paulo%' or lower(an) like '%santos%')) or (day>='2025-11-18' and day<'2025-12-05' and (lower(hn) like '%juventude%' or lower(an) like '%juventude%')))"""))
    log('K',rows("""select home, hn, min(day) since, max(day) last_game, competition, kind, count(*) n from games where (home in ('c9be5f07be43f','c260a546660d0','c65a40445caab','c2b0f7e19ddfa','c2f3d59f88205','c960b5f011216','c94d1fea8fb2f','cdf8f0d60837a','c406e3e3ebf1c','c64a17c9ed6b1','c3375396e8f9a','c0ed469ccc68b','cfc8ac74427a8','cdeca9f1571a0','ca8bc682d85f9','c641c1799f50d')) group by home,hn,competition,kind"""))
    log('F',rows("""select distinct m.home, m.hn,m.away,m.an,m.day,m.status,m.leg,m.source_ref,m.home_goals,m.away_goals,m.competition from games m join src s on (m.home=s.home and m.away=s.away or m.home=s.away and m.away=s.home) and abs(m.day-s.day)<=35 and m.kind=s.kind join held on s.match_id=id where reason='regulation outcome unavailable'"""))
    log('V',rows("""select home,hn,away,an,day,home_goals,away_goals,status,leg,tie_key,source_ref,competition from src where source_ref in ('fotmob-9851:5750747','fotmob-9464:1000015007','fotmob-11646:1000021805','fotmob-9039:6690248')"""))
