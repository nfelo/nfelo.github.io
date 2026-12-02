"""Build the reviewed cup ledger on the previously frozen 1,684,222-match archive."""
import csv
import hashlib
import json
import os
import shutil
from collections import Counter
from datetime import date
from pathlib import Path

import duckdb

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = Path(os.environ.get('NFELO_CLUB_DATA_DIR', ROOT / 'results/official-cups'))
OLD = ROOT / 'results/confederation-followup/club-matches-reviewed.duckdb'
NEW = OUT / 'club-matches-cups.duckdb'
CUPS = {'classic':'Intercontinental Cup', 'americas':'Copa Interamericana',
        'japan':'J.League Cup / Copa Sudamericana Championship', 'fifa_ic':'FIFA Intercontinental Cup'}
HOST_SOURCE = 'https://www.archives.fifa.com/fifa_club_world_cup'
CWC_HOSTS = {2000:'brazil', 2005:'japan', 2006:'japan', 2007:'japan', 2008:'japan',
             2009:'united-arab-emirates', 2010:'united-arab-emirates', 2011:'japan',
             2012:'japan', 2013:'morocco', 2014:'morocco', 2015:'japan', 2016:'japan',
             2017:'united-arab-emirates', 2018:'united-arab-emirates', 2019:'qatar',
             2021:'qatar', 2022:'united-arab-emirates', 2025:'united-states'}
ACTUAL_NAMES = {'Atlético Español':'Necaxa'}


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def write_json(path, value):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + '\n')
    tmp.replace(path)


