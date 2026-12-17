"""Unify reviewed duplicate feeds before fitting, including their historical fixtures."""
import json
from pathlib import Path

TEAM_FILE = Path(__file__).resolve().parents[1] / 'v10/reviewed_teams.json'
DATA = json.loads(TEAM_FILE.read_text())
RESERVES = set(DATA['reserves']) | {t['code'] for t in DATA['splits'] if t['reserve']}
MERGED = DATA['mergers']
MODERN = {t['former']: t['code'] for t in DATA['modern']}
KA = '3f62aacbfd2e3cf8589f4996143b59e0'
UEFA = ('https://www.uefa.com/uefaconferenceleague/news/'
        '029b-1e43ed1cf056-ea20f3f23ef3-1000--conference-league-qualifying-fixtures-dates-how-it-works/')


def consolidate(c):
    # Some predecessor clubs share a name with a modern club. Only unify the
    # overlapping modern feeds for those pairs, leaving earlier history intact.
    rules = [(a,b,'brazil','1800-01-01') for a,b in MERGED.items()]
    rules += [(s['former'],s['code'],s['country'],'2022-01-01') for s in DATA['modern']]
    if len(set(r[0] for r in rules)) != len(rules) or {r[0] for r in rules} & {r[1] for r in rules}:
        raise ValueError('Duplicate or chained team redirect')
    c.execute('CREATE TEMP TABLE redirects(src VARCHAR PRIMARY KEY,dst VARCHAR,nation VARCHAR,start_day DATE)')
    c.executemany('INSERT INTO redirects VALUES(?,?,?,?)', rules)
    if c.execute('''SELECT count(*) FROM redirects r JOIN clubs x ON x.code=r.src
                    LEFT JOIN clubs y ON y.code=r.dst WHERE y.code IS NULL
                    OR x.country<>r.nation OR y.country<>r.nation''').fetchone()[0]:
        raise ValueError('Review team identities before changing a country or code')
    c.execute('''CREATE TEMP TABLE moved AS
        SELECT m.match_id, m.home AS old_home, m.away AS old_away,
               coalesce(h.dst,m.home) AS home, coalesce(a.dst,m.away) AS away,
               (h.dst IS NOT NULL)::INT+(a.dst IS NOT NULL)::INT AS n
        FROM accepted m LEFT JOIN redirects h ON h.src=m.home AND m.day>=h.start_day
        LEFT JOIN redirects a ON a.src=m.away AND m.day>=a.start_day
        WHERE h.dst IS NOT NULL OR a.dst IS NOT NULL''')
    # The 2024 qualifier against Gor Mahia belonged to Bentiu. Juba's
    # 2018 and 2023 Confederation Cup ties stay with their original club.
    c.execute("""INSERT INTO moved
        SELECT match_id,home,away,CASE WHEN home='c189c10b5a743' THEN 'pbe471000002' ELSE home END,
               CASE WHEN away='c189c10b5a743' THEN 'pbe471000002' ELSE away END,1
        FROM accepted WHERE competition='CAF Champions League'
          AND ((day=DATE '2024-08-18' AND home='c189c10b5a743' AND away='cb0d76b2275e2')
            OR (day=DATE '2024-08-25' AND home='cb0d76b2275e2' AND away='c189c10b5a743'))
          AND EXISTS (SELECT 1 FROM clubs WHERE code='pbe471000002' AND country='south-sudan')""")
    c.execute('''UPDATE accepted m SET home=t.home, away=t.away FROM moved t WHERE m.match_id=t.match_id''')
    # Collapse only pairs touched by an explicit redirect. A UTC/local date
    # discrepancy is allowed for an identical score. Preserve games with differing
    # scores except for documented knockout result representations.
    c.execute('''CREATE TEMP TABLE candidates AS
        SELECT m.match_id,day,m.home,m.away,home_goals hg,away_goals ag,status,coalesce(t.n,0) n,
        CASE WHEN status IN ('P','E') THEN 0 WHEN status='P?' THEN 2 ELSE 1 END AS phase
        FROM accepted m LEFT JOIN moved t USING(match_id)
        WHERE m.home IN (SELECT dst FROM redirects) OR m.away IN (SELECT dst FROM redirects)''')
    c.execute('''CREATE TEMP TABLE copies AS SELECT DISTINCT x.match_id
        FROM candidates x JOIN candidates y ON x.home=y.home AND x.away=y.away
         AND (x.n>0 OR y.n>0) AND abs(x.day-y.day)<=1
         AND ((x.hg=y.hg AND x.ag=y.ag)
           OR (x.day=y.day AND x.status='P?' AND y.status IN ('E','P'))
           OR (x.match_id='35c1e488851383308c3b7a65a28d836a' AND x.day=y.day AND y.match_id=?
               AND x.hg=2 AND x.ag=2 AND y.hg=2 AND y.ag=3))
         AND (x.phase,x.n,x.match_id) > (y.phase,y.n,y.match_id)''', [KA])
    c.execute('DELETE FROM accepted WHERE match_id IN (SELECT match_id FROM copies)')
    c.execute("""UPDATE accepted SET status='E' WHERE match_id=? AND day='2025-07-31'
                 AND home='c9fccfc4605e8' AND away='c855bb69e5ab7' AND home_goals=2 AND away_goals=3""",[KA])
    collapse_feeds(c)
    return dict(moved=c.execute('SELECT count(*) FROM moved').fetchone()[0],
                duplicates=c.execute('SELECT count(*) FROM copies').fetchone()[0],
                cross_feed_copies=c.execute('SELECT count(*) FROM cross_feed').fetchone()[0])


