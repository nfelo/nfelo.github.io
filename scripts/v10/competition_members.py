"""Reviewed club entries and season membership for early domestic and international ties."""
from collections import defaultdict
import hashlib
import json
from pathlib import Path

REVIEW = json.loads(Path(__file__).with_name('competition_members.json').read_text())
BRAZIL = json.loads(Path(__file__).with_name('brazil_2026.json').read_text())


def admit(resolver, batches, normalise):
    # The registration list was checked against both providers. Disallow
    # collisions with an existing binding and require both archived labels
    # before creating an identity. A lone scoreboard name cannot add a team.
    # CAF lists Madagascar's FC Rouge for these two legs. The scoreboard
    # instead supplied the name of a Mauritian team. Scope this correction
    # to the two matches against Red Arrows, never to the global provider ID.
    for src, rows in batches:
        if src['id']!='espn-caf.confed':
            continue
        for r in rows:
            side = rouge_side(r)
            if side:
                r[side+'_id'] = 'rouge-madagascar-2026'
                r[side+'_name'] = 'FC Rouge'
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
        if 'badge' in m:
            from league_members import scoped_key
            sid, badge, label = m['badge']
            scoped = scoped_key(sid, badge, label)
            if (('gsa', scoped) not in resolver.bindings and
                    any(s['id']==sid and any(r.get(k+'_id')==scoped for r in rows for k in ('home','away'))
                        for s, rows in batches)):
                resolver.bind('gsa', scoped, club['club'], label,
                              dict(rule='reviewed_competition_member', route=sid, code=code))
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

    # A historic league appearance need not describe a club's current cup division.
    # Use the published draw only within that French or Spanish season.
    resolver.cup_tiers = {codes[k]['club']: tier for k, tier in REVIEW['cup_tiers_2026_27'].items()
                          if k in codes}
    for m in REVIEW['entries']:
        if m['country'] in ('france', 'spain'):
            idx = resolver.bindings.get(('espn', m['espn']))
            if idx is not None and resolver.clubs[idx]['identity'] == 'fotmob:' + m['fotmob']:
                resolver.cup_tiers[idx] = m['tier']
                resolver.season_tiers.pop((idx, 2026), None)

    # Virunga had no new league assignment. Apply the archive's last
    # recorded division rule to its verified 2025/26 Ligue 2 membership.
    virunga = codes.get('c21b897f893dc')
    if virunga and virunga['country']=='congo-dr' and virunga['name']=='Dc Virunga':
        resolver.season_tiers[virunga['club'], 2026] = 2
    # The code is competition-dependent for Cruzeiro (AL). Its reviewed
    # Alagoano records are assigned only after the competition overlay.
    for code in BRAZIL['state_only']:
        club=codes.get(code)
        if club and club['country']=='brazil' and code!='c19c3d67ea359':
            resolver.season_tiers[club['club'], 2026] = None
    castanhal = codes.get('c6634eae0cd8a')
    if castanhal and castanhal['country']=='brazil' and castanhal['name']=='Castanhal':
        # The senior club played these two CBF fixtures. The provider also
        # uses 19962 for a youth side. Never bind that ID globally.
        for source, rows in batches:
            if source['id']!='espn-bra.copa_do_brazil':
                continue
            for event in rows:
                if confirmed_castanhal(event):
                    event['home_id'] = 'castanhal-2026-' + event['id']
                    resolver.bind('espn', event['home_id'], castanhal['club'], 'Castanhal',
                                  dict(rule='reviewed_senior_cup_fixture', event=event['id']))


def confirmed_castanhal(event):
    facts = {'401858660': ('2026-02-25', '3448', 1, 1),
             '401862666': ('2026-03-11', '6087', 0, 4)}
    actual = ((event.get('kickoff') or '')[:10], event.get('away_id'),
              event.get('home_goals'), event.get('away_goals'))
    return (event.get('home_id')=='19962' and event.get('lifecycle')=='result'
            and facts.get(event.get('id'))==actual)


def rouge_side(event):
    facts = {'401909428': ('2026-09-05','8062','133118',2,0,'away'),
             '401909443': ('2026-09-13','133118','8062',0,2,'home')}
    expected = facts.get(event.get('id'))
    actual = ((event.get('kickoff') or '')[:10], event.get('home_id'), event.get('away_id'),
              event.get('home_goals'), event.get('away_goals'))
    if expected and event.get('lifecycle')=='result' and expected[:-1]==actual:
        return expected[-1]
    return None
