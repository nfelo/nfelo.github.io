"""Shared regional calibration on retained past-only prefixes; no rank tuning."""
import hashlib,json,multiprocessing as mp,time
from pathlib import Path
import duckdb
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from temporal_shared_region import SharedRegionGraph
from temporal_graph_solver import optimise
from temporal_forward import atomic_npz,integrate_future,scores
from network import sha

ROOT=Path(__file__).resolve().parent
WORK=None
YEARS=(1960,1980,2000,2015)
SD=(30.,60.,120.)


def mapping(a,metadata):
    con=duckdb.connect(str(ROOT/'input-cwc-phase-reviewed.duckdb'),read_only=True)
    clubs=con.execute('SELECT club,code,name,country,continent FROM clubs ORDER BY club').fetchall()
    rows=con.execute('SELECT home,away,day FROM matches WHERE day>=? AND day<? ORDER BY day,match_id',
        [metadata['training_start'],metadata['origin']]).fetchnumpy();con.close()
    h=np.asarray(rows['home']);away=np.asarray(rows['away'])
    adjacency=coo_matrix((np.ones(len(h)),(h,away)),shape=(len(clubs),len(clubs))).tocsr()
    n,labels=connected_components(adjacency,directed=False)
    chosen=int(np.argmax(np.bincount(labels[h],minlength=n)));keep=labels[h]==chosen
    active=np.unique(np.r_[h[keep],away[keep]])
    remap=np.full(len(clubs),-1);remap[active]=np.arange(len(active))
    np.testing.assert_array_equal(a['node_club'][a['home']],remap[h[keep]])
    np.testing.assert_array_equal(a['node_club'][a['away']],remap[away[keep]])
    days=np.asarray(rows['day']).astype('datetime64[D]').astype(np.int32)
    np.testing.assert_array_equal(a['node_day'][a['home']],days[keep])
    countries=np.unique([clubs[i][3] for i in active],return_inverse=True)[1]
    region_names,regions=np.unique([clubs[i][4] for i in active],return_inverse=True)
    return countries,regions,region_names.tolist()


def setup_prediction(graph,a,mean):
    h=a['eval_home'];away=a['eval_away'];days=a['eval_day']
    rh=graph.regions[graph.node_club[h]];ra=graph.regions[graph.node_club[away]]
    transport=(graph.basis(rh,days)-graph.basis(ra,days)-graph.phi[h]+graph.phi[away]).tocsr()
    transport.eliminate_zeros()
    base=mean[h]-mean[away]+transport@graph.profile_gamma(mean)+a['eval_advantage']
    future=60.**2*(2*days-a['node_day'][h]-a['node_day'][away])/365.
    return h,away,transport,base,future


def sample(index):
    graph,curvature,operator,preconditioner,h,a,transport,base,future=WORK
    rng=np.random.default_rng(np.random.SeedSequence([90421,int(index)]))
    theta,gamma,check=graph.gaussian_draw(curvature,operator,preconditioner,rng)
    return index,integrate_future(base+theta[h]-theta[a]+transport@gamma,future),check


def candidate(a,metadata,countries,regions,regional_sd,identity,prefix):
    global WORK
    identity=dict(identity,regional_sd=regional_sd,local_sd=60.,origin=metadata['origin'])
    signature=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
    stem=ROOT/f'results/{prefix}-{int(regional_sd)}'
    result_path=stem.with_suffix('.json');fit_path=stem.with_suffix('.fit.json');sample_path=stem.with_suffix('.samples.npz')
    if result_path.exists():
        result=json.loads(result_path.read_text())
        if result['signature']!=signature:raise ValueError('shared result mismatch')
        return result
    b=dict(a);b['time_precision']=a['time_precision']*(185./60.)**2
    # Future dates extend the latent grid only; likelihood still uses training
    # home/away/outcomes, and the past prior is invariant to these extra knots.
    g=SharedRegionGraph(b,regions,regional_sd,end_day=int(a['eval_day'].max())+1,countries=countries)
    if not fit_path.exists():optimise(g,fit_path,identity,resume=True)
    fitted=json.loads(fit_path.read_text())
    if fitted['signature']!=signature or fitted['status']!='converged':raise ValueError('shared fit mismatch')
    with np.load(fit_path.with_suffix('.checkpoint.npz')) as z:mean=z['mean'].copy()
    _,_,curvature=g.likelihood(mean);operator=g.operator(curvature);preconditioner=g.preconditioner(curvature)
    h,away,transport,base,future=setup_prediction(g,a,mean)
    WORK=g,curvature,operator,preconditioner,h,away,transport,base,future
    draws={};checks={}
    if sample_path.exists():
        with np.load(sample_path) as z:
            saved=json.loads(str(z['metadata']))
            if saved['signature']!=signature:raise ValueError('shared sample mismatch')
            draws={int(i):p for i,p in zip(z['indices'],z['probabilities'])}
            checks={int(i):v for i,v in saved['checks'].items()}
    start=time.monotonic()
    with mp.get_context('fork').Pool(4) as pool:
        for i,p,check in pool.imap_unordered(sample,[i for i in range(64) if i not in draws]):
            draws[i]=p;checks[i]=check
            if len(draws)%8==0:
                indices=sorted(draws)
                atomic_npz(sample_path,indices=np.asarray(indices),probabilities=np.asarray([draws[i] for i in indices]),
                    metadata=np.asarray(json.dumps(dict(signature=signature,identity=identity,checks=checks))))
                print(json.dumps(dict(stage='shared_draws',prefix=prefix,regional_sd=regional_sd,
                    complete=len(draws),seconds=time.monotonic()-start)),flush=True)
    prediction=np.asarray([draws[i] for i in range(64)]).mean(axis=0)
    result=dict(signature=signature,origin=metadata['origin'],regional_sd=regional_sd,
        all=scores(prediction,a['eval_outcome']),cross_country=scores(prediction,a['eval_outcome'],a['eval_cross_country']),
        cross_confederation=scores(prediction,a['eval_outcome'],a['eval_cross_confederation']),
        draws=64,max_relative_residual=max(x['relative_residual'] for x in checks.values()),release_approved=False)
    result_path.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(dict(stage='shared_candidate_complete',**result)),flush=True)
    return result


