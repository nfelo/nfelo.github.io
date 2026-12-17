"""Validate football goals, regulation outcomes and shootout kicks separately."""
import re


def regulation_score(row, details):
    """Only use a complete scoring log consistent with the final and the tie."""
    if row.get("status") not in ("E", "P") or not isinstance(details, list):
        return None
    if row.get("leg") == 0:
        before = 0
    elif row.get("leg") == 2 and type(row.get("aggregate_before_home")) is int:
        before = row["aggregate_before_home"]
    else:
        return None
    teams = [row["home_id"], row["away_id"]]
    total, normal = [0, 0], [0, 0]
    for detail in details:
        if not isinstance(detail, dict):
            return None
        if not detail.get("scoringPlay") or detail.get("shootout") is True:
            continue
        team = str((detail.get("team") or {}).get("id"))
        stamp = str((detail.get("clock") or {}).get("displayValue", ""))
        minute = re.fullmatch(r"(\d+)'(?:\+\d+')?", stamp)
        if (team not in teams or detail.get("scoreValue") != 1 or
                detail.get("shootout") is not False or not minute or
                not 1 <= int(minute[1]) <= 120):
            return None
        side = teams.index(team)
        total[side] += 1
        if int(minute[1]) <= 90:
            normal[side] += 1
    if total != [row.get("home_goals"), row.get("away_goals")]:
        return None
    if before + normal[0] != normal[1]:
        return None
    if row["status"] == "P" and before + total[0] != total[1]:
        return None
    return normal


def phase_outcome(event):
    """Use a confirmed knockout phase to recover W/D/L only, never goal counts.

    Reaching extra time or a shootout requires a level tie at 90 minutes.
    In a second leg the home side must have cancelled the first-leg margin.
    """
    raw = event.get('raw_status') or {}
    status = event.get('status')
    labels = {'P':'STATUS_FINAL_PEN', 'E':'STATUS_FINAL_AET'}
    if (status not in labels or raw.get('name') != labels[status] or
            raw.get('completed') is not True or event.get('lifecycle')!='result'):
        return None
    if event.get('kind') not in ('domestic_cup','continental','intercontinental','state','super_cup'):
        return None
    if event.get('leg') == 0:
        before = 0
    elif event.get('leg') == 2 and type(event.get('aggregate_before_home')) is int:
        before = event['aggregate_before_home']
    else:
        return None
    h, a = event.get('home_goals'), event.get('away_goals')
    if type(h) is not int or type(a) is not int or min(h,a)<0:
        return None
    if h < -before or a < before:
        return None
    if status == 'P':
        kicks = [event.get(k+'_shootout') for k in ('home','away')]
        if before + h != a or any(type(k) is not int or k<0 for k in kicks) or kicks[0]==kicks[1]:
            return None
    elif before + h == a:
        return None
    return 0 if before<0 else 2 if before>0 else 1


def checked_scores(observations, connection):
    """Require the same source event, clubs, day, football score, status and leg."""
    rows = {}
    for source, event in observations:
        if (not source.startswith("espn-") or event.get("lifecycle") != "result" or
                event.get("status") not in ("P", "E") or not str(event.get("id", "")).isdigit()):
            continue
        rows[source + ":" + event["id"]] = event
    if not rows:
        return {}
    matches = connection.execute("""
        SELECT m.match_id, m.source_ref, CAST(m.day AS VARCHAR), m.home, m.away,
               m.home_goals, m.away_goals, m.status, m.leg, m.aggregate_before_home,
               h.code, a.code
        FROM matches m JOIN clubs h ON h.club=m.home JOIN clubs a ON a.club=m.away
        WHERE m.source='v10-live' AND m.status IN ('P','E')
    """).fetchall()
    evidence = {}
    for mid, ref, day, h, a, hg, ag, status, leg, before, home, away in matches:
        event = rows.get(ref)
        if not event or [event.get(k) for k in ("date","home","away","home_goals","away_goals",
                "status","leg","aggregate_before_home")] != [day,h,a,hg,ag,status,leg,before]:
            continue
        kicks = [event.get(k + "_shootout") for k in ("home", "away")]
        if status != "P" or any(type(k) is not int or k < 0 for k in kicks) or kicks[0] == kicks[1]:
            kicks = None
        goals = event.get("regulation_goals")
        phase = phase_outcome(event) if goals is None else None
        if not kicks and not goals and phase is None:
            continue
        evidence[mid] = dict(ref=ref, day=day, home=home, away=away, hg=hg, ag=ag,
                             status=status, leg=leg, before=before, goals=goals, kicks=kicks)
        if phase is not None:
            evidence[mid]["phase_outcome"] = phase
    return evidence
