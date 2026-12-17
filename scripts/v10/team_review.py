"""Apply reviewed identity corrections to previous bindings and incoming fixtures alike."""
import json
from datetime import date
from pathlib import Path

REVIEW = json.loads(Path(__file__).with_name('reviewed_teams.json').read_text())


def aliases():
    return {**REVIEW['mergers'], **{row['former']:row['code'] for row in REVIEW['modern']}}


def apply_review(resolver, batches, normalise):
    by_code = {r['code']: r for r in resolver.clubs.values()}
    for code, zone in REVIEW['home_zones'].items():
        club = by_code.get(code)
        if club and club['country'] == 'russia':
            resolver.home_zones[club['club']] = zone

    # Relink previously stored provider IDs too. The incoming label is not a club ID.
    merged = {}
    for old, new in aliases().items():
        if old not in by_code or new not in by_code:
            continue
        other, team = by_code[old], by_code[new]
        if other['country'] != team['country']:
            raise ValueError('reviewed_merger_country_changed')
        merged[other['club']] = team
        names = resolver.names[team['country'], normalise(other['name'])]
        names.discard(other['club'])
        names.add(team['club'])
    labels = {(p,k):label for p,k,label in resolver.db.execute('SELECT provider,id,label FROM provider_clubs')}
    for (provider, pid), club in list(resolver.bindings.items()):
        if club in merged:
            team = merged[club]
            del resolver.bindings[provider, pid]
            resolver.bind(provider, pid, team['club'], labels.get((provider,pid),team['name']),
                          dict(rule='reviewed_alias', former=club, code=team['code']))

    # Some badges belong to both senior and reserve teams. Only the scoped
    # (competition, badge, label) GSA key or a distinct FotMob ID may be split.
    redirects = {}
    for entry in REVIEW['splits']:
        parent = by_code.get(entry['former'])
        if not parent:
            continue
        if parent['country'] != entry['country']:
            raise ValueError('reviewed_parent_country_changed')
        code = entry['code']
        team = by_code.get(code)
        if not team and entry.get('existing'):
            raise ValueError('reviewed_existing_team_missing:' + code)
        if not team:
            tag = 'reviewed-team:' + code
            team = dict(parent, code=code, name=entry['name'], identity=tag,
                        club=max(resolver.clubs) + 1,
                        resolution='reviewed_reserve_team' if entry['reserve'] else 'reviewed_separate_club')
            resolver.clubs[team['club']] = by_code[code] = team
            resolver.names[team['country'], normalise(team['name'])].add(team['club'])
            resolver.db.execute('INSERT INTO new_provider_clubs VALUES(?,?)',
                                (team['club'], json.dumps(team)))
        if (team['country'], team['name']) != (entry['country'], entry['name']):
            raise ValueError('reviewed_team_code_conflict:' + code)
        for provider in ('gsa', 'fotmob', 'espn'):
            if provider not in entry:
                continue
            key = provider, entry[provider]
            redirects[key] = (parent['club'], team['club'])
            prior = merged.get(parent['club'], parent)
            if resolver.bindings.get(key) == prior['club']:
                del resolver.bindings[key]
            resolver.bind(*key, team['club'], team['name'],
                          dict(rule=team['resolution'], former=entry['former'], code=code))

    # Never use a disputed old event as a witness to identify another team.
    disputed = set()
    for src, rows in batches:
        for row in rows:
            for side in ('home', 'away'):
                key = src['provider'], str(row.get(side + '_id'))
                if key in redirects:
                    disputed.add((src['id'] + ':' + row['id'], redirects[key][0]))
    if not (disputed or merged):
        return
    resolver.by_pair.clear()
    resolver.tiers.clear()
    for day, rows in resolver.by_date.items():
        kept = []
        for m in rows:
            if m['source'] == 'v10-live' and any(
                    m[k] in merged or (m['source_ref'], m[k]) in disputed for k in ('home','away')):
                continue
            kept.append(m)
            resolver.by_pair[m['home'], m['away']].append(m)
            if m['kind'] == 'league':
                for side in ('home', 'away'):
                    resolver.tiers[m[side]].append((m['day'], m[side + '_tier']))
        resolver.by_date[day] = kept


def superseded(observations, clubs, ids):
    """Withdraw only the old live copy of a positively identified, reprocessed match."""
    codes = {r['club']: r['code'] for r in clubs.values()}
    merges = aliases()
    separate = {(s['former'], s['code'], p, s[p])
                for s in REVIEW['splits'] for p in ('fotmob','gsa','espn') if p in s}
    events = {r['source_ref']: r for r in ids.values() if r['source'] == 'v10-live'}
    invalid = set()
    for source, event in observations:
        old = events.get(source + ':' + event['id'])
        if not old or old['day'].year < 2022 or event.get('lifecycle') != 'result':
            continue
        if any(event.get(k) != old[k] for k in ('home_goals','away_goals','status')):
            continue
        if not event.get('date') or abs((old['day'] - date.fromisoformat(event['date'])).days) > 1:
            continue
        moved = [(codes[old[k]], codes.get(event.get(k)), source.split('-')[0], str(event.get(k + '_id')))
                 for k in ('home','away') if old[k] != event.get(k)]
        if moved and all(new and (merges.get(prev) == new or (prev,new,p,pid) in separate)
                         for prev,new,p,pid in moved):
            invalid.add(old['match_id'])
    return invalid


def guard_competition_bindings(resolver, batches):
    """Two distinct badges in a single league draw cannot share one team ID."""
    for source, rows in batches:
        if source['provider'] != 'gsa' or source.get('kind') != 'league':
            continue
        members = {}
        for row in rows:
            for side in ('home', 'away'):
                badge = row.get(side + '_badge')
                club = resolver.bindings.get(('gsa', row.get(side + '_id')))
                if badge and club is not None:
                    members.setdefault(club, set()).add(badge)
        ambiguous = {club for club,badges in members.items() if len(badges)>1}
        if ambiguous:
            for row in rows:
                if any(resolver.bindings.get(('gsa',row.get(side + '_id'))) in ambiguous
                       for side in ('home','away')):
                    row['conflicting_team_ids'] = True
