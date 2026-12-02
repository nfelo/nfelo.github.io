"""Determine eligible peak dates and directly check the leading table and unstable screening cases."""
from pathlib import Path
import json
import numpy as np
from scipy.stats import chi2
from compute import DRAWS,fitted,json_write
from era_contrasts import DateCohorts
from peak_bounds import inverse_norm_bound, CLUBS

LIMIT=145.**2
STATE=None
def select(means,sd,count,co):
    value=np.where((count>=50)&(sd<=145.)&np.isfinite(means),means,-np.inf)
    chosen={}
    for c,(l,r) in enumerate(zip(co.starts,co.ends)):
        i=l+np.argmax(value[l:r])
        if np.isfinite(value[i]):chosen[c]=int(i)
    return chosen

def direct(c):
    mu,nd,counts,co,idx,solver,spectral,initial=STATE
    l,r=co.starts[c],co.ends[c]
    ref=co.a[idx[l:r]]
    bridge=co.bridge_variance[idx[l:r]]
    bounds=np.maximum(bridge.copy(),initial[l:r])
    vals=np.where((counts[l:r]>=50)&np.isfinite(mu[l:r]),mu[l:r],-np.inf)
    calls=0
    for j in np.argsort(-vals,kind='stable'):
        if vals[j]==-np.inf:break
        if bounds[j]>LIMIT:continue
        i=l+j
        b=-ref.getrow(j).toarray().ravel();b[i]+=1.;b=b[1:]
        u,_,residual=solver.solve(b,tol=1.e-8)
        ju=solver.J@u;energy=float(u@ju);value=float(b@u)
        if residual>1.e-6 or energy<=0:raise ArithmeticError('Precision solve did not converge')
        full=np.r_[0.,u];proj=full[l:r]-ref@full
        implied=bridge+np.maximum(0.,proj**2/energy*(1.-1e-9)-1e-8)
        bounds=np.maximum(bounds,implied)
        upper=(bridge[j]+2.*value-energy+spectral*np.linalg.norm(b-ju)**2)*(1.+1.e-9)+1.e-8
        calls+=1
        if upper+1.e-5<implied[j]:raise ArithmeticError('Variance bounds conflict')
        if upper<=LIMIT:
            return int(c),dict(node=int(i),sd=float(np.sqrt(bridge[j]+value)),sd_upper=float(np.sqrt(upper)),solves=calls)
        if implied[j]<=LIMIT:raise ArithmeticError('Threshold too close for certified classification')
    return int(c),dict(node=None,solves=calls)

def rank(through,work,workers=3):
    global STATE
    with np.load(work/'means.npz') as z:
        mu=z['mean'];nd=z['days'];count=z['count'];teams=z['teams'];signature=str(z['signature'])
        co=DateCohorts(nd,z['club'],z['dates'],z['elite'])
    with np.load(work/'deviations.npz') as z:
        if str(z['signature'])!=signature:raise ValueError('Dated inputs differ')
        sd=z['sd'];halves=z['half_sd'];br=z['bridge']
    raw=select(mu,sd,count,co);h1,h2=[select(mu,h,count,co) for h in halves]
    all_clubs=set(range(len(teams)))
    disagree={c for c in all_clubs if len({raw.get(c),h1.get(c),h2.get(c)})>1}
    named={c for c,(_,n,ct) in enumerate(teams) if CLUBS.get(n)==ct or (ct,n) in
           {('england','Arsenal FC'),('england','Brighton & Hove Albion')}}
    eligible=np.isfinite(mu)&(count>=50)
    scope=json.loads((work/'scope.json').read_text())
    if not eligible.any():
        json_write(work/'selected.json',dict(signature=signature,through=through,scope=scope,
                   raw_count=0,half_counts=[0,0],examined_instability=0,membership_differences=0,
                   date_differences=0,checked_clubs=0,direct_solves=0,mean_dates=0,top_twenty=[],
                   changed_membership=0,changed_dates=0,selected={}))
        return
    upper_mean=np.maximum.reduceat(np.where(eligible,mu,-np.inf),co.starts)
    order=np.lexsort((teams[:,0],-upper_mean))
    stamp=signature
    # These simultaneous bounds exclude dates whose uncertainty is already beyond the ceiling.
    # The one-sided probability of any false exclusion is at most 0.1% over this fit.
    q=DRAWS/chi2.isf(.001/int(eligible.sum()),DRAWS)
    lower=br+np.maximum(sd**2-br,0.)*q
    a,clubs,stamp2,model,x,fisher,solver=fitted(through,work)
    if stamp2!=signature:raise ValueError('Different model')
    path=work/'direct-results.json';records={}
    if path.is_file():
        j=json.loads(path.read_text())
        if j['signature']!=stamp:raise ValueError('Different peak geometry')
        records={int(c):r for c,r in j['results'].items()}
    def save():
        json_write(path,dict(signature=stamp,results=records))
    STATE=(mu,nd,count,co,np.searchsorted(co.days,nd),solver,inverse_norm_bound(a,fisher,model),lower)
    try:
        # An unconstrained maximum is a deterministic upper bound on every eligible maximum.
        # Qualify the leaders directly and check every other club against the twentieth score.
        head=[]
        for c in order:
            if not np.isfinite(upper_mean[c]):break
            if len(head)>=20 and upper_mean[c]<mu[records[head[-1]]['node']]:break
            if int(c) not in records:
                _,r=direct(c);records[int(c)]=r
                if len(records)%4==0:save()
            if records[int(c)]['node'] is not None:
                head=sorted(head+[int(c)],key=lambda k:(-mu[records[k]['node']],teams[k,0]))[:20]
        save()
        todo=sorted(c for c in (named|disagree)-set(records) if np.isfinite(upper_mean[c]))
        print('Leading positions resolved. Reviewing',len(todo),'additional clubs;',len(disagree),'sensitive to the uncertainty draws.',flush=True)
        from variance_screen import resolve
        def record_result(c, result):
            records[c] = result
            save()
        resolve(todo, STATE, workers, record_result)
        selected=dict(raw)
        for c,r in records.items():
            if r['node'] is None:selected.pop(c,None)
            else:selected[c]=r['node']
        sorted_clubs=sorted(selected,key=lambda c:(-mu[selected[c]],teams[c,0]))
        if sorted_clubs[:len(head)]!=head:raise AssertionError('Leading ordering inconsistent')
        data=dict(signature=stamp,through=through,scope=scope,raw_count=len(raw),half_counts=[len(h1),len(h2)],
                  examined_instability=len(disagree),membership_differences=len(h1.keys()^h2.keys()),
                  date_differences=sum(h1[k]!=h2[k] for k in h1.keys()&h2.keys()),
                  checked_clubs=len(records),direct_solves=sum(v['solves'] for v in records.values()),
                  mean_dates=int(eligible.sum()),top_twenty=[str(teams[c,0]) for c in head],
                  changed_membership=len(raw.keys()^selected.keys()),changed_dates=sum(raw[c]!=selected[c] for c in raw.keys()&selected.keys()),
                  selected={str(teams[c,0]):dict(node=int(selected[c]),sd=records[c]['sd'] if c in records else float(sd[selected[c]]),
                                               direct=c in records) for c in sorted_clubs})
        json_write(work/'selected.json',data)
    finally:
        STATE=None
        solver.close()

if __name__=='__main__':
    import sys
    rank(sys.argv[1],Path(sys.argv[2]),int(sys.argv[3]) if len(sys.argv)>3 else 3)
