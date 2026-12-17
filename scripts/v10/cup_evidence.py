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


# Both scoreboards report the same final goals. One uses its generic
# full-time flag for extra time. The match reports confirm the phase.
ARGENTINA_AET = {
    # https://www.tycsports.com/boca-juniors/boca-huracan-milton-gimenez-gol-espalda-galindez-bombonera-torneo-apertura-liga-profesional-id729666.html
    '401871437': ('2026-05-09', '5', '10', 2, 3, 'league'),
    # https://noticiasargentinas.com/deportes/argentinos-juniors-vs-huracan-en-vivo--el-minuto-a-minuto-del-torneo-apertura_a6a0349774d461d3001704c1c
    '401872291': ('2026-05-12', '3', '10', 1, 0, 'league'),
    # https://www.afa.com.ar/2462/posts/rosario-central-derroto-2-1-a-racing-en-tiempo-extra
    '401872179': ('2026-05-13', '17', '15', 2, 1, 'league'),
    # https://noticiasargentinas.com/deportes/gimnasia-derroto-a-newell-s-y-llego-a-los-cuartos-de-final-del-torneo-clausura-2026_a6b04c1747f7e413086557a3c
    '401933756': ('2026-11-23', '9', '14', 4, 2, 'league'),
    # https://noticiasargentinas.com/deportes/boca-recibe-a-gimnasia-y-esgrima-la-plata-por-los-cuartos-de-final-del-torneo-clausura_a6b0ab1b52650c851d70be993
    '401936657': ('2026-11-29', '5', '9', 1, 0, 'league'),
    # https://www.copaargentina.org/es/pwa/news/12001_Estudiantes-de-La-Plata-nuevo-campeon-de-la-Supercopa-Argentina
    '401875813': ('2026-11-12', '8', '9744', 3, 2, 'super_cup'),
}


def reviewed_extra_time(event):
    expected = ARGENTINA_AET.get(event.get('id'))
    actual = tuple(event.get(k) for k in ('date','home_id','away_id','home_goals','away_goals','kind'))
    return (event.get('provider')=='espn' and event.get('leg')==0 and
            event.get('status')=='E' and expected==actual)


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
    if (event.get('kind') not in ('domestic_cup','continental','intercontinental','state','super_cup')
            and not reviewed_extra_time(event)):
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
