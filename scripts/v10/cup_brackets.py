"""Reviewed neutral cup draws and updates from published GSA knockout pages."""
import re
from lxml import html

# Federation draw and full-time reports, including the host (Kuwait).
# https://www.saff.com.sa/Championships/live-372
# The third match is a fixture. Never infer a result from a scheduled time.
SAUDI = {
    '4562531': ('2026-12-19', '6184', '2176', 'Semifinals', (0, 2)),
    '4562532': ('2026-12-20', '4453', '5397', 'Semifinals', (2, 0)),
    '4619097': ('2026-12-23', '2176', '4453', 'Final', None),
}
LABELS = {'6184': 'Al Qadisiyah Saudi Club', '2176': 'Al Ahli Saudi Club',
          '4453': 'Al Nassr Saudi Club', '5397': 'Al Kholood Saudi Club'}


def published_rows(as_of):
    rows = {}
    for mid, (date, home, away, stage, result) in SAUDI.items():
        score = result if date <= str(as_of) else None
        rows[mid] = dict(id=mid, provider='gsa', date=date, date_basis='provider_local_date',
                         season=2026, round_name=stage, leg=0, neutral=True, venue_country='Kuwait',
                         home_id=home, home_name=LABELS[home], away_id=away, away_name=LABELS[away],
                         lifecycle='result' if score else 'fixture', status='F' if score else None,
                         home_goals=score[0] if score else None, away_goals=score[1] if score else None,
                         source_url='https://www.saff.com.sa/Championships/live-372')
    return rows


def bracket(source, fetcher, as_of, previous):
    """Accept only an exact event, date and ordered pair, with an unambiguous final score."""
    if (source['bracket'], source['id']) != ('saudi-2026', 'gsa-81669'):
        raise ValueError('unknown_cup_bracket')
    rows = published_rows(as_of)
    for prior in previous:
        row = rows.get(prior['id'])
        if (row and prior['lifecycle']=='result' and row['lifecycle']=='fixture' and
                all(prior.get(k)==row[k] for k in ('date','home_id','away_id'))):
            rows[row['id']] = prior
    if all(v['lifecycle']=='result' for v in rows.values()):
        return list(rows.values())
    try:
        page = html.fromstring(fetcher.text(source['url']))
        seen = set()
        for node in page.xpath('//a[contains(concat(" ",normalize-space(@class)," ")," gsa-match-rounds-v2__match ")]'):
            link = re.search(r'/soccer/match/(\d{4}-\d\d-\d\d)/[^/]+/(\d+)/?$',node.get('href',''))
            if not link or link[2] not in rows:
                continue
            row = rows[link[2]]
            badges = []
            for img in node.xpath('.//img'):
                m = re.search(r'/(?:clubs|sport_entity)/[^/]+/(\d+)(?:_\d+)?\.',img.get('src',''))
                if m:
                    badges.append((m[1],img.get('alt','').removeprefix('logo of ')))
            expected = [(row[s+'_id'],row[s+'_name']) for s in ('home','away')]
            if link[1]!=row['date'] or badges!=expected or link[2] in seen:
                raise ValueError('cup_draw_conflict:'+link[2])
            seen.add(link[2])
            if row['date']>str(as_of) or row['lifecycle']=='result':
                continue
            scores = node.xpath('.//*[contains(concat(" ",normalize-space(@class)," ")," gsa-match-played ")]')
            if len(scores)!=1 or node.xpath('.//*[contains(@class,"-live")]'):
                continue
            panel = scores[0].getparent()
            raw = ' '.join(panel.text_content().split())
            pair = re.fullmatch(r'(\d+)\s*:\s*(\d+)',raw)
            if not pair or int(pair[1])==int(pair[2]):
                source.setdefault('_warnings',[]).append(dict(event=link[2],error='unconfirmed_score_phase'))
                continue
            row.update(home_goals=int(pair[1]),away_goals=int(pair[2]),status='F',
                       lifecycle='result',source_url=node.get('href'))
        if set(rows) != seen:
            raise ValueError('incomplete_draw')
    except (OSError, ValueError, TimeoutError, RuntimeError, html.etree.Error) as exc:
        source.setdefault('_warnings',[]).append(dict(error=str(exc),fallback='federation_draw'))
        source['_retry']=True
    return list(rows.values())