def build():
    rows = list(csv.DictReader((HERE / 'verified_fixtures.csv').open()))
    assert Counter(r['series'] for r in rows) == {'classic':64, 'americas':37, 'japan':12, 'fifa_ic':10}
    OUT.mkdir(parents=True, exist_ok=True)
    base_hash = digest(OLD)
    if base_hash != '35b5b864e97d013dedba596b1bd1bd6870d7c34af05834c91627c4e5799f353a':
        raise ValueError('Previous reviewed match database differs')
    tmp = NEW.with_suffix('.tmp.duckdb')
    shutil.copyfile(OLD, tmp)
    history = []
    added_keys = set()
    with duckdb.connect(str(tmp)) as db:
        db.execute('BEGIN')
        clubs = {code:(idx,name,country) for idx,code,name,country in db.execute('SELECT club,code,name,country FROM clubs').fetchall()}
        db.execute('CREATE TABLE cup_grounds(match_id VARCHAR PRIMARY KEY, host_country VARCHAR NOT NULL, source_url VARCHAR NOT NULL)')
        db.execute("""CREATE TABLE reviewed_cup_scores(match_id VARCHAR PRIMARY KEY, competition_series VARCHAR, edition INTEGER,
                      goals_90_home INTEGER, goals_90_away INTEGER, home_name_at_match VARCHAR, away_name_at_match VARCHAR, source_url VARCHAR)""")
        for r in rows:
            series = r['series']
            comp = CUPS[series]
            d = date.fromisoformat(r['day'])
            host = r['host']
            h, hn, hc = clubs[r['home_code']]
            a, an, ac = clubs[r['away_code']]
            assert hn == ACTUAL_NAMES.get(r['home'],r['home']) and an == ACTUAL_NAMES.get(r['away'],r['away'])
            hg, ag, rh, ra = (int(r[k]) for k in ('home_goals','away_goals','reg_home','reg_away'))
            y = 0 if rh>ra else 2 if ra>rh else 1
            assert rh<=hg and ra<=ag and hc!=ac
            neutral = host not in (hc,ac)
            matches = db.execute("""SELECT match_id,day,home,away,competition,home_goals,away_goals,status,neutral
                            FROM matches WHERE ((home=? AND away=?) OR (home=? AND away=?))
                            AND abs(day-?::DATE)<=20 ORDER BY day""",[h,a,a,h,d]).fetchall()
            if r['match_id']:
                original = next(m for m in matches if m[0]==r['match_id'])
                assert (original[2],original[3],original[4]) == (h,a,comp)
                # Reverse legs in the same fortnight can be distinct official fixtures.
                key = original[0]
                old_y = db.execute('select rating_outcome from match_results_for_rating where match_id=?',[key]).fetchone()[0]
                db.execute('UPDATE matches SET day=?,home_goals=?,away_goals=?,status=?,neutral=? WHERE match_id=?',
                           [d,hg,ag,r['phase'],neutral,key])
            else:
                ambiguous = [m for m in matches if m[0] not in added_keys or m[1]==d]
                if ambiguous:
                    raise ValueError(('Possible duplicate',r['day'],r['home'],r['away'],ambiguous))
                key = hashlib.sha256(('|'.join(['official-cup',series,d.isoformat(),r['home_code'],r['away_code']])).encode()).hexdigest()[:32]
                comp_key = {'americas':'official:copa-interamericana','japan':'official:jleague-sudamericana'}.get(series)
                if not comp_key:
                    comp_key = db.execute('SELECT DISTINCT competition_key FROM matches WHERE competition=?',[comp]).fetchone()[0]
                db.execute("""INSERT INTO matches(match_id,day,season,home,away,home_goals,away_goals,competition,competition_key,
                           kind,neutral,cross_border,status,source,source_ref) VALUES (?,?,?,?,?,?,?,?,?,'intercontinental',?,true,?,'cup_review',?)""",
                           [key,d,int(r['edition']),h,a,hg,ag,comp,comp_key,neutral,r['phase'],r['source']])
                original = None
                old_y = None
                added_keys.add(key)
            prev = db.execute('SELECT outcome_90 FROM reviewed_regulation WHERE match_id=?',[key]).fetchone()
            if prev and prev[0]!=y:
                raise ValueError(('Conflicting previously sourced regulation result',key))
            if not prev:
                db.execute('INSERT INTO reviewed_regulation VALUES (?,?,?)',[key,y,r['source']])
            db.execute('INSERT INTO cup_grounds VALUES (?,?,?)',[key,host,r['source']])
            db.execute('INSERT INTO reviewed_cup_scores VALUES (?,?,?,?,?,?,?,?)',
                       [key,series,int(r['edition']),rh,ra,r['home'],r['away'],r['source']])
            history.append(dict(series=series,day=d.isoformat(),match_id=key,inserted=original is None,
                                original_day=original[1].isoformat() if original else None,
                                original_score=list(original[5:7]) if original else None,
                                original_outcome=old_y,reviewed_outcome=y,
                                date_changed=bool(original and original[1]!=d),
                                phase_changed=bool(original and original[7]!=r['phase']),
                                score_changed=bool(original and original[5:7]!=(hg,ag))))
        events = db.execute("SELECT match_id,day FROM matches WHERE competition='FIFA Club World Cup'").fetchall()
        for key,d in events:
            host = ('morocco' if d.month==2 else 'saudi-arabia') if d.year==2023 else CWC_HOSTS[d.year]
            db.execute('INSERT INTO cup_grounds VALUES (?,?,?)',[key,host,HOST_SOURCE])
        db.execute("""CREATE VIEW cup_matches_for_rating AS SELECT m.*,g.host_country,
                    CASE WHEN g.match_id IS NOT NULL THEN 80*((h.country=g.host_country)::int-(a.country=g.host_country)::int)
                         WHEN m.neutral OR m.kind='global' THEN 0 WHEN m.cross_border THEN 80 ELSE 45 END AS signed_home_advantage
                    FROM match_results_for_rating m JOIN clubs h ON h.club=m.home JOIN clubs a ON a.club=m.away
                    LEFT JOIN cup_grounds g USING(match_id)""")
        counts = db.execute("""SELECT count(*),count(DISTINCT match_id),count(regulation_source),count(host_country) FROM cup_matches_for_rating""").fetchone()
        assert counts[:2] == (1684272,1684272) and counts[3]==len(rows)+len(events)
        assert db.execute("SELECT count(*) FROM matches WHERE competition='Intercontinental Cup'").fetchone()[0]==64
        db.execute('COMMIT')
    tmp.replace(NEW)
    write_json(OUT/'ledger-changes.json',dict(base_sha256=base_hash, database_sha256=digest(NEW), fixture_source_sha256=digest(HERE/'verified_fixtures.csv'),
               match_count=counts[0], unique=counts[1], reviewed_outcomes=counts[2], reviewed_venues=counts[3], rows=history))
    print('Ledger',counts,'added',sum(r['inserted'] for r in history),flush=True)


if __name__=='__main__':
    build()
