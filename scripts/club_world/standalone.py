import base64
import csv
import json
from pathlib import Path
import numpy as np
from presentation import read

ROOT=Path(__file__).resolve().parent


def render(directory):
    world=directory/'world'
    with (world/'current-rankings.csv').open() as f:
        current=[[int(r['rank']),r['name'],r['country_name'],r['last'],float(r['rating']),float(r['se']),int(r['matches']),r['code']] for r in csv.DictReader(f)]
    with (world/'historical-peaks.csv').open() as f:
        peaks=[[int(r['rank']),r['club'],r['association'],r['peak_date'],float(r['peak_rating']),float(r['standard_deviation']),int(r['matches_at_peak'])] for r in csv.DictReader(f)]
    w=read(directory/'data/world-forecasts.json')
    matrix=np.frombuffer(base64.b64decode(w['draws']),dtype='<f4').reshape(-1,w['draw_count'])
    ids={k:i for i,k in enumerate(w['keys'])};ind=[ids[r[7]] for r in current]
    w['draws']=base64.b64encode(matrix[ind].tobytes()).decode()
    for k in ('keys','mu','region','last'):w[k]=[w[k][i] for i in ind]
    pools=read(world/'decision.json')['pools']
    scores=[[name,str(pools[k]['games']),*[f"{a:.3f} → {b:.3f}" for a,b in zip(pools[k]['baseline'],pools[k]['candidate'])]] for name,k in
            [('FIFA across 14 editions','FIFA 2014 onward'),('2025 World Cup groups','2025 intercontinental groups'),('Libertadores, 2014–16','2014-2016 Libertadores'),('Other cups','Other intercontinental cups')]]
    payload=json.dumps(dict(current=current,peaks=peaks,posterior=w,scores=scores),ensure_ascii=False,allow_nan=False,separators=(',',':')).replace('<','\\u003c')
    html=(ROOT/'preview.html').read_text().replace('@@FORECAST@@',(ROOT/'forecast.js').read_text()).replace('@@DATA@@',payload)
    (world/'Club_Rankings.html').write_text(html,encoding='utf-8')
