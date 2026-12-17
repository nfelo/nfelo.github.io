"""Reviewed club entries and season membership for early domestic and international ties."""
from collections import defaultdict
import hashlib
import json
from pathlib import Path

REVIEW = json.loads(Path(__file__).with_name('competition_members.json').read_text())


def admit(resolver, batches, normalise):
    # The registration list was checked against both providers. Disallow
    # collisions with an existing binding and require both archived labels
    # before creating an identity. A lone scoreboard name cannot add a team.
    labels = defaultdict(set)
    wanted = {(p, m[p]) for m in REVIEW['entries'] for p in ('espn', 'fotmob')}
    for src, rows in batches:
        provider = src['provider']
        if provider not in ('espn', 'fotmob'):
            continue
        for row in rows:
            for side in ('home', 'away'):
                key = provider, str(row.get(side + '_id'))
                if key in wanted:
                    labels[key].add(row.get(side + '_name'))
    codes = {c['code']: c for c in resolver.clubs.values()}
    for m in REVIEW['entries']:
        keys = [(p, m[p]) for p in ('espn', 'fotmob')]
        tag = 'fotmob:' + m['fotmob']
        code = 'p' + hashlib.sha256(tag.encode()).hexdigest()[:11]
        club = codes.get(code)
        if club and (club['country'] != m['country'] or club['identity'] != tag):
            raise ValueError('reviewed_entrant_code_changed:' + code)
        bound = {resolver.bindings[key] for key in keys if key in resolver.bindings}
        if bound and (not club or bound != {club['club']}):
            continue
        if not all(labels[key] == {m[key[0] + '_label']} for key in keys):
            continue
        if not club:
            name = normalise(m['name'])
            if not name or resolver.names.get((m['country'], name)):
                continue
            meta = next(r for r in resolver.clubs.values() if r['country'] == m['country'])
            idx = max(resolver.clubs) + 1
            club = dict(meta, code=code, name=m['name'], identity=tag, club=idx,
                        resolution='reviewed_competition_member')
            codes[code] = resolver.clubs[idx] = club
            resolver.names[m['country'], name].add(idx)
            resolver.db.execute('INSERT INTO new_provider_clubs VALUES(?,?)', (idx, json.dumps(club)))
        for key in keys:
            if key not in resolver.bindings:
                resolver.bind(*key, club['club'], m[key[0] + '_label'],
                              dict(rule='reviewed_competition_member', code=code))
    # Season membership can be established before the first league match.
    # This fallback never uses goals or assigns a division to an unknown side.
    resolver.season_tiers = {}
    for country, by_tier in REVIEW['season_2026'].items():
        for tier, pids in by_tier.items():
            for pid in pids:
                idx = resolver.bindings.get(('espn', pid))
                if idx is not None and resolver.clubs[idx]['country'] == country:
                    resolver.season_tiers[idx, 2026] = int(tier)
    for m in REVIEW['entries']:
        idx = resolver.bindings.get(('espn', m['espn']))
        if (idx is not None and resolver.clubs[idx]['identity'] == 'fotmob:' + m['fotmob']
                and resolver.clubs[idx]['country'] == m['country']):
            resolver.season_tiers[idx, 2026] = m['tier']
