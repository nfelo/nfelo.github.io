"""Apply the reviewed history to the updater's current, checksummed input partitions."""
import hashlib
import csv
import json
from pathlib import Path
import os
import tempfile
import duckdb
import club_lineage
import history_import
import division_history

ROOT = Path(__file__).resolve().parent
OVERLAY = ROOT / "overlay"
KEYS = ("day", "home", "away", "home_goals", "away_goals", "competition_key")
FIELDS = ("day","season","home","away","home_goals","away_goals","competition","competition_key","kind",
          "home_tier","away_tier","neutral","cross_border","status","leg","tie_key","round_name","source",
          "source_ref","aggregate_before_home","aggregate_after_home")
ROSTER = ("code","name","country","country_name","country_code","continent","identity","resolution")


def digest(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def read_json(path):
    return Path(path).read_text(encoding="utf-8")


def write_json(path, value):
    temp=path.with_suffix(".tmp")
    temp.write_text(json.dumps(value,ensure_ascii=False,allow_nan=False,sort_keys=True,indent=2,default=str)+"\n",encoding="utf-8")
    os.replace(temp,path)


def verified_parts(bundle):
    manifest=json.loads(read_json(bundle/"MANIFEST.json"))
    sums=json.loads(read_json(bundle/"CHECKSUMS.json"))
    if digest(bundle/"MANIFEST.json") != sums["MANIFEST.json"]:
        raise ValueError("Upstream manifest checksum mismatch")
    paths={}
    fingerprint=hashlib.sha256()
    for table,spec in manifest["tables"]["input"].items():
        if table not in ("matches","clubs"):
            continue
        files=[]
        for name in spec["files"]:
            path=(bundle/name).resolve()
            if not path.is_relative_to(bundle.resolve()/"input") or digest(path)!=sums[name]:
                raise ValueError("Missing or changed input partition: "+name)
            fingerprint.update((name+"\0"+sums[name]).encode())
            files.append(str(path))
        paths[table]=files
    if "cup-evidence.json" in sums:
        path=bundle/"cup-evidence.json"
        if digest(path)!=sums[path.name]:
            raise ValueError("Cup evidence checksum mismatch")
        fingerprint.update((path.name+"\0"+sums[path.name]).encode())
    return paths, fingerprint.hexdigest(), manifest["tables"]["input"]


def parquet_view(con, name, paths):
    literals = ",".join("'" + str(path).replace("'", "''") + "'" for path in paths)
    con.execute(f"CREATE TEMP VIEW {name} AS SELECT * FROM read_parquet([{literals}])")


def source(con, parts, specs):
    for k in ("clubs","matches"):
        parquet_view(con,"up_"+k,parts[k])
        n=con.execute("SELECT count(*) FROM up_"+k).fetchone()[0]
        if n!=specs[k]["signature"]["count"]:
            raise ValueError("Unexpected upstream row count for "+k)
    for table,key in [("up_clubs","code"),("up_clubs","club"),("up_matches","match_id")]:
        if con.execute(f"SELECT count(*)<>count(DISTINCT {key}) FROM {table}").fetchone()[0]:
            raise ValueError("Non-unique key in "+table)
    con.execute("""CREATE TEMP TABLE raw AS
       SELECT m.* REPLACE(h.code AS home,a.code AS away) FROM up_matches m
       JOIN up_clubs h ON m.home=h.club JOIN up_clubs a ON m.away=a.club""")
    if con.execute("SELECT count(*) FROM raw").fetchone()[0]!=specs["matches"]["signature"]["count"]:
        raise ValueError("A source club ID is unresolved")


def overlay_objects(con, overlay):
    metadata=json.loads(read_json(overlay/"manifest.json"))
    for name,checksum in metadata["files"].items():
        file=overlay/name
        if digest(file)!=checksum:
            raise ValueError("Reviewed overlay checksum mismatch: "+name)
        if file.suffix==".parquet":
            parquet_view(con,"ov_"+file.stem,[file])
    return metadata


def confirm_regulation(con,evidence,*,before_alias=False):
    """Validate regulation evidence against the provider IDs before club redirects."""
    sides = "evidence_sides" if before_alias else "incoming"
    con.execute("""CREATE TEMP TABLE timed_scores(
        match_id VARCHAR PRIMARY KEY, ref VARCHAR, played DATE, home VARCHAR, away VARCHAR,
        hg INTEGER, ag INTEGER, status VARCHAR, leg INTEGER, margin INTEGER,
        gh90 INTEGER, ga90 INTEGER, source_url VARCHAR)""")
    rows=[]
    for mid,r in evidence.items():
        goals=r.get("goals")
        if not goals or len(goals)!=2 or not all(type(g) is int and g>=0 for g in goals):
            continue
        eid=r['ref'].split(':')[-1]
        if not eid.isdigit() or not r['ref'].startswith('espn-'):
            continue
        rows.append([mid, r['ref'],r['day'],r['home'],r['away'],r['hg'],r['ag'],r['status'],
                     r['leg'],r['before'],*goals,'https://www.espn.com/soccer/match/_/gameId/'+eid])
    if rows:
        con.executemany("INSERT INTO timed_scores VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",rows)
    con.execute(f"""CREATE TEMP TABLE live_regulation AS
        SELECT i.match_id, CASE WHEN gh90>ga90 THEN 0 WHEN gh90=ga90 THEN 1 ELSE 2 END AS outcome_90,
               t.source_url
        FROM {sides} i JOIN timed_scores t ON i.match_id=t.match_id AND i.source_ref=t.ref
            AND i.home=t.home AND i.away=t.away AND i.day=t.played
            AND i.home_goals=t.hg AND i.away_goals=t.ag AND i.status=t.status
            AND i.leg=t.leg AND i.aggregate_before_home IS NOT DISTINCT FROM t.margin
        WHERE i.source='v10-live' AND i.status IN ('P','E') AND i.leg IN (0,2)
          AND t.gh90<=t.hg AND t.ga90<=t.ag
          AND t.gh90 + CASE WHEN i.leg=0 THEN 0 ELSE t.margin END = t.ga90
          AND (i.status!='P' OR (i.leg=0 AND t.hg=t.ag) OR (i.leg=2 AND i.aggregate_after_home=0))""")

    # A verified shootout or extra-time phase establishes an outcome
    # without implying any particular pair of regulation goal counts.
    phases=[]
    for mid,r in evidence.items():
        outcome=r.get("phase_outcome")
        ref=r.get("ref","")
        if type(outcome) is not int or outcome not in (0,1,2) or r.get("goals") is not None:
            continue
        eid=ref.split(':')[-1]
        if not eid.isdigit() or not ref.startswith(('espn-','fotmob-')):
            continue
        fotmob=ref.startswith('fotmob-')
        if fotmob:
            if (r.get('phase_basis')!={'P':'afterpenalties','E':'afterextra'}.get(r['status'])
                    or r['status'] not in ('P','E')):
                continue
            if r['leg']==2:
                if not before_alias or not r.get('first_leg'):
                    continue
                valid=con.execute("""SELECT count(*) FROM pending s JOIN raw f ON f.tie_key=s.tie_key
                    AND f.competition_key=s.competition_key AND f.season=s.season
                    AND f.home=s.away AND f.away=s.home AND f.leg=1 AND f.day<s.day
                    AND f.status='F' AND s.aggregate_before_home=f.away_goals-f.home_goals
                    WHERE s.match_id=? AND f.match_id=?""",[mid,r['first_leg']]).fetchone()[0]
                if valid!=1:
                    continue
        if r['status']=='P' and (not fotmob or r.get('kicks') is not None):
            kicks=r.get('kicks') or []
            if len(kicks)!=2 or any(type(k) is not int or k<0 for k in kicks) or kicks[0]==kicks[1]:
                continue
        link='https://www.fotmob.com/match/' if fotmob else 'https://www.espn.com/soccer/match/_/gameId/'
        phases.append([mid,ref,r['day'],r['home'],r['away'],r['hg'],r['ag'],r['status'],r['leg'],
                       r['before'],outcome,link+eid])
    if phases:
        con.execute("""CREATE TEMP TABLE reviewed_phases(
             match_id VARCHAR PRIMARY KEY, ref VARCHAR, played DATE, home VARCHAR, away VARCHAR,
             hg INTEGER, ag INTEGER, status VARCHAR, leg INTEGER, margin INTEGER,
             outcome INTEGER, source_url VARCHAR)""")
        con.executemany("INSERT INTO reviewed_phases VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",phases)
        con.execute(f"""INSERT INTO live_regulation
             WITH verified AS (SELECT t.*, CASE WHEN t.leg=0 THEN 0 ELSE t.margin END AS prior
               FROM {sides} i JOIN reviewed_phases t ON i.match_id=t.match_id AND i.source_ref=t.ref
                AND i.home=t.home AND i.away=t.away AND i.day=t.played
                AND i.home_goals=t.hg AND i.away_goals=t.ag AND i.status=t.status
                AND i.leg=t.leg AND i.aggregate_before_home IS NOT DISTINCT FROM t.margin
               WHERE i.source='v10-live' AND t.leg IN (0,2))
             SELECT match_id,outcome,source_url FROM verified
             WHERE prior IS NOT NULL AND hg>=-prior AND ag>=prior
               AND outcome=CASE WHEN prior<0 THEN 0 WHEN prior>0 THEN 2 ELSE 1 END
               AND ((status='P' AND hg+prior=ag) OR (status='E' AND hg+prior<>ag))""")

def historical_returns(c):
    """Match both archived legs exactly before attaching a verified return score."""
    verified=[]
    for r in json.loads(read_json(ROOT/'evidence/americas-returns.json')):
        first=r['first_leg']
        a,b=r['score_90']
        x,y=first['goals']
        if (a+y!=b+x or r['origin']>first['day'] or first['day']>=r['day']
                or r['outcome']!=(0 if a>b else 2 if a<b else 1)):
            raise ValueError('Inconsistent reviewed knockout '+r['match_id'])
        originals=c.execute("""SELECT match_id,day::VARCHAR,home,away,home_goals,away_goals,status,
                         competition,leg FROM accepted WHERE match_id IN (?,?) ORDER BY day""",
                         [first['id'],r['match_id']]).fetchall()
        expected=[(first['id'],first['day'],r['away'],r['home'],x,y,'F',r['competition'],0),
                  (r['match_id'],r['day'],r['old_home'],r['away'],*r['old_score'],r['old_status'],r['competition'],0)]
        if originals!=expected:
            # Never attach historical evidence to a changed fixture.
            continue
        if c.execute("""SELECT count(*) FROM accepted WHERE day BETWEEN ?::DATE-1 AND ?::DATE+1
                 AND home=? AND away=? AND match_id<>?""",
                 [r['day'],r['day'],r['home'],r['away'],r['match_id']]).fetchone()[0]:
            raise ValueError('Overlapping historical return '+r['match_id'])
        key='reviewed:'+first['id']
        c.execute("""UPDATE accepted SET leg=1,tie_key=?,aggregate_before_home=0,aggregate_after_home=?
                    WHERE match_id=?""",[key,x-y,first['id']])
        c.execute("""UPDATE accepted SET leg=2,tie_key=?,aggregate_before_home=?,aggregate_after_home=0,
                    home=?,home_goals=?,away_goals=?,status='P' WHERE match_id=?""",
                    [key,y-x,r['home'],a,b,r['match_id']])
        verified.append((r['match_id'],r['outcome'],r['source']))
    return verified


def link_duplicates(con):
    """Retain the archive ID only for a unique, identical, ordinary final."""
    # A new ID for a manual historical addition should not count the same fixture twice.
    con.execute("""CREATE TEMP TABLE candidate_clashes AS
       SELECT i.match_id, min(e.match_id) AS archived_id, count(*) n,
              bool_and(i.home_goals=e.home_goals AND i.away_goals=e.away_goals) AS same_score,
              bool_and(i.home_goals=e.home_goals AND i.away_goals=e.away_goals
                AND i.neutral=e.neutral AND i.cross_border=e.cross_border
                AND i.status='F' AND e.status='F' AND i.leg=0 AND e.leg=0
                AND i.tie_key IS NULL AND e.tie_key IS NULL AND i.source='v10-live'
                AND (i.competition_key=e.competition_key OR
                     (i.competition_key='public:espn-bra.camp.paulista'
                      AND e.competition='Campeonato Paulista' AND i.kind='state'
                      AND i.day=DATE '2026-01-31' AND i.source_ref='espn-bra.camp.paulista:762112'))) AS identical
       FROM incoming i JOIN (SELECT * EXCLUDE(disputed) FROM seen UNION ALL SELECT * FROM additions) e
       ON i.match_id<>e.match_id AND i.day=e.day AND i.home=e.home AND i.away=e.away AND i.kind=e.kind
       GROUP BY i.match_id""")
    con.execute("""CREATE TEMP TABLE new_collisions AS
       SELECT i.match_id FROM incoming i JOIN
         (SELECT day,home,away,kind FROM incoming WHERE home IS NOT NULL AND away IS NOT NULL
          GROUP BY ALL HAVING count(*)>1) d USING(day,home,away,kind)""")
    con.execute("""CREATE TEMP TABLE duplicate_links AS
       SELECT match_id,archived_id FROM candidate_clashes
       ANTI JOIN new_collisions USING(match_id)
       WHERE n=1 AND identical AND match_id NOT IN (SELECT match_id FROM additions)""")


def resolve_changes(con,evidence=None):
    fields=", ".join(
        f"CASE WHEN p.f_{f} AND r.{f} IS NOT DISTINCT FROM p.b_{f} THEN p.a_{f} ELSE r.{f} END AS {f}"
        for f in FIELDS)
    conflicts=" OR ".join(f"(p.f_{f} AND r.{f} IS DISTINCT FROM p.a_{f} AND r.{f} IS DISTINCT FROM p.b_{f})" for f in FIELDS)
    con.execute(f"""CREATE TEMP TABLE patched AS SELECT r.match_id,{fields},({conflicts}) IS TRUE AS disputed
         FROM raw r LEFT JOIN ov_edits p USING(match_id)""")
    # Previously reviewed IDs have exact per-match participant corrections. Rules apply to fresh IDs only.
    con.execute("""CREATE TEMP TABLE seen AS SELECT p.* FROM patched p JOIN ov_retained k USING(match_id)
                   WHERE NOT p.disputed""")
    con.execute("""CREATE TEMP TABLE additions AS SELECT * FROM ov_extra""")
    con.execute("""CREATE TEMP TABLE pending AS SELECT p.* FROM patched p ANTI JOIN ov_retained k USING(match_id)
                   ANTI JOIN ov_excluded x ON x.match_id=p.match_id AND x.guard_hash=hash(p.day,p.home,p.away,p.home_goals,p.away_goals,p.competition_key,p.kind,p.status)
                   WHERE NOT p.disputed""")
    con.execute(f"""CREATE TEMP TABLE sides AS
       WITH distinct_sides AS (
         SELECT DISTINCT home AS code,competition_key,year(day) AS y FROM pending
         UNION SELECT DISTINCT away,competition_key,year(day) FROM pending)
       SELECT s.*,COALESCE(y.dest,scope.dest,recent.dest,g.dest,
                 {club_lineage.competition_fallback('ov_')}) AS resolved
       FROM distinct_sides s
       LEFT JOIN ov_year_rules y ON y.code=s.code AND y.competition_key=s.competition_key AND y.y=s.y
       LEFT JOIN ov_scope_rules scope ON scope.code=s.code AND scope.competition_key=s.competition_key
       LEFT JOIN ov_recent_rules recent ON recent.code=s.code AND recent.competition_key=s.competition_key AND s.y>=recent.y
       LEFT JOIN ov_global_rules g ON g.code=s.code
       LEFT JOIN ov_ambiguous amb ON amb.code=s.code""")
    con.execute("""CREATE TEMP TABLE incoming AS SELECT p.* REPLACE(h.resolved AS home,a.resolved AS away)
        FROM pending p JOIN sides h ON h.code=p.home AND h.competition_key IS NOT DISTINCT FROM p.competition_key AND h.y=year(p.day)
        JOIN sides a ON a.code=p.away AND a.competition_key IS NOT DISTINCT FROM p.competition_key AND a.y=year(p.day)""")
    link_duplicates(con)
    con.execute("""CREATE TEMP TABLE holds AS
       SELECT match_id,'reviewed field changed by upstream' AS reason FROM patched WHERE disputed
       UNION ALL SELECT match_id,'unresolved club identity' FROM incoming WHERE home IS NULL OR away IS NULL OR home=away
       UNION ALL SELECT match_id,CASE WHEN n=1 AND same_score THEN 'different ID for a retained fixture' ELSE 'conflicting fixture on the same day' END FROM candidate_clashes
         ANTI JOIN duplicate_links USING(match_id)
       UNION ALL SELECT match_id,'overlapping new source fixtures' FROM new_collisions""")
    # The sidecar uses provider-facing club codes. Match it against the exact
    # pair before applying reviewed aliases (e.g. Juventude in the Copa do
    # Brasil). The alias only changes the code, never the order of the sides.
    con.execute("""CREATE TEMP VIEW evidence_sides AS
        SELECT i.* REPLACE(p.home AS home,p.away AS away) FROM incoming i
        JOIN pending p USING(match_id)
        WHERE i.home IS NOT NULL AND i.away IS NOT NULL AND i.home<>i.away
        UNION ALL
        -- A source correction can reuse an archived fixture ID. Require the
        -- original orientation as well as a fresh event and phase check.
        SELECT s.* FROM seen s JOIN raw r USING(match_id)
        WHERE s.source='v10-live' AND s.status IN ('P','E')
          AND s.home=r.home AND s.away=r.away AND s.day=r.day""")
    confirm_regulation(con,evidence or {},before_alias=True)
    # Both legs ended scoreless. The older archive stores them as independent
    # games in different seasons. Pair only these exact fixtures.
    # https://e-s-tunis.com/fr/news/2025/09/28/15709-rahimo-fc-prochain-adversaire
    con.execute("""CREATE TEMP TABLE caf_pair AS
        SELECT f.match_id AS first_id,s.match_id AS second_id FROM seen f JOIN incoming s
          ON f.competition_key=s.competition_key AND f.home=s.away AND f.away=s.home
        WHERE f.match_id='dbd3ea5ca53d6054131b0d6d4a4a82c9' AND f.day='2025-09-20'
          AND f.home='ce5f4f46ae4d3' AND f.away='c4613fcba611f' AND f.status='F'
          AND s.day='2025-09-28' AND s.source_ref='fotmob-10619:4927930' AND s.status='P'
          AND f.home_goals=0 AND f.away_goals=0 AND s.home_goals=0 AND s.away_goals=0
          AND f.leg=0 AND s.leg=0""")
    con.execute("""DELETE FROM live_regulation WHERE match_id IN
        (SELECT match_id FROM incoming WHERE source_ref='fotmob-10619:4927930' AND leg=0)
        AND match_id NOT IN (SELECT second_id FROM caf_pair)""")
    con.execute("""INSERT INTO holds SELECT i.match_id,'regulation outcome unavailable' FROM incoming i
        WHERE (i.status LIKE 'P%' OR i.status LIKE 'E%' OR i.status LIKE 'AET%')
        AND NOT EXISTS (SELECT 1 FROM live_regulation r WHERE r.match_id=i.match_id)
        AND NOT EXISTS (SELECT 1 FROM ov_reviewed_regulation r WHERE r.match_id=i.match_id)""")
    con.execute("""INSERT INTO holds SELECT s.match_id,'changed knockout without verified regulation'
         FROM seen s WHERE (upper(s.status) LIKE 'P%' OR upper(s.status) LIKE 'E%' OR upper(s.status) LIKE 'AET%')
         AND NOT EXISTS (SELECT 1 FROM live_regulation r WHERE r.match_id=s.match_id)
         AND NOT EXISTS (SELECT 1 FROM ov_archived_knockouts k WHERE k.match_id=s.match_id
            AND k.guard_hash=hash(s.day,s.home,s.away,s.home_goals,s.away_goals,s.status))""")
    cols=", ".join(FIELDS)
    # If upstream acquires a curated fixture under its original ID, the reviewed row supplies the
    # recorded regulation result and host. An incompatible fixture with that ID is held.
    con.execute("""INSERT INTO holds SELECT i.match_id,'source conflicts with curated fixture' FROM incoming i
       JOIN additions e USING(match_id) WHERE i.day IS DISTINCT FROM e.day OR i.home IS DISTINCT FROM e.home OR
        i.away IS DISTINCT FROM e.away OR i.home_goals IS DISTINCT FROM e.home_goals OR i.away_goals IS DISTINCT FROM e.away_goals""")
    con.execute(f"""CREATE TEMP TABLE accepted AS SELECT match_id,{cols} FROM seen ANTI JOIN holds USING(match_id)
        UNION ALL SELECT e.match_id,{','.join('e.'+f for f in FIELDS)} FROM additions e
            ANTI JOIN holds h ON h.match_id=e.match_id AND h.reason='source conflicts with curated fixture'
        UNION ALL SELECT i.match_id,{','.join('i.'+f for f in FIELDS)} FROM incoming i
            ANTI JOIN holds h USING(match_id) ANTI JOIN additions e USING(match_id)
            ANTI JOIN duplicate_links d USING(match_id)""")


def build(bundle, destination, overlay=OVERLAY):
    parts, fingerprint, specs=verified_parts(bundle)
    destination=Path(destination)
    destination.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent,prefix=".input-") as tmp:
        p=Path(tmp)/"club-matches-cups.duckdb"
        with duckdb.connect(str(p)) as c:
            c.execute("SET threads=2");meta=overlay_objects(c,overlay);source(c,parts,specs)
            evidence=json.loads(read_json(bundle/"cup-evidence.json")) if "cup-evidence.json" in json.loads(read_json(bundle/"CHECKSUMS.json")) else {}
            resolve_changes(c,evidence)
            # Keep known research IDs stable. New source clubs are sorted by code at every rebuild.
            roster=", ".join(ROSTER)
            attributes=", ".join(f"CASE WHEN u.{k} IS NOT NULL AND u.{k} IS DISTINCT FROM r.old_{k} AND r.{k} IS NOT DISTINCT FROM r.old_{k} THEN u.{k} ELSE r.{k} END AS {k}" for k in ROSTER[1:])
            c.execute(f"""CREATE TABLE clubs AS WITH all_rows AS (
                 SELECT r.club AS original,r.code,{attributes} FROM ov_roster r LEFT JOIN up_clubs u USING(code)
                 UNION ALL SELECT NULL,{roster} FROM up_clubs u ANTI JOIN ov_roster o USING(code))
                 SELECT (row_number() OVER(ORDER BY original NULLS LAST,code)-1)::INTEGER AS club,{roster} FROM all_rows""")
            c.execute("""UPDATE accepted a SET leg=CASE WHEN a.match_id=p.first_id THEN 1 ELSE 2 END,
                    tie_key='caf:2025-26:1:rahimo:mangasport',aggregate_before_home=0,aggregate_after_home=0,
                    season=2026 FROM caf_pair p WHERE a.match_id IN (p.first_id,p.second_id)
                      AND EXISTS (SELECT 1 FROM accepted WHERE match_id=p.first_id)
                      AND EXISTS (SELECT 1 FROM accepted WHERE match_id=p.second_id)""")
            identities=club_lineage.consolidate(c)
            identities['restored']=history_import.apply(c)
            returns=historical_returns(c)
            identities['verified_historical_returns']=[r[0] for r in returns]
            identities['brazil_state_matches_2026']=club_lineage.brazil_membership(c)
            if c.execute("""SELECT count(*) FROM duplicate_links d
                    LEFT JOIN accepted a ON a.match_id=d.archived_id
                    WHERE a.match_id IS NULL OR d.match_id IN (SELECT match_id FROM accepted)""").fetchone()[0]:
                raise ValueError('Missing canonical fixture or surviving duplicate')
            identities['linked_duplicates']=dict(c.execute(
                'SELECT match_id,archived_id FROM duplicate_links ORDER BY match_id').fetchall())
            c.execute("""CREATE TABLE matches AS SELECT m.* REPLACE(h.club AS home,a.club AS away)
                       FROM accepted m JOIN clubs h ON h.code=m.home JOIN clubs a ON a.code=m.away
                       ORDER BY m.day,m.match_id""")
            if c.execute("SELECT count(*)<>count(DISTINCT match_id) OR count(*)<>(SELECT count(*) FROM accepted) FROM matches").fetchone()[0]:
                raise ValueError("Match identity or participant resolution failed")
            if c.execute("SELECT count(*) FROM matches WHERE home=away OR day IS NULL OR home_goals IS NULL OR away_goals IS NULL OR home_goals<0 OR away_goals<0").fetchone()[0]:
                raise ValueError("Invalid retained result")
            divisions = division_history.reconcile(c)
            for name in ("reviewed_regulation","reviewed_cup_scores","cup_grounds"):
                # Sidecars are valid only for their reviewed fixture, including side orientation and score.
                c.execute(f"""CREATE TABLE {name} AS SELECT t.* FROM ov_{name} t
                    JOIN ov_guard g USING(match_id) JOIN accepted a USING(match_id)
                    LEFT JOIN moved z USING(match_id)
                    WHERE g.day=a.day AND g.home=coalesce(z.old_home,a.home) AND g.away=coalesce(z.old_away,a.away)
                    AND g.home_goals=a.home_goals AND g.away_goals=a.away_goals AND g.status=a.status""")
            c.execute("""INSERT INTO reviewed_regulation
                SELECT r.* FROM live_regulation r JOIN accepted a USING(match_id)
                ANTI JOIN reviewed_regulation using(match_id)
                WHERE NOT EXISTS (SELECT 1 FROM additions e WHERE e.match_id=r.match_id)""")
            club_lineage.regulation(c)
            history_import.regulation(c)
            if returns:
                c.executemany("INSERT INTO reviewed_regulation VALUES(?,?,?)",returns)
            c.execute("CREATE TABLE reviewed_league_region AS FROM ov_reviewed_league_region")
            # The three announced December matches are in Qatar, including conditional later pairings.
            with (ROOT/"evidence/december-original.csv").open(newline="",encoding="utf-8") as f:
                fixture_rows=list(csv.DictReader(f))
            c.executemany("""INSERT INTO cup_grounds SELECT m.match_id,'qatar',?
                FROM accepted m WHERE m.day=? AND ((m.home=? AND m.away=?) OR (m.home=? AND m.away=?))
                AND (lower(m.competition) LIKE '%intercontinental%' OR m.competition=?)
                AND NOT EXISTS (SELECT 1 FROM cup_grounds g WHERE g.match_id=m.match_id)""",
                [('https://legal.fifa.com/tournament-organisation/news/match-schedule-announced-ntercontinental-cup-qatar-2026',
                 f['day'],f['first_id'],f['second_id'],f['second_id'],f['first_id'],f['competition']) for f in fixture_rows])
            # The 2025/26 western knockouts moved to neutral hubs. A host club
            # can be listed second, so retain the sign of home advantage.
            c.executemany("""INSERT INTO cup_grounds SELECT m.match_id,?,?
                FROM accepted m WHERE (m.source_ref LIKE ? OR m.source_ref LIKE ?) AND m.day BETWEEN ? AND ?
                AND m.leg=0 AND m.season=2025
                AND NOT EXISTS (SELECT 1 FROM cup_grounds g WHERE g.match_id=m.match_id)""",
                [(country, 'https://www.the-afc.com/en/more/afc_competitions.html/news/latest-update-on-afc-club-competitions',
                  'espn-afc.' + series + ':%', 'fotmob-' + feed + ':%', start, end)
                 for country,series,feed,start,end in (
                    ('saudi-arabia','champions','525','2026-04-13','2026-04-25'),
                    ('united-arab-emirates','cup','9469','2026-04-19','2026-04-22'))])
            for view in meta["views"]:c.execute(view)
            if c.execute("SELECT count(*) FROM cup_matches_for_rating").fetchone()[0]!=c.execute("SELECT count(*) FROM matches").fetchone()[0]:
                raise ValueError("Reviewed views did not preserve one result per match")
            summary=dict(identities=identities,division_corrections=divisions,upstream=fingerprint,overlay=digest(overlay/"manifest.json"),upstream_matches=specs["matches"]["signature"]["count"],
                         matches=c.execute("SELECT count(*) FROM matches").fetchone()[0],through=str(c.execute("SELECT max(day) FROM matches").fetchone()[0]),
                         post_cutoff=c.execute("SELECT count(*) FROM matches WHERE day>?",[meta["cutoff"]]).fetchone()[0],
                         active_historical_exclusions=c.execute("SELECT count(*) FROM raw p JOIN ov_excluded x USING(match_id) WHERE x.guard_hash=hash(p.day,p.home,p.away,p.home_goals,p.away_goals,p.competition_key,p.kind,p.status)").fetchone()[0],
                         withdrawn_reviewed_rows=c.execute("SELECT count(*) FROM ov_retained ANTI JOIN raw USING(match_id)").fetchone()[0],
                         holds=[dict(match_id=k,reason=v) for k,v in c.execute("SELECT DISTINCT * FROM holds ORDER BY 1,2").fetchall()])
            c.execute("CHECKPOINT")
        os.replace(p,destination)
    return summary
