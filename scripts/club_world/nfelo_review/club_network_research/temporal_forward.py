"""Past-only, uncertainty-integrated diffusion diagnostic; not release validation."""
import datetime as dt
import hashlib
import json
from pathlib import Path
import time
import duckdb
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.sparse.linalg import cg
from numpy.polynomial.hermite import hermgauss
from temporal_entry_prior import EntryGraph
from temporal_sparse_probe import fit
from temporal_likelihood import probabilities
from network import sha

ROOT=Path(__file__).resolve().parent
ORIGINS=(1960,1980,2000,2015)
DIFFUSIONS=(60.,120.,185.)


def prepare(year):
    origin=dt.date(year,9,1);start=dt.date(year-5,9,1);end=origin+dt.timedelta(days=28)
    con=duckdb.connect(str(ROOT/'input-cwc-phase-reviewed.duckdb'),read_only=True)
    clubs=con.execute('SELECT club,code,name,country,continent FROM clubs ORDER BY club').fetchall()
    rows=con.execute('''SELECT home,away,day,home_goals,away_goals,kind,neutral,cross_border
        FROM matches WHERE day>=? AND day<? ORDER BY day,match_id''',[start,end]).fetchnumpy()
    con.close()
    config=json.loads((ROOT/'base/grouped-730.json').read_text())
    d=np.asarray(rows['day']).astype('datetime64[D]').astype(np.int32)
    cut=int(np.datetime64(origin).astype(np.int32))
    hc=np.asarray(rows['home'],dtype=np.int32);ac=np.asarray(rows['away'],dtype=np.int32)
    training=d<cut;future=~training
    adjacency=coo_matrix((np.ones(int(training.sum())),(hc[training],ac[training])),shape=(len(clubs),len(clubs))).tocsr()
    ncomp,labels=connected_components(adjacency,directed=False)
    games=np.bincount(labels[hc[training]],minlength=ncomp);chosen=int(np.argmax(games))
    train=training&(labels[hc]==chosen)
    active=np.unique(np.r_[hc[train],ac[train]])
    remap=np.full(len(clubs),-1,dtype=np.int32);remap[active]=np.arange(len(active))
    observed_h=remap[hc]>=0;observed_a=remap[ac]>=0
    evaluate=future&observed_h&observed_a
    th,ta=remap[hc[train]],remap[ac[train]]
    days=d[train];day_min=int(days.min());span=int(days.max()-day_min)+1
    keys=np.unique(np.r_[th.astype(np.int64)*span+days-day_min,ta.astype(np.int64)*span+days-day_min])
    home=np.searchsorted(keys,th.astype(np.int64)*span+days-day_min).astype(np.int32)
    away=np.searchsorted(keys,ta.astype(np.int64)*span+days-day_min).astype(np.int32)
    node_club=(keys//span).astype(np.int32);node_day=(keys%span+day_min).astype(np.int32)
    same=np.diff(node_club)==0;precision=np.zeros(len(keys)-1)
    precision[same]=365./(185.**2*np.diff(node_day)[same])
    kind=np.asarray(rows['kind']);weights=np.array([config['competition_weights'].get(k,1.) for k in kind])
    neutral=np.asarray(rows['neutral'])|(kind=='global')
    advantage=np.where(neutral,0.,np.where(np.asarray(rows['cross_border']),80.,45.))
    hg,ag=np.asarray(rows['home_goals']),np.asarray(rows['away_goals'])
    outcome=np.where(hg>ag,0,np.where(hg<ag,2,1)).astype(np.int8)
    pair,ids=np.unique(np.minimum(th,ta).astype(np.int64)*len(active)+np.maximum(th,ta),return_inverse=True)
    last=np.r_[np.flatnonzero(np.diff(node_club)),len(keys)-1]
    eh=last[remap[hc[evaluate]]];ea=last[remap[ac[evaluate]]]
    continents=np.array([r[4] for r in clubs])
    countries=np.array([r[3] for r in clubs])
    arrays=dict(home=home,away=away,node_club=node_club,node_day=node_day,
        time_precision=precision,weights=weights[train],advantage=advantage[train],outcome=outcome[train],
        pair_id=ids.astype(np.int32),pair_low=(pair//len(active)).astype(np.int32),
        pair_high=(pair%len(active)).astype(np.int32),pair_sign=np.where(th<ta,1.,-1.),
        pair_weight=np.bincount(ids,weights=weights[train]),
        eval_home=eh,eval_away=ea,eval_day=d[evaluate],eval_advantage=advantage[evaluate],
        eval_outcome=outcome[evaluate],
        eval_cross_country=countries[hc[evaluate]]!=countries[ac[evaluate]],
        eval_cross_confederation=continents[hc[evaluate]]!=continents[ac[evaluate]])
    assert int(node_day.max())<cut and np.all(arrays['eval_day']>=cut)
    assert np.all(arrays['eval_day']<int(np.datetime64(end).astype(np.int32)))
    assert np.all(arrays['eval_day']>node_day[eh]) and np.all(arrays['eval_day']>node_day[ea])
    metadata=dict(origin=origin.isoformat(),training_start=start.isoformat(),forecast_end_exclusive=end.isoformat(),
        training_matches_total=int(training.sum()),training_matches_included=int(train.sum()),
        training_matches_omitted_disconnected=int(training.sum()-train.sum()),
        forecast_matches_total=int(future.sum()),forecast_matches_included=int(evaluate.sum()),
        forecast_excluded_one_club=int((future&(observed_h^observed_a)).sum()),
        forecast_excluded_both_clubs=int((future&~observed_h&~observed_a).sum()),
        training_states=len(keys),training_clubs=len(active),
        countries_included=sorted(set(countries[active])),
        training_max_day=int(node_day.max()),forecast_min_day=int(arrays['eval_day'].min()),
        input_sha256=sha(ROOT/'input-cwc-phase-reviewed.duckdb'))
    return arrays,metadata


def precision_noise(graph,curvature,rng):
    eta=graph.transpose(np.sqrt(curvature)*rng.standard_normal(graph.m))
    flow=np.sqrt(graph.time_precision)*rng.standard_normal(graph.n-1)
    eta[1:]+=flow;eta[:-1]-=flow
    eta+=np.sqrt(graph.initial_precision)*graph.initial.T@rng.standard_normal(graph.initial.shape[0])
    return eta


def gaussian_draw(graph,curvature,operator,preconditioner,rng):
    rhs=precision_noise(graph,curvature,rng)[1:];norm=float(np.linalg.norm(rhs))
    count=[0]
    def callback(_):count[0]+=1
    unit,info=cg(operator,rhs/norm,M=preconditioner,rtol=1e-9,atol=0.,maxiter=2500,callback=callback)
    residual=float(np.linalg.norm(operator@unit-rhs/norm))
    if info or residual>2e-8:raise ArithmeticError(f'posterior sample solve {info} {residual}')
    return np.r_[0.,unit*norm],dict(iterations=count[0],relative_residual=residual)


def integrate_future(difference,variance):
    nodes,weights=hermgauss(9)
    values=difference[:,None]+np.sqrt(2.*variance[:,None])*nodes[None,:]
    q=probabilities(values.ravel())[0].reshape(len(difference),len(nodes),3)
    return np.sum(q*weights[None,:,None],axis=1)/np.sqrt(np.pi)


def scores(prediction,outcome,mask=None):
    if mask is None:mask=np.ones(len(outcome),dtype=bool)
    if not np.any(mask):return dict(matches=0,logloss=None,brier=None)
    p=prediction[mask];y=outcome[mask]
    selected=p[np.arange(len(y)),y]
    return dict(matches=len(y),logloss=-float(np.log(np.maximum(selected,1e-12)).mean()),
        brier=float(np.mean(np.sum((p-np.eye(3)[y])**2,axis=1))))


def atomic_npz(path,**data):
    temporary=path.with_suffix('.tmp')
    with temporary.open('wb') as f:np.savez_compressed(f,**data)
    temporary.replace(path)


def run_candidate(a,metadata,sd,identity):
    year=metadata['origin'][:4]
    stem=ROOT/f'results/temporal-forward-{year}-{int(sd)}'
    fit_path=Path(str(stem)+'.fit.npz')
    sample_path=Path(str(stem)+'.samples.npz')
    identity=dict(identity,diffusion_sd=sd,origin=metadata['origin'])
    signature=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
    b=dict(a);b['time_precision']=a['time_precision']*(185./sd)**2
    graph=EntryGraph(b)
    if fit_path.exists():
        with np.load(fit_path,allow_pickle=False) as z:
            state=json.loads(str(z['metadata']))
            if state['signature']!=signature:raise ValueError('forward fit identity mismatch')
            mean=z['mean'].copy()
    else:
        mean,fitted=fit(graph)
        state=dict(signature=signature,identity=identity,fit=fitted,input_metadata=metadata)
        atomic_npz(fit_path,mean=mean,metadata=np.asarray(json.dumps(state)))
        print(json.dumps(dict(stage='forward_fit',origin=metadata['origin'],diffusion_sd=sd,
            iterations=fitted['iterations'],seconds=fitted['seconds'])),flush=True)
    _,_,curvature=graph.likelihood(mean)
    operator=graph.operator(curvature);preconditioner=graph.preconditioner(curvature)
    h=a['eval_home'];away=a['eval_away'];future_day=a['eval_day']
    future_variance=sd**2*(2*future_day-a['node_day'][h]-a['node_day'][away])/365.
    base=mean[h]-mean[away]+a['eval_advantage']
    rng=np.random.default_rng(90421)
    draws=[];checks=[]
    if sample_path.exists():
        with np.load(sample_path,allow_pickle=False) as z:
            saved=json.loads(str(z['metadata']))
            if saved['signature']!=signature:raise ValueError('forward sample identity mismatch')
            draws=list(z['probabilities'].copy());checks=saved['checks']
            rng.bit_generator.state=saved['rng_state']
    start=time.monotonic()
    for i in range(len(draws),64):
        draw,check=gaussian_draw(graph,curvature,operator,preconditioner,rng)
        p=integrate_future(base+draw[h]-draw[away],future_variance)
        draws.append(p);checks.append(check)
        if (i+1)%8==0:
            saved=dict(signature=signature,identity=identity,checks=checks,rng_state=rng.bit_generator.state)
            atomic_npz(sample_path,probabilities=np.asarray(draws),metadata=np.asarray(json.dumps(saved)))
            print(json.dumps(dict(stage='forward_draws',origin=metadata['origin'],diffusion_sd=sd,
                completed=i+1,seconds=time.monotonic()-start)),flush=True)
    samples=np.asarray(draws);prediction=samples.mean(axis=0)
    result=dict(origin=metadata['origin'],diffusion_sd=sd,signature=signature,
        all=scores(prediction,a['eval_outcome']),
        cross_country=scores(prediction,a['eval_outcome'],a['eval_cross_country']),
        cross_confederation=scores(prediction,a['eval_outcome'],a['eval_cross_confederation']),
        sample_count=len(draws),max_solve_residual=max(c['relative_residual'] for c in checks),
        fit_iterations=state['fit']['iterations'])
    Path(str(stem)+'.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(dict(stage='forward_result',**result)),flush=True)
    return result


def aggregate():
    result={};influences={}
    for sd in DIFFUSIONS:
        probabilities_all=[];outcomes=[];international=[];interconf=[]
        for year in ORIGINS:
            with np.load(ROOT/f'results/temporal-forward-{year}.input.npz',allow_pickle=False) as z:
                outcomes.append(z['eval_outcome'].copy());international.append(z['eval_cross_country'].copy())
                interconf.append(z['eval_cross_confederation'].copy())
            with np.load(ROOT/f'results/temporal-forward-{year}-{int(sd)}.samples.npz',allow_pickle=False) as z:
                probabilities_all.append(z['probabilities'].copy())
        samples=np.concatenate(probabilities_all,axis=1)
        y=np.concatenate(outcomes);cross=np.concatenate(international);icc=np.concatenate(interconf)
        p=samples.mean(axis=0);selected=p[np.arange(len(y)),y]
        # First-order Monte Carlo error of the log of the integrated probability.
        # Average in eight paired batches, preserving common random numbers.
        per_draw=-np.mean((samples[:,np.arange(len(y)),y]-selected[None,:])/selected[None,:],axis=1)
        influences[sd]=per_draw.reshape(8,8).mean(axis=1)
        result[str(int(sd))]=dict(all=scores(p,y),cross_country=scores(p,y,cross),
            cross_confederation=scores(p,y,icc),
            eight_draw_batch_logloss=[scores(samples[i:i+8].mean(axis=0),y)['logloss'] for i in range(0,64,8)])
    order=sorted(DIFFUSIONS,key=lambda sd:result[str(int(sd))]['all']['logloss'])
    best,next_best=order[:2]
    margin=result[str(int(next_best))]['all']['logloss']-result[str(int(best))]['all']['logloss']
    paired=influences[next_best]-influences[best]
    mc_se=float(np.std(paired,ddof=1)/np.sqrt(8))
    return dict(candidates=result,best_diffusion_sd=best,next_diffusion_sd=next_best,
        logloss_margin=margin,approx_paired_batch_monte_carlo_se=mc_se,
        diagnostic_winner_resolved=bool(margin>2*mc_se),
        interpretation='Limited past-only diagnostic, Fisher Gaussian integration, not complete release validation.',
        release_approved=False)


def main():
    source_identity=dict(source_sha256=sha(__file__),protocol_sha256=sha(ROOT/'temporal_forward_protocol.md'),
        entry_source_sha256=sha(ROOT/'temporal_entry_prior.py'),
        solver_source_sha256=sha(ROOT/'temporal_graph_solver.py'),
        fit_source_sha256=sha(ROOT/'temporal_sparse_probe.py'),
        likelihood_source_sha256=sha(ROOT/'temporal_likelihood.py'))
    report=dict(identity=source_identity,origins=[],results=[],status='running',release_approved=False)
    summary_path=ROOT/'results/temporal-forward-summary.json'
    for year in ORIGINS:
        data_path=ROOT/f'results/temporal-forward-{year}.input.npz'
        metadata_path=data_path.with_suffix('.json')
        if data_path.exists():
            with np.load(data_path,allow_pickle=False) as z:a={k:z[k].copy() for k in z.files}
            metadata=json.loads(metadata_path.read_text())
            if metadata['builder_source_sha256']!=sha(__file__):raise ValueError('forward input identity mismatch')
        else:
            a,metadata=prepare(year)
            metadata['builder_source_sha256']=sha(__file__)
            atomic_npz(data_path,**a)
            metadata_path.write_text(json.dumps(metadata,indent=2)+'\n')
        identity=dict(source_identity,input_sha256=metadata['input_sha256'],prepared_input_sha256=sha(data_path))
        report['origins'].append(metadata)
        print(json.dumps(dict(stage='forward_origin',**metadata)),flush=True)
        for sd in DIFFUSIONS:
            report['results'].append(run_candidate(a,metadata,sd,identity))
            temporary=summary_path.with_suffix('.json.tmp')
            temporary.write_text(json.dumps(report,indent=2)+'\n');temporary.replace(summary_path)
    report['aggregate']=aggregate();report['status']='completed'
    summary_path.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(dict(stage='forward_complete',aggregate=report['aggregate'])),flush=True)


if __name__=='__main__':main()
