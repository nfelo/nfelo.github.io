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


# Confirmed single-game knockout or tiebreak formats. A numeric round alone
# does not establish that a match is single-legged. Keep new formats on hold.
SINGLE = {
    # Early domestic rounds, the Portuguese final and Russian Super Cup.
    '193': {'1','2','3','4','5','6'}, '186': {'3','4','final'},
    '9253': {'1','2'}, '235': {'1'}, '9441': {'2'}, '10654': {'1','4'},
    '195': {'final'}, '133': {'1','4'}, '206': {'1'}, '137': {'1','2'},
    '330': {'1'}, '278': {'3'}, '224': {'4'}, '242': {'4'}, '209': {'2'},
    '132': {'1'}, '142': {'2'}, '134': {'8'},
    # Copa del Rey first round. The two-leg semi-finals remain excluded.
    # https://rfef.es/es/noticias/disenada-la-primera-eliminatoria-de-la-copa-del-rey-mapfre-202526
    '138': {'1'},
    '10074': {'final'},  # Saudi Super Cup
    # League play-offs, deciders and group tiebreakers.
    '8944': {'1/4'}, '9296': {'championship - quarter-finals'},
    '8938': {'3','4','5','1/4'}, '9126': {'championship decider'},
    '112': {'clausura - 8th finals','clausura - quarter-finals'},
}
LEAGUE_DECIDERS = {
    'espn-usa.usl.1:401931661': ('2026-10-30', '17361', '18159'),
    'espn-usa.usl.1:401931660': ('2026-10-30', '9729', '22164'),
    'espn-usa.usl.1:401931662': ('2026-10-30', '17832', '17827'),
    'espn-usa.usl.1:401931658': ('2026-11-01', '21822', '17830'),
    'espn-usa.usl.1:401933010': ('2026-11-07', '9729', '19411'),
    'espn-usa.usl.1:401933617': ('2026-11-16', '19408', '17828'),
    'espn-usa.1:401933555': ('2026-11-19', '9726', '4771'),
    'espn-usa.usl.1:401935130': ('2026-11-21', '17828', '17832'),
    'espn-uru.1:401936333': ('2026-11-27', '5492', '9903'),
    'espn-usa.1:401933721': ('2026-11-28', '9723', '185'),
    'espn-arg.1:401936353': ('2026-11-28', '21', '11'),
    'espn-arg.1:401938808': ('2026-12-12', '17', '16'),
}


def confirmed_fotmob(source, event):
    """Check the provider's final phase and football score independently of kicks."""
    raw = event.get('raw_status')
    if not isinstance(raw,dict) or not re.fullmatch(r'fotmob-\d+',source):
        return False
    if (event.get('provider')!='fotmob' or raw.get('finished') is not True
            or raw.get('started') is not True or raw.get('cancelled') is not False
            or raw.get('awarded') is not False or event.get('lifecycle')!='result'):
        return False
    reason=raw.get('reason') or {}
    labels={'P':('Pen','afterpenalties'), 'E':('AET','afterextra')}
    if (not isinstance(reason,dict) or
            labels.get(event.get('status'))!=(reason.get('short'),reason.get('longKey'))):
        return False
    if raw.get('scoreStr')!=f"{event.get('home_goals')} - {event.get('away_goals')}":
        return False
    if event.get('leg')==2:
        # The matching first leg is required in checked_scores below.
        return source in ('fotmob-9851','fotmob-9464','fotmob-11646','fotmob-9039')
    if event.get('leg')!=0 or event.get('aggregate_before_home') is not None:
        return False
    if source=='fotmob-10619':
        # The two 0–0 legs are linked again when the archive is applied.
        return (event.get('id'),event.get('date'),event.get('home_id'),event.get('away_id'),
                event.get('status'),event.get('home_goals'),event.get('away_goals')) == (
                    '4927930','2025-09-28','164891','1404987','P',0,0)
    return (event.get('date','')[:4] in ('2025','2026') and
            (event.get('round_name') or '').strip().casefold() in SINGLE.get(source[7:],set()))


def confirmed_playoff(source, event):
    if source=='espn-fra.1.promotion.relegation' and event.get('kind')=='playoff':
        return (tuple(event.get(k) for k in ('id','date','home_id','away_id','status','leg',
                'home_goals','away_goals','home_shootout','away_shootout','aggregate_before_home'))==
                ('401871811','2026-05-15','178','7719','P',0,0,0,7,6,None))
    ref=source+':'+str(event.get('id'))
    return (event.get('provider')=='espn' and event.get('kind')=='league' and event.get('leg')==0
            and event.get('aggregate_before_home') is None and
            LEAGUE_DECIDERS.get(ref)==tuple(event.get(k) for k in ('date','home_id','away_id')))


def phase_outcome(event, source=''):
    """Use a confirmed knockout phase to recover W/D/L only, never goal counts.

    Reaching extra time or a shootout requires a level tie at 90 minutes.
    In a second leg the home side must have cancelled the first-leg margin.
    """
    raw = event.get('raw_status') or {}
    status = event.get('status')
    labels = {'P':'STATUS_FINAL_PEN', 'E':'STATUS_FINAL_AET'}
    fotmob=source.startswith('fotmob-')
    if fotmob:
        if not confirmed_fotmob(source,event):
            return None
    elif (status not in labels or raw.get('name') != labels[status] or
            raw.get('completed') is not True or event.get('lifecycle')!='result'):
        return None
    elif (event.get('kind') not in ('domestic_cup','continental','intercontinental','state','super_cup')
            and not reviewed_extra_time(event) and not confirmed_playoff(source,event)):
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
        if before + h != a:
            return None
        if not (fotmob and kicks==[None,None]) and (
                any(type(k) is not int or k<0 for k in kicks) or kicks[0]==kicks[1]):
            return None
    elif before + h == a:
        return None
    return 0 if before<0 else 2 if before>0 else 1


def checked_scores(observations, connection):
    """Require the same source event, clubs, day, football score, status and leg."""
    rows = {}
    for source, event in observations:
        if (not source.startswith(("espn-","fotmob-")) or event.get("lifecycle") != "result" or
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
        source=ref.split(':')[0]
        goals = event.get("regulation_goals") if source.startswith('espn-') else None
        phase = phase_outcome(event,source) if goals is None else None
        if source.startswith('fotmob-'):
            if phase is None:
                continue
            if leg==2:
                first=connection.execute("""
                    SELECT f.match_id, f.away_goals-f.home_goals
                    FROM matches s JOIN matches f ON s.tie_key=f.tie_key
                        AND s.competition_key=f.competition_key AND s.season=f.season
                        AND f.leg=1 AND f.home=s.away AND f.away=s.home
                    WHERE s.match_id=? AND f.day<s.day AND f.status='F'
                      AND s.aggregate_after_home=s.aggregate_before_home+s.home_goals-s.away_goals
                """,[mid]).fetchall()
                if len(first)!=1 or first[0][1]!=before:
                    continue
        if not kicks and not goals and phase is None:
            continue
        evidence[mid] = dict(ref=ref, day=day, home=home, away=away, hg=hg, ag=ag,
                             status=status, leg=leg, before=before, goals=goals, kicks=kicks)
        if phase is not None:
            evidence[mid]["phase_outcome"] = phase
            if source.startswith('fotmob-'):
                evidence[mid]['phase_basis']=event['raw_status']['reason']['longKey']
                if leg==2:
                    evidence[mid]['first_leg']=first[0][0]
    return evidence
