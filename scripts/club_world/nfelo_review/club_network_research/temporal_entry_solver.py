"""Archive-scale component-entry graph with exact coarse prior coupling."""
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
from scipy.linalg.lapack import dpttrf,dpttrs
from scipy.sparse import coo_matrix,diags
from scipy.sparse.linalg import LinearOperator,splu
from temporal_entry_prior import EntryGraph,from_dense
from temporal_graph_prototype import synthetic_case
from temporal_graph_solver import optimise
from temporal_sparse_probe import fit
from network import sha

ROOT=Path(__file__).resolve().parent


class ScalableEntryGraph(EntryGraph):
    def __init__(self,arrays):
        super().__init__(arrays)
        u=self.initial.tocoo();keep=u.col!=0
        coarse=coo_matrix((u.data[keep],(u.row[keep],self.node_club[u.col[keep]])),
                         shape=(self.initial.shape[0],self.nc)).tocsr()
        self.initial_coarse=(self.initial_precision*coarse.T@coarse).tocsr()
        self.initial_diagonal=self.initial_precision*np.asarray(self.initial.power(2).sum(axis=0)).ravel()

    def career_precision(self,curvature):
        info_pair=np.bincount(self.pair_id,weights=curvature,minlength=self.np)
        root_info=np.bincount(self.pair_id[self.root_match],weights=curvature[self.root_match],minlength=self.np)
        dlow=info_pair-root_info;dhigh=info_pair;off=-(info_pair-root_info)
        diagonal=np.bincount(self.pair_low,weights=dlow,minlength=self.nc)+np.bincount(self.pair_high,weights=dhigh,minlength=self.nc)
        if len(self.time_precision):diagonal[0]+=self.time_precision[0]
        matrix=(diags(diagonal)+coo_matrix((np.r_[off,off],
            (np.r_[self.pair_low,self.pair_high],np.r_[self.pair_high,self.pair_low])),shape=(self.nc,self.nc))).tocsr()
        matrix+=self.initial_coarse
        active=self.coarse_active
        return matrix[active][:,active].tocsc()

    def preconditioner(self,curvature):
        diagonal=np.bincount(self.home,weights=curvature,minlength=self.n)+np.bincount(self.away,weights=curvature,minlength=self.n)
        diagonal[:-1]+=self.time_precision;diagonal[1:]+=self.time_precision
        diagonal+=self.initial_diagonal
        d,e,info=dpttrf(diagonal[1:].copy(),-self.time_precision[1:].copy(),overwrite_d=1,overwrite_e=1)
        if info:raise ArithmeticError(f'entry temporal factor failed {info}')
        lu=splu(self.career_precision(curvature));active=self.coarse_active
        def solve(v):
            local,code=dpttrs(d,e,np.asarray(v)[:,None])
            if code:raise ArithmeticError(f'entry temporal block failed {code}')
            total=np.bincount(self.node_club[1:],weights=v,minlength=self.nc)
            coarse=np.zeros(self.nc);coarse[active]=lu.solve(total[active])
            return local[:,0]+coarse[self.node_club[1:]]
        return LinearOperator((self.n-1,self.n-1),matvec=solve,dtype=float)


