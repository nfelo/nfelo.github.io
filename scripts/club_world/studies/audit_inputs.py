import duckdb, json, sqlite3, tempfile, gzip, shutil
import ledger_sync
from pathlib import Path
from collections import Counter
with tempfile.TemporaryDirectory() as work:
    t=Path(work)
    db=t/'review.duckdb'
    realresolve=ledger_sync.resolve_changes
    def track(con,*args):
        realresolve(con,*args)
        for q in ["select i.match_id,i.day,i.home,i.away,i.competition_key,i.source_ref,i.status,i.neutral,i.home_goals,i.away_goals,e.match_id,e.competition_key,e.source_ref,e.status,e.neutral,e.home_goals,e.away_goals,e.competition,e.leg,i.leg from candidate_clashes k join incoming i using(match_id) join accepted e on e.match_id=k.archived_id",
                  "select * from sides where code in (select code from ov_ambiguous) and y>=2025",
                  *["select * from ov_"+t+"_rules where code in ('c43c2b67e4cee','c19c3d67ea359','c90ff31621d45','c237e950f8e60','c44327e882c13','c1033d8ce323d','c3650bd6837f3','c485c4160af92','c71b08adce4f0','cbd0567f3a55a') "+("and y>=2024" if t in ("year","recent") else "") for t in ('scope','recent','year')]]:
            print("QUERY",q[:32])
            for r in con.execute(q).fetchall():print("RULE",*r)
    ledger_sync.resolve_changes=track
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
    log('C',rows("""select s.match_id hold_id,g.match_id,g.day,g.home,g.hn,g.away,g.an,g.home_goals,g.away_goals,g.competition,g.status,g.source_ref from src s join held on s.match_id=id join games g on abs(g.day-s.day)<=1 and g.hc=s.hc and g.home_goals=s.home_goals and g.away_goals=s.away_goals and g.kind=s.kind where s.hc in ('brazil','argentina') AND reason='unresolved club identity' """))
    log('J',rows("""select distinct home,hn,away,an,competition from games where day>='2026-01-01' and (lower(hn) like '%mangasport%' or lower(an) like '%mangasport%' or lower(hn) like '%rahimo%' or lower(an) like '%rahimo%')"""))
    log('B',rows("""select home,hn,any_value(home_tier) tier,competition,count(*) n from games where hc='brazil' and season=2026 and kind='league' group by home,hn,competition"""))
    print("COLUMNS",c.execute("describe clubs").fetchall())
    print("MANIFEST",json.load(open('club-state/CHECKSUMS.json')).keys().__len__())
