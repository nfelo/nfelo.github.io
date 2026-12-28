"""Reapply reviewed missing seasons after provider aliases and before fitting."""
import csv
from datetime import date
import hashlib
from pathlib import Path

HERE = Path(__file__).resolve().parent / 'history'
DIVISIONS = {'ES': ('spain', 'Segunda División'), 'IT': ('italy', 'Serie B'),
             'FR': ('france', 'Ligue 2')}


def read(directory, filename):
    with (directory / (filename + '.csv')).open(encoding='utf-8', newline='') as f:
        yield from csv.DictReader(f)


def key(text):
    return hashlib.sha256(text.encode()).hexdigest()[:24]


def load(directory=HERE):
    refs = {r['ref']: r['url'] for r in read(directory, 'sources')}
    teams = {r['club_ref']: r for r in read(directory, 'clubs')}
    if len(teams) != len({r['code'] for r in teams.values()}):
        raise ValueError('Duplicate historical club code')
    games = list(read(directory, 'cups'))
    for tag, (country, name) in DIVISIONS.items():
        for r in read(directory, tag):
            if any(teams[r[k]]['country'] != country for k in ('home', 'away')):
                raise ValueError('Second division association mismatch')
            games.append(dict(r, competition=name, kind='league', round_name='', neutral='0', status='F',
                              leg='0', before='', after='', evidence=''))
    seen = set()
    rows = []
    for r in games:
        h, a = (teams[r[k]]['code'] for k in ('home', 'away'))
        day, season = date.fromisoformat(r['day']), int(r['season'])
        identity = (day, min(h, a), max(h, a))
        if identity in seen or h == a or day.year not in (season, season + 1):
            raise ValueError('Invalid or overlapping recovery ' + str(identity))
        seen.add(identity)
        mid = 'hist_' + key('|'.join(map(str, identity)))
        name, kind = r['competition'], r['kind']
        league = kind == 'league'
        leg = int(r['leg'])
        x, y = int(r['hg']), int(r['ag'])
        status = r['status']
        before, after = [int(r[k]) if r[k] else None for k in ('before', 'after')]
        if (min(x, y) < 0 or leg not in (0, 1, 2) or status not in ('F', 'P', 'E')
                or kind not in ('continental', 'intercontinental', 'league', 'super_cup')
                or (league and (leg or status != 'F' or r['neutral'] != '0'))
                or (leg and (before is None or after != before + x - y))
                or (leg == 1 and before != 0) or (not leg and (before is not None or after is not None))
                or (status == 'P' and x + (before or 0) != y)):
            raise ValueError('Bad result or aggregate ' + mid)
        if status == 'E' and (str(day), name, x, y) not in {('2013-08-17', 'Saudi Super Cup', 3, 2),
                                                        ('2026-08-19', 'OFC Champions League', 2, 3)}:
            raise ValueError('Unreviewed extra time ' + mid)
        comp = 'history:' + key(name)
        tie = 'history:' + key('|'.join([name, str(season), r['round_name'], min(h, a), max(h, a)])) if leg else None
        ref = refs[r['evidence'] or r['url']]
        tier = 2 if league else None
        rows.append((mid, day, season, h, a, x, y, name, comp, kind, tier, tier,
                     r['neutral'] == '1', kind in ('continental', 'intercontinental') or name == 'CAF Super Cup', status, leg, tie,
                     r['round_name'] or None, 'football-data.co.uk' if league else 'historical-review',
                     ref, before, after))
    return teams, rows


