"""Repeat the dated association and intercontinental forecast comparisons."""
from collections import Counter, defaultdict
import csv
import sys
import json
from pathlib import Path
import numpy as np
from scipy.optimize import minimize
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from region_fit import REGIONS, PRIOR, HALF_LIFE, probabilities, estimate as original

def design(rows, regions):
    keys={r:i for i,r in enumerate(regions)}
    A=np.zeros((len(rows), len(regions)))
    i=np.arange(len(rows))
    A[i,[keys[r['home_region']] for r in rows]]+=1.
    A[i,[keys[r['away_region']] for r in rows]]-=1.
    return A

def estimate(rows,origin,policy='published',regions=REGIONS,prior=PRIOR,half_life=HALF_LIFE):
    if policy=='global':
        rows=[r for r in rows if r['competition'] in ('FIFA Club World Cup','FIFA Intercontinental Cup','Intercontinental Cup')]
    before=[r for r in rows if r['day'] < origin]
    if not before:return np.zeros(len(regions)),np.eye(len(regions))*prior**2,0
    if any(r['origin']>r['day'] for r in before):raise ValueError("Training forecast made after match date")
    A=design(before,regions)
    m=np.asarray([r['mean'] for r in before]);v=np.asarray([r['variance'] for r in before])
    y=np.array([r['outcome'] for r in before],dtype=int);i=np.arange(len(y))
    dt=(np.datetime64(origin)-np.array([r['day'] for r in before],dtype='datetime64[D]')).astype(int)
    weight=2.**(-dt/(365.2425*half_life))
    if policy=='cluster':
        # The busier of the two clubs determines the effective sample size.
        count=Counter((r['edition'],r[side]) for r in before for side in ('home','away'))
        weight/=np.sqrt([max(count[r['edition'],r[k]] for k in ('home','away')) for r in before])
    def objective(z):
        probs,deriv=probabilities(m+prior*(A@z),v,derivatives=True)
        p=np.maximum(probs[i,y],1e-16)
        loss=float(-np.log(p)@weight+.5*z@z)
        gradient=z-prior*A.T@(weight*deriv[i,y]/p)
        return loss,gradient
    fit=minimize(objective,np.zeros(len(regions)),method='BFGS',jac=True,options={'gtol':4e-7,'maxiter':100})
    if not np.isfinite(fit.fun) or np.max(np.abs(fit.jac))>2e-5:
        raise ArithmeticError('Regional calibration did not converge')
    offset=prior*fit.x
    p,d=probabilities(m+A@offset,v,derivatives=True)
    info=np.sum(d*d/np.maximum(p,1e-16),axis=1)
    cov=np.linalg.inv(np.eye(len(regions))/prior**2+A.T@((weight*info)[:,None]*A))
    return offset,cov,len(before)