def regulation(c):
    c.execute("""INSERT INTO reviewed_regulation SELECT match_id,1,? FROM accepted
                 WHERE match_id=? AND day='2025-07-31' AND home='c9fccfc4605e8' AND away='c855bb69e5ab7'
                 AND status='E' AND home_goals=2 AND away_goals=3
                 AND match_id NOT IN (SELECT match_id FROM reviewed_regulation)""",[UEFA,KA])


def collapse_feeds(c):
    """Resolve archive vs local-date duplicates, independently of name changes."""
    # The different score pairs below were individually checked. Never decide
    # a new score dispute just from the provider's priority or spelling.
    c.execute('CREATE TEMP TABLE exceptions_to_score_match(keep_id VARCHAR, stale_id VARCHAR, hg INT, ag INT)')
    c.executemany('INSERT INTO exceptions_to_score_match VALUES (?,?,?,?)', [
        ('live_a94968c378c4cf77a376d8950df','b668a8c4bfec31463640a9e190b3abb9',0,3),
        ('live_edf6c52bfe3c2201567e158c14e','9273207d48c9472b593efe17ef2be38c',2,2),
        ('live_d527eeb1d70b677a890e12f8a36','a05cf56deb0c24d384bb9a84e6f50ab4',3,1),
        ('live_f4b070642517954766f5e42171a','a413f78bf95316fdd051036083f83895',1,2),
        ('live_9999efa80dfb55fa18888cfec7b','40717535ddc3b53bab2510f7a0e42180',1,1),
        # Use on-field outcomes rather than the subsequent disciplinary scores.
        ('9d7b303b2dabf4060b064d1f569a2a50','live_8722e10536f1c36da51e3a4ccb8',2,0),
        ('live_5b00afc78010e548a9d75f16c0a','808ab771d15de7cb3baf381fac627dcc',0,1),
        ('2b1bf6e703931b17020bd4e012601300','01254deda1b2e273b69682ce546076be',2,1),
    ])
    c.execute("""CREATE TEMP TABLE feed_games AS
        SELECT m.match_id,day,home,away,home_goals hg,away_goals ag,competition,kind,status,leg,
          split_part(source_ref,':',1) provider,
          CASE WHEN status IN ('P','E') THEN 0 WHEN status='P?' THEN 2 ELSE 1 END AS phase,
          CASE WHEN source_ref LIKE 'espn-%' THEN 0 WHEN source_ref LIKE 'fotmob-%' THEN 1
               WHEN source_ref LIKE 'gsa-%' THEN 3 ELSE 2 END AS priority,
          CASE WHEN h.continent IN ('South America','North America') THEN day-DATE '1900-01-01'
               ELSE DATE '1900-01-01'-day END AS local_day
        FROM accepted m JOIN clubs h ON h.code=m.home WHERE day>=DATE '1990-01-01'""")
    c.execute("""CREATE TEMP TABLE cross_feed AS
        SELECT DISTINCT x.match_id
        FROM feed_games x JOIN feed_games y ON x.home=y.home AND x.away=y.away
         AND x.hg=y.hg AND x.ag=y.ag AND abs(x.day-y.day)<=1 AND x.provider<>y.provider
         AND (x.kind=y.kind OR (year(x.day)=2024 AND
             x.competition='Argentina top division' AND y.competition='Copa de la Liga Profesional'))
         AND (x.leg=y.leg OR x.leg=0 OR y.leg=0)
         AND (x.phase,x.priority,x.local_day,x.match_id) > (y.phase,y.priority,y.local_day,y.match_id)
        UNION
        SELECT x.match_id FROM exceptions_to_score_match r
         JOIN feed_games x ON x.match_id=r.stale_id JOIN feed_games y ON y.match_id=r.keep_id
         WHERE x.home=y.home AND x.away=y.away AND abs(x.day-y.day)<=1 AND y.hg=r.hg AND y.ag=r.ag""")
    c.execute('DELETE FROM accepted WHERE match_id IN (SELECT match_id FROM cross_feed)')
    c.execute("""UPDATE accepted SET day=DATE '2025-01-18'
                 WHERE match_id='9d7b303b2dabf4060b064d1f569a2a50' AND day='2025-01-19'
                   AND home_goals=2 AND away_goals=0""")
    c.execute('DROP TABLE feed_games')