def apply(c):
    teams, games = load()
    changes = amend(c)
    lookup = {code: (country, name) for code, country, name in c.execute('SELECT code,country,name FROM clubs').fetchall()}
    countries = {ct: (label, iso, region) for ct, label, iso, region in c.execute(
        'SELECT DISTINCT country,country_name,country_code,continent FROM clubs ORDER BY ALL').fetchall()}
    extra = []
    for team in teams.values():
        code, ct, name = (team[k] for k in ('code', 'country', 'name'))
        if team['new'] == 'True' and code not in lookup:
            if (ct, name) in lookup.values():
                raise ValueError('New provider identity needs review: ' + code)
            extra.append((len(lookup)+len(extra), code, name, ct, *countries[ct], 'history:'+code, 'same_entity'))
        elif code not in lookup or lookup[code][0] != ct:
            raise ValueError('Historical association needs review: ' + code)
    if extra:
        c.executemany('INSERT INTO clubs VALUES(?,?,?,?,?,?,?,?,?)', extra)
    c.execute('CREATE TEMP TABLE recovered AS SELECT * FROM accepted LIMIT 0')
    # DuckDB values use the same ordered fields as accepted. Bulk load using column lists.
    c.execute('INSERT INTO recovered SELECT ' + ','.join('unnest(?)' for _ in games[0]),
              [list(v) for v in zip(*games)])
    # Exact upstream copies supersede a reviewed row. Never insert an unresolved
    # calendar or score disagreement, including a provider that reverses the order.
    c.execute("""CREATE TEMP TABLE overlap_history AS
      SELECT r.match_id, m.match_id AS existing,
             r.day=m.day AND r.home=m.home AND r.away=m.away AND r.home_goals=m.home_goals
               AND r.away_goals=m.away_goals AND r.kind=m.kind AND r.neutral=m.neutral
               AND r.cross_border=m.cross_border AND r.status=m.status AND r.leg=m.leg
               AND r.aggregate_before_home IS NOT DISTINCT FROM m.aggregate_before_home
               AND r.aggregate_after_home IS NOT DISTINCT FROM m.aggregate_after_home AS exact_copy
      FROM recovered r JOIN accepted m
        ON least(r.home,r.away)=least(m.home,m.away) AND greatest(r.home,r.away)=greatest(m.home,m.away)
        AND abs(r.day-m.day)<=2 AND (r.day=m.day OR r.kind=m.kind)""")
    collisions = c.execute("""SELECT match_id FROM overlap_history
        GROUP BY match_id HAVING count(*)<>1 OR NOT bool_and(coalesce(exact_copy,false))""").fetchall()
    if collisions:
        raise ValueError('Conflicting recovered results: ' + str(collisions[:8]))
    c.execute('DELETE FROM recovered WHERE match_id IN (SELECT match_id FROM overlap_history)')
    c.execute('INSERT INTO accepted SELECT * FROM recovered')
    return dict(amendments=changes, new_clubs=len(extra), upstream_copies=c.execute('SELECT count(*) FROM overlap_history').fetchone()[0],
                competitions=dict(c.execute('SELECT competition,count(*) FROM recovered GROUP BY 1 ORDER BY 1').fetchall()))


def regulation(c):
    c.execute("""INSERT INTO reviewed_regulation
                  SELECT a.match_id,1,a.source_ref FROM accepted a JOIN history_amended USING(match_id)
                  WHERE a.status IN ('P','E') AND NOT EXISTS
                  (SELECT 1 FROM reviewed_regulation t WHERE t.match_id=a.match_id)""")
    # Signed venue even if the host country supplies the listed away club.
    c.execute("""INSERT INTO cup_grounds SELECT match_id,
                 CASE WHEN month(day)<3 THEN 'samoa' ELSE 'fiji' END,source_ref FROM recovered
                 WHERE competition='OFC Champions League' AND season=2026""")
    # Penalties preserve the regulation result of the leg. The Saudi final in
    # 2013 was level at 90 minutes and decided in extra time.
    c.execute("""INSERT INTO reviewed_regulation SELECT match_id,
          CASE WHEN status='E' OR home_goals=away_goals THEN 1 WHEN home_goals>away_goals THEN 0 ELSE 2 END,
          source_ref FROM recovered WHERE status IN ('P','E')""")

def amend(c):
    # Lae City FC played in the OFC in 2022 and 2026. A separate local club has
    # used their former name since 2021. Move the verified domestic results only.
    c.execute("""UPDATE clubs SET name=CASE code WHEN 'c7f682ba8839c' THEN 'Lae City FC'
        ELSE 'Lae City Dwellers' END WHERE country='papua-new-guinea'
        AND code IN ('c7f682ba8839c','cddd671095b3c')""")
    c.execute('CREATE TEMP TABLE history_amended(match_id VARCHAR PRIMARY KEY)')
    c.execute("""CREATE TEMP TABLE amendments AS SELECT * FROM read_csv(?, header=true,
                 all_varchar=true)""",[str(HERE/'amendments.csv')])
    bad=c.execute("""SELECT f.id FROM amendments f LEFT JOIN accepted a ON f.id=a.match_id
                 WHERE a.competition IS DISTINCT FROM f.competition OR
                 (a.day::VARCHAR,a.home,a.away,a.home_goals::VARCHAR,a.away_goals::VARCHAR,a.status,a.neutral::INT::VARCHAR)
                    NOT IN ((f.old_date,f.old_home,f.old_away,f.old_hg,f.old_ag,f.old_status,f.old_neutral),
                            (f.date,f.home,f.away,f.hg,f.ag,f.status,f.neutral))""").fetchall()
    if bad:
        raise ValueError('Historical correction needs review '+str(bad[:5]))
    c.execute("""UPDATE accepted a SET day=f.date::DATE,home=f.home,away=f.away,
        home_goals=f.hg::INTEGER,away_goals=f.ag::INTEGER,status=f.status,neutral=f.neutral::INTEGER::BOOLEAN,
        season=CASE WHEN f.old_date<>f.date THEN year(f.date::DATE) ELSE a.season END,
        source_ref=f.evidence FROM amendments f WHERE a.match_id=f.id""")
    c.execute('INSERT INTO history_amended SELECT id FROM amendments')
    return c.execute('SELECT count(*) FROM amendments').fetchone()[0]
