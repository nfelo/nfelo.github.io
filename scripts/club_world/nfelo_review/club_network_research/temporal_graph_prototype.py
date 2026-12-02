"""Joint retrospective temporal comparison graph: structural prototype only."""
from itertools import combinations
import json
from pathlib import Path
import time
import numpy as np
from scipy.sparse import bmat, coo_matrix, csr_matrix, diags
from scipy.sparse.csgraph import connected_components
from scipy.sparse.linalg import spsolve
from network import outcome_likelihood, sha

ROOT=Path(__file__).resolve().parent
DIFFUSION_SD=185.
PAIR_PRIOR_SD=1000.


def probabilities(d,alpha=.57):
    """Vectorized existing W/D/L link within its unclipped numerical range."""
    if np.max(np.abs(d),initial=0.)>=4700.:
        values=[outcome_likelihood(x,alpha/2) for x in d]
        return tuple(np.asarray([r[k] for r in values]) for k in range(3))
    odds=10.**(-d/400.);p=1./(1.+odds);a=odds/(1.+odds)
    q=np.stack([p*(1-alpha+alpha*p),2*alpha*p*a,
                a*(1-alpha+alpha*a)],axis=1)
    beta=np.log(10.)/400.
    score=np.stack([beta*a*(1-alpha+2*alpha*p)/(1-alpha+alpha*p),
                    beta*(a-p),-beta*p*(1-alpha+2*alpha*a)/(1-alpha+alpha*a)],axis=1)
    fisher=np.sum(q*score*score,axis=1)
    return q,score,fisher


def incidence(edges,n):
    if not edges:return csr_matrix((0,n))
    e=np.asarray(edges,dtype=int)
    return coo_matrix((np.tile([1.,-1.],len(e)),
        (np.repeat(np.arange(len(e)),2),e.ravel())),shape=(len(e),n)).tocsr()


def synthetic_case(name,entrant=-400.,entry_round=26,isolated=False,
                   improvement=None,rounds=104):
    nodes=[];node_lookup={};matches=[];true_probs=[];weights=[]
    temporal=[];temporal_precision=[];pair_edges=[];seen_pairs=set();last={}
    config=json.loads((ROOT/'base/grouped-730.json').read_text())
    for step in range(rounds):
        active=range(32 if step>=entry_round else 16)
        truth=np.r_[np.zeros(16),np.full(16,entrant)]
        if improvement and step>=65:
            truth[:(1 if improvement=='club' else 8)]+=200.
        for club in active:
            i=len(nodes);nodes.append((step,club));node_lookup[step,club]=i
            if club in last:
                prior_step,prior_i=last[club]
                temporal.append((i,prior_i))
                temporal_precision.append(365./(DIFFUSION_SD**2*(step-prior_step)*28))
            last[club]=(step,i)
        for home,away in combinations(active,2):
            if isolated and home<16<=away:continue
            edge=(node_lookup[step,home],node_lookup[step,away])
            matches.append(edge)
            true_probs.append(outcome_likelihood(truth[home]-truth[away])[0])
            kind='league' if home//4==away//4 else 'continental' if home//8==away//8 else 'global'
            weights.append(config['competition_weights'][kind])
            if (home,away) not in seen_pairs:
                pair_edges.append(edge);seen_pairs.add((home,away))
    n=len(nodes);X=incidence(matches,n);T=incidence(temporal,n);B=incidence(pair_edges,n)
    prior=(T.T@diags(temporal_precision)@T+B.T@B/(PAIR_PRIOR_SD**2)).tocsr()
    all_edges=matches+temporal
    edge_array=np.asarray(all_edges,dtype=int)
    graph=coo_matrix((np.ones(len(all_edges)),(edge_array[:,0],edge_array[:,1])),shape=(n,n))
    n_components,labels=connected_components(graph,directed=False)
    first_cohort=[node_lookup[0,c] for c in range(32 if entry_round==0 else 16)]
    return dict(name=name,nodes=nodes,lookup=node_lookup,X=X,prior=prior,
        qtrue=np.asarray(true_probs),weights=np.asarray(weights),
        n_components=int(n_components),first_cohort=first_cohort,
        entrant=entrant,entry_round=entry_round,improvement=improvement)


