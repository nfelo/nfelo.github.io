"""Direct joint current variances for the eight named diagnostic clubs."""
import argparse,json,multiprocessing as mp
from pathlib import Path
import numpy as np
from temporal_shared_assessment import load_fit
from temporal_uncertainty import contrast_variance
from network import sha
ROOT=Path(__file__).resolve().parent
WORK=None

def joint_variance(g,operator,preconditioner,b,c):
    conditional=g.regional_factor.solve(c)
    effective=b+g.raw_temporal_product(g.phi@conditional)
    result=contrast_variance(operator,preconditioner,effective)
    regional=float(c@conditional);result['variance']+=regional
    result['sd']=float(np.sqrt(result['variance']));result['conditional_regional_variance']=regional
    return result

def solve_current(club):
    g,op,pre,reference,ends,transport,sampled,meta=WORK
    node=int(ends[club]);day=int(g.node_day.max());b=np.zeros(g.n)
    b[reference]=-1./len(reference);b[node]+=1.;c=transport.getrow(club).toarray().ravel()
    exact=joint_variance(g,op,pre,b,c);future=60.**2*(day-g.node_day[node])/365.
    exact['variance']+=future;exact['sd']=float(np.sqrt(exact['variance']))
    row=dict(meta['clubs'][club],state=node,current_day=day,local_future_variance=float(future),
        sampled_sd=float(np.sqrt(sampled[club]+future)),**exact)
    row['sampled_minus_exact_sd']=row['sampled_sd']-row['sd'];return row

def main(workers=4):
    global WORK
    g,mean,gamma,meta,fit=load_fit()
    with np.load(ROOT/'results/temporal-shared-uncertainty.npz') as z:
        u=json.loads(str(z['metadata']))
        if u['draw_count']!=128 or u['status']!='completed':raise ValueError('all uncertainty draws required')
        sampled=z['current_sum_squares']/128.;reference=z['reference'].copy()
    ends=np.r_[np.flatnonzero(np.diff(g.node_club)),g.n-1];day=int(g.node_day.max())
    transport=g.basis(g.regions,np.full(g.nc,day))-g.phi[ends]
    _,_,curvature=g.likelihood(mean);op=g.operator(curvature);pre=g.preconditioner(curvature)
    wanted={('england','Arsenal FC'),('england','Brighton & Hove Albion'),('england','AFC Bournemouth'),
        ('saudi-arabia','Al Hilal FC'),('egypt','Al Ahly'),('netherlands','Ajax'),('japan','Kawasaki Frontale'),('tunisia','ES Tunis')}
    identity=dict(fit_signature=fit['signature'],uncertainty_signature=u['signature'],source_sha256=sha(__file__))
    path=ROOT/'results/temporal-shared-exact.json';result=dict(identity=identity,status='running',results=[],release_approved=False)
    if path.exists():
        result=json.loads(path.read_text())
        if result['identity']!=identity:raise ValueError('exact contrast identity mismatch')
    complete={r['code'] for r in result['results']}
    requests=[i for i,r in enumerate(meta['clubs']) if (r['country'],r['name']) in wanted and r['code'] not in complete]
    WORK=g,op,pre,reference,ends,transport,sampled,meta
    with mp.get_context('fork').Pool(workers) as pool:
        for row in pool.imap_unordered(solve_current,requests):
            result['results'].append(row);tmp=path.with_suffix('.json.tmp')
            tmp.write_text(json.dumps(result,indent=2)+'\n');tmp.replace(path);print(json.dumps(row),flush=True)
    result['status']='completed';path.write_text(json.dumps(result,indent=2)+'\n')

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--workers',type=int,default=4);main(p.parse_args().workers)
