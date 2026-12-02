"""Remove Monte Carlo averaging error from the two small primary comparisons."""
import json,multiprocessing as mp
from pathlib import Path
import numpy as np
from numpy.polynomial.hermite import hermgauss
from temporal_country_preconditioner import CountryCalendarGraph
from temporal_shared_region import SharedRegionGraph
from temporal_shared_forward import mapping,setup_prediction
from temporal_shared_exact import joint_variance
from temporal_uncertainty import contrast_variance
from temporal_likelihood import probabilities
from temporal_forward import scores
from network import sha
ROOT=Path(__file__).resolve().parent
WORK=None

def integrate(mean,variance,n):
    x,w=hermgauss(n)
    p=probabilities(mean+np.sqrt(2.*variance)*x)[0]
    return np.sum(p*w[:,None],axis=0)/np.sqrt(np.pi)

def solve(i):
    g,op,pre,a,base,future,transport=WORK
    h=int(a['eval_home'][i]);away=int(a['eval_away'][i]);b=np.zeros(g.n);b[h]+=1.;b[away]-=1.
    if transport is None:r=contrast_variance(op,pre,b)
    else:r=joint_variance(g,op,pre,b,transport.getrow(i).toarray().ravel())
    total=r['variance']+future[i];p64=integrate(base[i],total,64);p128=integrate(base[i],total,128)
    error=float(np.max(np.abs(p64-p128)))
    if error>1e-5:raise ArithmeticError('quadrature unresolved')
    return dict(index=int(i),mean=float(base[i]),variance=float(total),probabilities=p128.tolist(),
        quadrature_error=error,**{k:r[k] for k in ['iterations','relative_residual']})

def main():
    global WORK
    identity=dict(source_sha256=sha(__file__),model_sha256=sha(ROOT/'temporal_shared_region.py'),
        contrast_sha256=sha(ROOT/'temporal_shared_exact.py'))
    output=ROOT/'results/temporal-shared-primary-exact.json'
    report=dict(identity=identity,status='running',windows=[],release_approved=False)
    if output.exists():
        report=json.loads(output.read_text())
        if report['identity']!=identity:raise ValueError('direct comparison identity mismatch')
    for label in ['england2023','cwc2025']:
        row=next((r for r in report['windows'] if r['label']==label),None)
        if row is None:row=dict(label=label,candidates={});report['windows'].append(row)
        with np.load(ROOT/f'results/international-{label}.input.npz') as z:a={k:z[k].copy() for k in z.files}
        meta=json.loads((ROOT/f'results/international-{label}.input.json').read_text())
        mask=(a['eval_england']&np.char.startswith(a['eval_competition'],'UEFA ')) if label=='england2023' else a['eval_cwc_group']&a['eval_cross_confederation']
        countries,regions,names=mapping(a,meta);b=dict(a);b['time_precision']=a['time_precision']*(185./60.)**2
        for name in ['independent','shared']:
            if name in row['candidates']:continue
            shared=name=='shared';stem=f'shared-international-{label}-30' if shared else f'international-{label}-60'
            fitted=json.loads((ROOT/f'results/{stem}.fit.json').read_text())
            if fitted['status']!='converged':raise ValueError('prefix fit incomplete')
            with np.load(ROOT/f'results/{stem}.fit.checkpoint.npz') as z:
                mean=z['mean'].copy();state=json.loads(str(z['metadata']))
                if state['signature']!=fitted['signature']:raise ValueError('prefix mismatch')
            if shared:
                g=SharedRegionGraph(b,regions,30.,end_day=int(a['eval_day'].max())+1,countries=countries)
                h,away,transport,base,future=setup_prediction(g,a,mean)
            else:
                g=CountryCalendarGraph(b,countries);transport=None;h=a['eval_home'];away=a['eval_away']
                base=mean[h]-mean[away]+a['eval_advantage'];future=60.**2*(2*a['eval_day']-a['node_day'][h]-a['node_day'][away])/365.
            _,_,curvature=g.likelihood(mean);op=g.operator(curvature);pre=g.preconditioner(curvature)
            WORK=g,op,pre,a,base,future,transport
            with mp.get_context('fork').Pool(4) as pool:rows=list(pool.imap_unordered(solve,np.flatnonzero(mask)))
            rows.sort(key=lambda r:r['index']);prediction=np.zeros((len(mask),3))
            for r in rows:prediction[r['index']]=r['probabilities']
            groups={}
            for i in np.flatnonzero(mask):
                for col,field in [(0,'eval_original_home'),(2,'eval_original_away')]:
                    club=meta['clubs'][int(a[field][i])]
                    if label=='england2023' and club['country']!='england':continue
                    key=club['name'] if label=='england2023' else club['continent']
                    expected=float(prediction[i,col]+.5*prediction[i,1]);y=int(a['eval_outcome'][i]);observed=1. if y==col else .5 if y==1 else 0.
                    groups.setdefault(key,[]).append((expected,observed))
            result=dict(fit_signature=fitted['signature'],scores=scores(prediction,a['eval_outcome'],mask),rows=rows,
                groups={k:dict(matches=len(v),expected=float(np.mean(v,axis=0)[0]),observed=float(np.mean(v,axis=0)[1])) for k,v in sorted(groups.items())})
            row['candidates'][name]=result;tmp=output.with_suffix('.json.tmp');tmp.write_text(json.dumps(report,indent=2)+'\n');tmp.replace(output)
            print(json.dumps(dict(label=label,candidate=name,scores=result['scores'],groups=result['groups'])),flush=True)
    report['status']='completed';output.write_text(json.dumps(report,indent=2)+'\n')

if __name__=='__main__':main()