def aggregate():
    results={};influence={}
    for sd in SD:
        all_samples=[];ys=[];cross=[];inter=[]
        for year in YEARS:
            with np.load(ROOT/f'results/temporal-forward-{year}.input.npz') as z:
                ys.append(z['eval_outcome'].copy());cross.append(z['eval_cross_country'].copy());inter.append(z['eval_cross_confederation'].copy())
            with np.load(ROOT/f'results/shared-forward-{year}-{int(sd)}.samples.npz') as z:
                assert np.array_equal(z['indices'],np.arange(64));all_samples.append(z['probabilities'].copy())
        samples=np.concatenate(all_samples,axis=1);y=np.concatenate(ys);p=samples.mean(axis=0)
        selected=p[np.arange(len(y)),y]
        per_draw=-np.mean((samples[:,np.arange(len(y)),y]-selected)/selected,axis=1)
        influence[sd]=per_draw.reshape(8,8).mean(axis=1)
        results[str(int(sd))]=dict(all=scores(p,y),cross_country=scores(p,y,np.concatenate(cross)),
                                 cross_confederation=scores(p,y,np.concatenate(inter)))
    order=sorted(SD,key=lambda sd:results[str(int(sd))]['all']['logloss']);best=order[0]
    comparisons={}
    for sd in SD:
        gap=results[str(int(sd))]['all']['logloss']-results[str(int(best))]['all']['logloss']
        se=float(np.sqrt(np.var(influence[best],ddof=1)/8+np.var(influence[sd],ddof=1)/8)) if sd!=best else 0.
        comparisons[str(int(sd))]=dict(gap_from_best=gap,conservative_integration_mcse=se,within_two_mcse=gap<=2*se)
    selected=min(sd for sd in SD if comparisons[str(int(sd))]['within_two_mcse'])
    baseline=json.loads((ROOT/'results/temporal-forward-summary.json').read_text())['aggregate']['candidates']['60']
    gates={}
    for year in YEARS:
        old=json.loads((ROOT/f'results/temporal-forward-{year}-60.json').read_text())
        new=json.loads((ROOT/f'results/shared-forward-{year}-{int(selected)}.json').read_text())
        gates[str(year)]=new['all']['logloss']-old['all']['logloss']<=.005
    gates['pooled_cross_country']=results[str(int(selected))]['cross_country']['logloss']-baseline['cross_country']['logloss']<=.005
    return dict(candidates=results,zero_shared_benchmark=baseline,best_sd=best,selected_sd=selected,
                candidate_comparisons=comparisons,gates=gates,follow_on_allowed=all(gates.values()),release_approved=False)


def main():
    identity=dict(source_sha256=sha(__file__),model_sha256=sha(ROOT/'temporal_shared_region.py'),
        protocol_sha256=sha(ROOT/'temporal_shared_calibration_protocol.md'),
        numerical_base_sha256=sha(ROOT/'temporal_country_preconditioner.py'),
        entry_sha256=sha(ROOT/'temporal_entry_prior.py'),solver_sha256=sha(ROOT/'temporal_graph_solver.py'),
        sampling_base_sha256=sha(ROOT/'temporal_forward.py'))
    report=dict(identity=identity,results=[],status='running',release_approved=False)
    output=ROOT/'results/temporal-shared-forward-summary.json'
    for year in YEARS:
        path=ROOT/f'results/temporal-forward-{year}.input.npz'
        with np.load(path) as z:a={k:z[k].copy() for k in z.files}
        metadata=json.loads(path.with_suffix('.json').read_text())
        countries,regions,region_names=mapping(a,metadata)
        current=dict(identity,prepared_sha256=sha(path),input_sha256=metadata['input_sha256'])
        for sd in SD:
            report['results'].append(candidate(a,metadata,countries,regions,sd,current,f'shared-forward-{year}'))
            temp=output.with_suffix('.json.tmp');temp.write_text(json.dumps(report,indent=2)+'\n');temp.replace(output)
    report['aggregate']=aggregate();report['status']='completed'
    output.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(dict(stage='shared_calibration_complete',aggregate=report['aggregate'])),flush=True)


if __name__=='__main__':main()
