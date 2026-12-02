"""Load the exact completed shared fit without refitting."""
import json
from pathlib import Path
import numpy as np
from temporal_shared_region import SharedRegionGraph
from network import sha

ROOT=Path(__file__).resolve().parent


def load_fit():
    selected=json.loads((ROOT/'results/temporal-shared-forward-summary.json').read_text())['aggregate']['selected_sd']
    path=ROOT/f'results/temporal-shared-full-{int(selected)}.json'
    fit=json.loads(path.read_text())
    if fit['status']!='converged':raise ValueError('shared full fit incomplete')
    for name,digest in fit['identity']['sources'].items():
        if sha(ROOT/name)!=digest:raise ValueError('shared fit source changed: '+name)
    with np.load(ROOT/'results/temporal-input-full.npz') as z:a={k:z[k].copy() for k in z.files}
    a['time_precision']*=(185./fit['identity']['local_sd'])**2
    with np.load(path.with_suffix('.checkpoint.npz')) as z:
        mean=z['mean'].copy();state=json.loads(str(z['metadata']))
    if state['signature']!=fit['signature']:raise ValueError('shared checkpoint identity mismatch')
    metadata=json.loads((ROOT/'results/temporal-input-full.json').read_text())
    regions=np.unique([r['continent'] for r in metadata['clubs']],return_inverse=True)[1]
    countries=np.unique([r['country'] for r in metadata['clubs']],return_inverse=True)[1]
    graph=SharedRegionGraph(a,regions,selected,countries=countries)
    return graph,mean,graph.profile_gamma(mean),metadata,fit