def compare(rows,europe=False):
    policies=('published','association') if europe else ('published','cluster','global')
    regions=sorted({r[k] for r in rows for k in ('home_region','away_region')}) if europe else REGIONS
    pools=defaultdict(list)
    team='england' if europe else 'South America'
    for origin in sorted({r['origin'] for r in rows if r['origin']>='2014-01-01'}):
        test=[r for r in rows if r['origin']==origin]
        A=design(test,regions)
        for policy in policies:
            m=np.array([r['mean'] for r in test])
            v=np.array([r['variance'] for r in test])
            if not (europe and policy=='published'):
                if europe:
                    o,c,n=estimate(rows,origin,policy,regions,35.,3.)
                elif policy=='published':
                    o,c,n=original(rows,origin)
                else:
                    o,c,n=estimate(rows,origin,policy)
                m+=A@o
                v+=np.einsum("ij,jk,ik->i",A,c,A)
            p=probabilities(m,v,80)
            assert np.allclose(p,probabilities(-m,v,80)[:,::-1],rtol=0.,atol=2e-12)
            for r,q in zip(test,p):
                r[policy]=q
        for r in test:
            pools['all'].append(r)
            member=team in (r['home_region'],r['away_region'])
            if member:pools[team].append(r)
            if europe:
                if member:
                    bucket='top6' if 1<=r['rank']<=6 else 'other' if r['rank']>6 else 'unknown'
                    pools[bucket].append(r)
                if origin>='2020':
                    pools['since2020'].append(r)
                    if member:
                        pools['england2020'].append(r)
                        pools[bucket+'2020'].append(r)
            elif r['competition'] in ('FIFA Club World Cup','FIFA Intercontinental Cup'):
                pools['global'].append(r)
                if member:
                    pools['sa_global'].append(r)
                    if r['origin'][:4]!='2025':pools['sa_outside_2025'].append(r)
                if r['origin'][:4]=='2025':pools['global2025'].append(r)
                if r['origin'][:4]=='2026':pools['global2026'].append(r)
            elif member:pools['sa_other'].append(r)
    result={}
    for key,sample in pools.items():
        y=np.array([r['outcome'] for r in sample])
        ix=np.arange(len(y))
        sign=np.array([1 if r['home_region']==team else -1 if r['away_region']==team else 0 for r in sample])
        subset=(sign!=0)
        observed=np.sum(.5+(1-y[subset])*sign[subset]/2)
        groups=[r['origin'] if europe else r['edition'] for r in sample]
        g=np.unique(groups,return_inverse=True)[1].ravel()
        scores=dict(n=len(y),clusters=len(set(groups)),focal_games=int(subset.sum()),observed=float(observed))
        for policy in policies:
            p=np.array([r[policy] for r in sample])
            exp=.5+.5*sign*(p[:,0]-p[:,2])
            err=np.column_stack((-np.log(p[ix,y]),((p-np.eye(3)[y])**2).sum(axis=1)))
            se=float(np.sqrt((np.bincount(g,weights=.5+(1-y)*sign/2-exp)**2).sum()))
            if policy=='published':base=err
            dif=err-base
            n=len(set(groups))
            se_delta=(np.sqrt(n/(n-1))*np.linalg.norm([np.bincount(g,weights=v) for v in (dif-dif.mean(0)).T],axis=1)/len(y)).tolist() if n>1 else None
            scores[policy]=dict(scores=err.mean(0).tolist(),expected=float(exp[subset].sum()),paired_cluster_se=se_delta,cluster_residual_rms=se)
        result[key]=scores
    return result


ROOT=Path(__file__).resolve().parents[1]
EVIDENCE=ROOT/'evidence'


def european_inputs(path):
    with path.open(encoding='utf-8',newline='') as f:
        rows=list(csv.DictReader(f))
    for r in rows:
        for field in ('outcome','rank'):
            r[field]=int(r[field])
        for field in ('mean','variance'):
            r[field]=float(r[field])
    return rows


def decision(groups,policy,keys):
    checks={}
    for k in keys:
        src=groups[k]['published']['scores']
        scores=groups[k][policy]['scores']
        if policy=='association':
            checks[k]=scores[0]<src[0] and (k=='since2020' or scores[1]<src[1])
        elif k=='global':
            checks[k]=all(q<p for p,q in zip(src,scores))
        else:
            checks[k]=all(q<=p for p,q in zip(src,scores))
    return dict(checks=checks,passes=all(checks.values()))


def run(europe,world):
    for rows in (europe,world):
        if not rows or len(set(r['match_id'] for r in rows))!=len(rows):
            raise ValueError('Duplicate or absent fixtures')
        if any(r['origin']>r['day'] or r['outcome'] not in (0,1,2) for r in rows):
            raise ValueError('Forecast includes later information or lacks an outcome')
    if len(set(r['origin'] for r in europe))!=17:
        raise ValueError('Missing European windows')
    europe_stats=compare(europe,True)
    global_stats=compare(world)
    checks={'association':decision(europe_stats,'association',['all','england','since2020'])}
    for model in ('cluster','global'):
        checks[model]=decision(global_stats,model,['all','global','South America','sa_global'])
    return dict(europe=europe_stats,world=global_stats,decisions=checks)


def main():
    europe=european_inputs(EVIDENCE/'europe-2010-26.csv')
    world=json.loads((ROOT/'studies'/'regional-input-20261219.json').read_text())
    summary=run(europe,world)
    if '--verify' in sys.argv:
        saved=json.loads((EVIDENCE/'forecast-tests.json').read_text())
        if saved['decisions']!=summary['decisions']:
            raise ValueError('Forecast decision changed')
        for area in ('europe','world'):
            for k,g in summary[area].items():
                for field,v in g.items():
                    expected=saved[area][k][field]
                    if isinstance(v,dict):
                        for section,actual in v.items():
                            if actual is not None and not np.allclose(actual,expected[section],atol=2e-8,rtol=0.):
                                raise ValueError((k,field,section))
                    elif v!=expected:raise ValueError((k,field))
        print(summary['decisions'])
    else:
        print(json.dumps(summary,indent=2,allow_nan=False))


if __name__=='__main__':
    main()