def structural_gate(sd):
    specs=[dict(name='equal',entrant=0.),dict(name='weak'),dict(name='strong',entrant=400.),
        dict(name='club',improvement='club'),dict(name='region',improvement='region')]
    rows=[]
    for spec in specs:
        a=from_dense(synthetic_case(**spec));a['time_precision']*= (185./sd)**2
        g=ScalableEntryGraph(a);x,fitted=fit(g)
        week=a['node_day']//28;c=a['node_club'];old=c<16
        n=1 if spec.get('improvement')=='club' else 8
        delta=[]
        for w in (25,103):delta.append(float(x[(c<n)&(week==w)].mean()-x[old&(c>=n)&(week==w)].mean()))
        rows.append(dict(name=spec['name'],
            incumbent_change=float(x[old&(week==103)].mean()-x[old&(week==25)].mean()),
            gap=float(x[old&(week==103)].mean()-x[(~old)&(week==103)].mean()),
            improvement=delta[1]-delta[0],status=fitted['status']))
    by={r['name']:r for r in rows}
    checks=dict(equal_no_shift=abs(by['equal']['incumbent_change'])<1e-6,
        weak_shift_under_one=abs(by['weak']['incumbent_change'])<1.,
        strong_shift_under_one=abs(by['strong']['incumbent_change'])<1.,
        mirrored=abs(by['weak']['incumbent_change']+by['strong']['incumbent_change'])<1e-5,
        gap_within_five=abs(by['weak']['gap']-400.)<5.,
        club_improvement_within_ten=abs(by['club']['improvement']-200.)<10.,
        region_improvement_within_ten=abs(by['region']['improvement']-200.)<10.)
    result=dict(diffusion_sd=sd,cases=rows,checks=checks,passed=all(checks.values()))
    (ROOT/'results/temporal-entry-selected-structural.json').write_text(json.dumps(result,indent=2)+'\n')
    if not result['passed']:raise ValueError('selected diffusion failed structural gates')
    return result


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--resume',action='store_true')
    args=ap.parse_args()
    forward=json.loads((ROOT/'results/temporal-forward-summary.json').read_text())
    if forward['status']!='completed' or not forward['aggregate']['diagnostic_winner_resolved']:
        raise ValueError('forecast winner is not resolved')
    sd=forward['aggregate']['best_diffusion_sd']
    for origin in forward['origins']:
        rows={r['diffusion_sd']:r for r in forward['results'] if r['origin']==origin['origin']}
        if rows[sd]['all']['logloss']-rows[185.]['all']['logloss']>.005:
            raise ValueError('origin regression exceeds follow-on gate')
    structural_gate(sd)
    with np.load(ROOT/'results/temporal-input-full.npz',allow_pickle=False) as z:a={k:z[k].copy() for k in z.files}
    a['time_precision']*= (185./sd)**2
    graph=ScalableEntryGraph(a)
    metadata=json.loads((ROOT/'results/temporal-input-full.json').read_text())
    identity=dict(input_sha256=metadata['input_sha256'],prepared_arrays_sha256=sha(ROOT/'results/temporal-input-full.npz'),
        source_sha256=sha(__file__),entry_source_sha256=sha(ROOT/'temporal_entry_prior.py'),
        solver_source_sha256=sha(ROOT/'temporal_graph_solver.py'),
        likelihood_source_sha256=sha(ROOT/'temporal_likelihood.py'),
        protocol_sha256=sha(ROOT/'temporal_entry_full_protocol.md'),
        forward_result_sha256=sha(ROOT/'results/temporal-forward-summary.json'),
        diffusion_sd_per_sqrt_year=sd,initial_pair_difference_prior_sd=1000.)
    output=ROOT/f'results/temporal-entry-full-{int(sd)}.json'
    checkpoint=output.with_suffix('.checkpoint.npz')
    if not checkpoint.exists():
        with np.load(ROOT/'results/temporal-fit-full.checkpoint.npz',allow_pickle=False) as z:x=z['mean'].copy()
        signature=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
        state=dict(signature=signature,identity=identity,next_iteration=0,history=[],
            objective=graph.objective(x),status='initialised_from_previous_fit_only',release_approved=False)
        temporary=checkpoint.with_suffix('.tmp')
        with temporary.open('wb') as f:np.savez_compressed(f,mean=x,signature=np.asarray(signature),iteration=np.asarray(0),metadata=np.asarray(json.dumps(state)))
        temporary.replace(checkpoint)
    print(json.dumps(dict(stage='entry_full_start',diffusion_sd=sd,states=graph.n,matches=graph.m,
        initialised_translations=graph.initialised_translations)),flush=True)
    optimise(graph,output,identity,resume=True)


if __name__=='__main__':main()