def fit(problem):
    if problem['n_components']!=1:
        return dict(status='cross_component_order_unidentified',
                    components=problem['n_components'])
    X=problem['X'];P=problem['prior'];target=problem['qtrue'];w=problem['weights']
    n=X.shape[1];a=np.zeros(n);a[problem['first_cohort']]=1./len(problem['first_cohort'])
    ac=csr_matrix(a[:,None]);theta=np.zeros(n);trace=[];start=time.monotonic()
    def objective(values):
        q=probabilities(X@values)[0]
        return .5*float(values@(P@values))-float(np.sum(w[:,None]*target*np.log(q)))
    loss=objective(theta);max_linear_residual=0.
    for iteration in range(80):
        q,s,f=probabilities(X@theta)
        gradient=np.asarray(P@theta-X.T@(w*np.sum(target*s,axis=1)))
        J=(P+X.T@diags(w*f)@X).tocsc()
        K=bmat([[J,ac],[ac.T,None]],format='csc')
        rhs=np.r_[-gradient,-float(a@theta)]
        solution=spsolve(K,rhs);delta=solution[:-1]
        residual=float(np.linalg.norm(K@solution-rhs)/max(np.linalg.norm(rhs),1e-16))
        max_linear_residual=max(max_linear_residual,residual)
        if residual>1e-7:raise ArithmeticError(f'full joint solve residual {residual}')
        directional=float(gradient@delta)
        if float(np.max(np.abs(delta)))<1e-5:
            break
        scale=1.
        for attempt in range(35):
            proposal=theta+scale*delta;newloss=objective(proposal)
            if newloss<=loss+1e-4*scale*directional+1e-10:
                break
            scale*=.5
        else:raise ArithmeticError('descent line search failed')
        theta=proposal;trace.append(dict(iteration=iteration,loss=newloss,
            max_step=float(np.max(np.abs(scale*delta))),scale=scale))
        loss=newloss
    else:raise ArithmeticError('joint fit did not converge')
    assert abs(float(a@theta))<1e-7
    lookup=problem['lookup'];trajectory=[]
    for step in range(104):
        old=[theta[lookup[step,c]] for c in range(16)]
        new=[theta[lookup[step,c]] for c in range(16,32) if (step,c) in lookup]
        improved=1 if problem['improvement']=='club' else 8
        trajectory.append(dict(round=step,incumbent_rating=1500.+float(np.mean(old)),
            entrant_rating=1500.+float(np.mean(new)) if new else None,
            improved_vs_other_incumbents=float(np.mean(old[:improved])-np.mean(old[improved:]))))
    # Conditional-on-origin Gaussian/Fisher uncertainty of a genuine contrast.
    # This is a full coupled solve; it is not an exact posterior or exact Hessian.
    test=np.zeros(n);test[lookup[103,0]]=1.;test[lookup[103,8]]=-1.
    covariance_solution=spsolve(K,np.r_[test,0.])[:-1]
    variance=float(test@covariance_solution)
    assert variance>0.
    return dict(status='fitted',nodes=n,matches=int(X.shape[0]),
        iterations=len(trace),seconds=time.monotonic()-start,
        objective=loss,gauge_error=abs(float(a@theta)),
        max_linear_residual=max_linear_residual,
        incumbent_change=trajectory[-1]['incumbent_rating']-trajectory[25]['incumbent_rating'],
        relative_change=trajectory[-1]['improved_vs_other_incumbents']-
                        trajectory[25]['improved_vs_other_incumbents'],
        final_pair_contrast_sd_fisher=float(np.sqrt(variance)),
        uncertainty_note='Full joint inverse Fisher/penalty curvature conditional on one constant origin; not exact Bayesian posterior uncertainty.',
        trajectory=trajectory,optimisation=trace)


def main():
    # Ensure vectorisation agrees with the unmodified scalar implementation.
    d=np.array([-1200.,-400.,-1.,0.,1.,400.,1200.])
    vector=probabilities(d)
    for i,value in enumerate(d):
        scalar=outcome_likelihood(value)
        for k in range(3):np.testing.assert_allclose(vector[k][i],scalar[k],rtol=1e-13,atol=1e-16)
    cases=[dict(name='equal_entrants',entrant=0.),dict(name='weak_connected_late'),
        dict(name='strong_connected_late',entrant=400.),
        dict(name='weak_connected_early',entry_round=0),
        dict(name='genuine_club_improvement',improvement='club'),
        dict(name='genuine_region_improvement',improvement='region'),
        dict(name='weak_isolated',isolated=True)]
    result=dict(protocol_sha256=sha(ROOT/'temporal_graph_protocol.md'),
        source_sha256=sha(__file__),diffusion_sd_per_sqrt_year=DIFFUSION_SD,
        pair_difference_prior_sd=PAIR_PRIOR_SD,retrospective=True,
        forecast_validation_done=False,release_approved=False,cases=[])
    for spec in cases:
        fitted=dict(spec,**fit(synthetic_case(**spec)))
        result['cases'].append(fitted)
        (ROOT/'results/temporal-graph-prototype.json').write_text(json.dumps(result,indent=2)+'\n')
        print(json.dumps({k:v for k,v in fitted.items() if k not in ('trajectory','optimisation')}),flush=True)
    by={r['name']:r for r in result['cases']}
    # Success criteria concern the mechanism, not desired real-world ranks.
    result['structural_checks']=dict(
        equal_entrants_no_shift=abs(by['equal_entrants']['incumbent_change'])<1e-6,
        weak_coverage_shift_under_one_point=abs(by['weak_connected_late']['incumbent_change'])<1.,
        strong_coverage_shift_under_one_point=abs(by['strong_connected_late']['incumbent_change'])<1.,
        mirrored_entrant_symmetry=abs(by['weak_connected_late']['incumbent_change']+by['strong_connected_late']['incumbent_change'])<1e-5,
        genuine_club_relative_change_retained=by['genuine_club_improvement']['relative_change']>150.,
        genuine_region_relative_change_retained=by['genuine_region_improvement']['relative_change']>150.,
        disconnected_graph_not_globally_ranked=by['weak_isolated']['status']=='cross_component_order_unidentified')
    result['status']='structural_prototype_passed' if all(result['structural_checks'].values()) else 'structural_prototype_failed'
    (ROOT/'results/temporal-graph-prototype.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(dict(status=result['status'],checks=result['structural_checks'])),flush=True)


if __name__=='__main__':main()
