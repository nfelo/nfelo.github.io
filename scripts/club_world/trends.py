"""Descriptive form and one-year movement. Never used as rating or forecast inputs."""
from datetime import date
import json
from pathlib import Path
import tempfile


def anniversary(day):
    d = date.fromisoformat(day)
    try:
        return d.replace(year=d.year - 1).isoformat()
    except ValueError:  # 29 February
        return d.replace(year=d.year - 1, day=28).isoformat()


def prior_rankings(db, cutoff, clubs, history, work, league=None):
    """Refit the existing mean model through cutoff. Ranking requires no variance estimate."""
    import numpy as np
    from compute import fitted
    from world_model import (activity, adjusted, day_number, INDEX, RESERVES,
                             ACTIVE_DAYS, MIN_MATCHES, MIN_RECENT)
    a, teams, _, model, x, _, solver = fitted(cutoff, work)
    try:
        ends = np.r_[np.flatnonzero(np.diff(model.clubs)), model.n - 1]
        if model.days[ends].max() > day_number(cutoff):
            raise ValueError("Movement includes later results")
        total = sum(np.bincount(model.clubs[a[k]], minlength=len(teams)) for k in ('home', 'away'))
        means = np.r_[0., x][ends]
        seen = model.days[ends]
    finally:
        solver.close()
    offsets, _ = adjusted(history, cutoff, True)
    recent = activity(db, cutoff)
    eligible = []
    for i, (_, code, *_) in enumerate(teams):
        if (code in RESERVES or total[i] < MIN_MATCHES or recent.get(code, 0) < MIN_RECENT
                or seen[i] < day_number(cutoff) - ACTIVE_DAYS):
            continue
        mu = means[i] + offsets[INDEX[clubs[code]['strength_region']]]
        if league is not None:
            mu += league[code]
        eligible.append((code, float(mu)))
    eligible.sort(key=lambda r: (-r[1], r[0]))
    if len(eligible) < 10:
        raise ValueError("Missing prior-year reference")
    centre = sum(v for _, v in eligible[:10]) / 10
    return {code: (rank, round(2000 + value - centre, 4))
            for rank, (code, value) in enumerate(eligible, 1)}


def publish_trends(site, db, work):
    from world_model import database_rows, roster
    data = site / 'data'
    world = site / 'world'
    generation = json.loads((world / 'generation.json').read_bytes())
    through = generation['through']
    cutoff = anniversary(through)
    history = json.loads((world / 'calibration-history.json').read_bytes())
    from league_layer import prior_shift
    clubs = roster(db)
    shifts = prior_shift(world, db, clubs, cutoff)
    previous = prior_rankings(db, cutoff, clubs, history, work, shifts)
    # Regulation-time outcomes use the same order as the prediction model (home, draw, away).
    form = database_rows(db, """
        WITH games AS (
          SELECT day, match_id, home, away, rating_outcome AS result FROM cup_matches_for_rating
          WHERE day <= CAST(? AS DATE) AND rating_outcome IS NOT NULL
        ), sides AS (
          SELECT day, match_id, home AS club, result FROM games
          UNION ALL SELECT day, match_id, away AS club, 2-result AS result FROM games
        ), recent AS (
          SELECT * FROM sides QUALIFY row_number() OVER
            (PARTITION BY club ORDER BY day DESC, match_id DESC) <= 5
        )
        SELECT code, string_agg(CASE result WHEN 0 THEN 'W' WHEN 1 THEN 'D' WHEN 2 THEN 'L' END,
               '' ORDER BY day, match_id) AS form
        FROM recent JOIN clubs USING(club) GROUP BY code
    """, [through])
    lookup = {r['code']: r['form'] for r in form}
    rows = json.loads((data / 'rankings.json').read_bytes())['clubs']
    result = {r['code']: [*previous.get(r['code'], (None, None)), lookup[r['code']]] for r in rows}
    if any(len(r[2]) != 5 for r in result.values()):
        raise ValueError("Incomplete form")
    payload = dict(through=through, previous=cutoff, fields=['prior_rank','prior_rating','form'], clubs=result)
    (data / 'ranking-trends.json').write_text(json.dumps(payload, separators=(',', ':'), allow_nan=False) + '\n')
    print('Ranking movement', through, cutoff, len(result), 'ranked,', sum(r[0] is not None for r in result.values()), 'comparable')


if __name__ == '__main__':
    from update import compiled, paths, verified_snapshot
    from ledger_sync import build
    site = Path('public/clubs')
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        db = work / 'club-matches-cups.duckdb'
        release = verified_snapshot(site / 'world')
        sync = build(Path('club-state'), db)
        if any(sync[k] != release[k] for k in ('upstream', 'overlay', 'through')):
            raise ValueError('Club data changed during the movement build')
        paths(work)
        compiled(work)
        publish_trends(site, db, work)
