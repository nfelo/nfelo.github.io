"""Cross-check dated team sheets across independent league feeds.

A GSA image number can be shared by first and reserve teams or reused in
another country. It is only meaningful together with its route and label.
"""
from collections import defaultdict
from datetime import date
import hashlib
import json
from pathlib import Path
import unicodedata


def label_key(name):
    return ' '.join(unicodedata.normalize('NFKC', name or '').casefold().split())


def scoped_key(source, badge, label):
    return json.dumps([source, str(badge), label_key(label)], ensure_ascii=False, separators=(',', ':'))


def prepare_badges(resolver, batches):
    """Migrate an old badge binding only if the provider label also agrees."""
    previous = {pid: (club, label) for pid, club, label in resolver.db.execute(
        "SELECT id,club,label FROM provider_clubs WHERE provider='gsa' AND id NOT LIKE '[%'")}
    aliases = json.loads(Path(__file__).with_name('reviewed_badges.json').read_text())
    verified = {scoped_key(m['route'], m['badge'], m['label']): m for m in aliases}
    codes = {r['code']: r for r in resolver.clubs.values()}
    contested = set()
    for source, rows in batches:
        if source['provider'] != 'gsa':
            continue
        for event in rows:
            for side in ('home', 'away'):
                badge = event.get(side + '_id')
                if not badge:
                    continue
                label = event.get(side + '_name')
                if not label_key(label):
                    event[side + '_id'] = None
                    continue
                key = scoped_key(source['id'], badge, label)
                event[side + '_badge'] = str(badge)
                event[side + '_id'] = key
                if key in verified and ('gsa', key) not in resolver.bindings:
                    rule = verified[key]
                    current = codes.get(rule['code'])
                    if current and all(current[k] == rule[k] for k in ('name','country')):
                        resolver.bind('gsa', key, current['club'], label, {'rule':'reviewed_badge','route':source['id']})
                if str(badge) not in previous:
                    continue
                club, former = previous[str(badge)]
                if label_key(label) != label_key(former):
                    event.setdefault('rejected_badge_bindings', {})[side] = club
                    contested.add(source['id'] + ':' + event['id'])
                elif club in resolver.clubs and ('gsa', key) not in resolver.bindings:
                    resolver.bind('gsa', key, club, label, {'rule': 'same_badge_and_label', 'route': source['id']})
    # A formerly misidentified game cannot itself serve as proof of the identity.
    if contested:
        for day, events in resolver.by_date.items():
            resolver.by_date[day] = [e for e in events if e.get('source_ref') not in contested]


def final_day(row):
    if row.get('lifecycle') != 'result' or row.get('status') != 'F':
        return None
    if any(type(row.get(k)) is not int for k in ('home_goals', 'away_goals')):
        return None
    try:
        return date.fromisoformat((row.get('kickoff') or row.get('date') or '')[:10])
    except ValueError:
        return None


def confirm_members(members, live, archive, as_of):
    """Require both directed teams, score, two dates and two different opponents."""
    live_ids = {(m['badge'], label_key(m['label'])): m['archive'] for m in members}
    labels = {m['archive']: label_key(m['name']) for m in members}
    if len(live_ids) != len(members) or len(labels) != len(members):
        raise ValueError('ambiguous_roster')
    previous = defaultdict(set)
    for row in archive:
        day = final_day(row)
        if not day or day > as_of:
            continue
        h, a = row['home_id'], row['away_id']
        if (labels.get(h) != label_key(row['home_name']) or
                labels.get(a) != label_key(row['away_name'])):
            continue
        previous[h, a, row['home_goals'], row['away_goals']].add((day, row['id']))
    seen = defaultdict(set)
    for row in live:
        day = final_day(row)
        if not day or day > as_of:
            continue
        h, a = [live_ids.get((row.get(k+'_badge'), label_key(row.get(k+'_name')))) for k in ('home','away')]
        if not h or not a or h == a:
            continue
        # Some UTC kickoffs are one calendar day after the local match.
        matches = [(d, uid) for d, uid in previous.get((h, a, row['home_goals'], row['away_goals']), ())
                   if abs((day-d).days) <= 1]
        if len(matches) != 1:
            continue
        d, uid = matches[0]
        for team, other in ((h, a), (a, h)):
            seen[team].add((str(d), other, uid, row['id']))
    return {team: sorted(items) for team, items in seen.items()
            if all(len({item[i] for item in items}) >= 2 for i in range(4))}


def admit_rosters(resolver, batches, as_of, normalise):
    """Only reviewed league members with corroborated results may enter here."""
    mapping = json.loads(Path(__file__).with_name('verified_members.json').read_text())
    sources = {s['id']: (s, rows) for s, rows in batches}
    codes = {r['code']: r for r in resolver.clubs.values()}
    for sid, members in mapping.items():
        if sid not in sources:
            continue
        source, rows = sources[sid]
        if source.get('replaces') not in sources:
            continue
        prior, archive = sources[source['replaces']]
        if (source['provider'] != 'gsa' or prior['provider'] != 'fotmob' or
                source['kind'] != 'league' or prior['kind'] != 'league' or
                source['country'] != prior['country'] or source['tier'] != prior['tier']):
            raise ValueError('roster_scope_changed:' + sid)
        country = resolver.countries.get(normalise(source['country']))
        if not country:
            continue
        proof = confirm_members(members, rows, archive, as_of)
        for m in members:
            if m['club']=='opponent_only':
                continue
            pid = m['archive']
            other = scoped_key(sid, m['badge'], m['label'])
            tag = 'fotmob:' + pid
            code = m['club'] if m['club'] != 'new' else 'p' + hashlib.sha256(tag.encode()).hexdigest()[:11]
            existing = codes.get(code)
            bound = {resolver.bindings[k] for k in [('fotmob', pid), ('gsa', other)] if k in resolver.bindings}
            if existing and existing['country'] != country:
                raise ValueError('reviewed_country_mismatch:' + code)
            if existing and m.get('timezone'):
                resolver.home_zones[existing['club']] = m['timezone']
            if pid not in proof:
                continue
            if bound and (not existing or bound != {existing['club']}):
                # Never replace a conflicting binding on the strength of a name.
                continue
            if not existing:
                name = normalise(m['name'])
                if m['club'] != 'new' or not name or resolver.names.get((country, name)):
                    continue
                meta = next(r for r in resolver.clubs.values() if r['country'] == country)
                club = max(resolver.clubs) + 1
                existing = dict(meta, club=club, code=code, name=m['name'], identity=tag,
                                resolution='reviewed_member_two_provider_results')
                resolver.clubs[club] = codes[code] = existing
                resolver.names[country, name].add(club)
                resolver.db.execute('INSERT INTO new_provider_clubs VALUES(?,?)',(club,json.dumps(existing)))
            club = existing['club']
            if m.get('timezone'):
                resolver.home_zones[club] = m['timezone']
            evidence = dict(rule='reviewed_two_provider_results', route=sid, witnesses=proof[pid][:6])
            for provider, key, label in [('fotmob',pid,m['name']),('gsa',other,m['label'])]:
                if (provider, key) not in resolver.bindings:
                    resolver.bind(provider, key, club, label, evidence)
