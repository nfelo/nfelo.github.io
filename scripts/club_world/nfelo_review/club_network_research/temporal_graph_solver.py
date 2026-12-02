"""Matrix-free full coupled temporal graph; research, never forecast scoring."""
import argparse
import hashlib
import json
from pathlib import Path
import time
import numpy as np
from scipy.linalg.lapack import dpttrf,dpttrs
from scipy.sparse import coo_matrix,diags
from scipy.sparse.linalg import LinearOperator,cg,splu
from temporal_graph_prototype import probabilities
from network import sha

ROOT=Path(__file__).resolve().parent


class TemporalGraph:
    def __init__(self,arrays):
        self.a=arrays
        for key,value in arrays.items():setattr(self,key,value)
        self.n=len(self.node_club);self.m=len(self.home)
        self.nc=int(self.node_club.max())+1;self.np=len(self.pair_weight)
        self.mean_factor=self.weights*self.pair_sign/self.pair_weight[self.pair_id]
        self.ridge=1./1000.**2
        self.root_match=(self.home==0)|(self.away==0)
        self.root_fraction=np.bincount(self.pair_id[self.root_match],
            weights=self.weights[self.root_match],minlength=self.np)/self.pair_weight
        self.coarse_active=np.flatnonzero(np.bincount(self.node_club[1:],minlength=self.nc))
        assert self.node_club[0]==0

    def differences(self,x):return x[self.home]-x[self.away]

    def transpose(self,v):
        return np.bincount(self.home,weights=v,minlength=self.n)-np.bincount(self.away,weights=v,minlength=self.n)

    def temporal_product(self,x):
        flow=self.time_precision*np.diff(x);result=np.zeros(self.n)
        result[1:]+=flow;result[:-1]-=flow
        return result

    def mean_product(self,difference):
        return np.bincount(self.pair_id,weights=self.mean_factor*difference,minlength=self.np)

    def prior_product(self,x):
        u=self.mean_product(self.differences(x))
        return self.temporal_product(x)+self.transpose(self.ridge*self.mean_factor*u[self.pair_id])

    def likelihood(self,x):
        q,score,fisher=probabilities(self.differences(x)+self.advantage)
        if 'target' in self.a:
            gradient=np.sum(self.target*score,axis=1)
            loss=-float(np.sum(self.weights[:,None]*self.target*np.log(q)))
        else:
            idx=np.arange(self.m)
            gradient=score[idx,self.outcome]
            loss=-float(self.weights@np.log(q[idx,self.outcome]))
        return loss,gradient,self.weights*fisher

    def objective(self,x):
        loss,_,_=self.likelihood(x)
        u=self.mean_product(self.differences(x))
        return loss+.5*float(self.time_precision@np.diff(x)**2)+.5*self.ridge*float(u@u)

    def operator(self,curvature):
        def apply(v):
            x=np.empty(self.n);x[0]=0.;x[1:]=v
            d=self.differences(x);u=self.mean_product(d)
            matched=curvature*d+self.ridge*self.mean_factor*u[self.pair_id]
            return (self.temporal_product(x)+self.transpose(matched))[1:]
        return LinearOperator((self.n-1,self.n-1),matvec=apply,dtype=float)

    def preconditioner(self,curvature):
        # Exact tridiagonal solves inside each club's temporal chain.
        diag=np.bincount(self.home,weights=curvature,minlength=self.n)+np.bincount(self.away,weights=curvature,minlength=self.n)
        diag[:-1]+=self.time_precision;diag[1:]+=self.time_precision
        approximate_prior_diag=self.ridge*self.mean_factor**2
        diag+=np.bincount(self.home,weights=approximate_prior_diag,minlength=self.n)
        diag+=np.bincount(self.away,weights=approximate_prior_diag,minlength=self.n)
        d,e,info=dpttrf(diag[1:].copy(),-self.time_precision[1:].copy(),overwrite_d=1,overwrite_e=1)
        if info:raise ArithmeticError(f'temporal block factor failed {info}')
        # Galerkin coarse operator: one constant shift over each club's states.
        info_pair=np.bincount(self.pair_id,weights=curvature,minlength=self.np)
        root_info=np.bincount(self.pair_id[self.root_match],weights=curvature[self.root_match],minlength=self.np)
        low=1.-self.root_fraction
        dlow=info_pair-root_info+self.ridge*low**2
        dhigh=info_pair+self.ridge
        off=-(info_pair-root_info+self.ridge*low)
        cd=np.bincount(self.pair_low,weights=dlow,minlength=self.nc)+np.bincount(self.pair_high,weights=dhigh,minlength=self.nc)
        if len(self.time_precision):cd[0]+=self.time_precision[0]
        C=(diags(cd)+coo_matrix((np.r_[off,off],
            (np.r_[self.pair_low,self.pair_high],np.r_[self.pair_high,self.pair_low])),shape=(self.nc,self.nc))).tocsr()
        active=self.coarse_active
        lu=splu(C[active][:,active].tocsc())
        def solve(v):
            local,code=dpttrs(d,e,np.asarray(v)[:,None])
            if code:raise ArithmeticError(f'temporal block solve failed {code}')
            total=np.bincount(self.node_club[1:],weights=v,minlength=self.nc)
            coarse=np.zeros(self.nc);coarse[active]=lu.solve(total[active])
            return local[:,0]+coarse[self.node_club[1:]]
        return LinearOperator((self.n-1,self.n-1),matvec=solve,dtype=float)

    def direction(self,x,verbose=False):
        _,g,curvature=self.likelihood(x)
        gradient=self.prior_product(x)-self.transpose(self.weights*g)
        A=self.operator(curvature);M=self.preconditioner(curvature)
        rhs=-gradient[1:];norm=float(np.linalg.norm(rhs));iterations=[0];start=time.monotonic()
        def count(_):
            iterations[0]+=1
            if verbose and iterations[0]%40==0:
                print(json.dumps(dict(stage='cg',iteration=iterations[0],seconds=time.monotonic()-start)),flush=True)
        if norm:
            unit,info=cg(A,rhs/norm,M=M,rtol=1e-9,atol=0.,maxiter=1500,callback=count)
            delta=np.r_[0.,unit*norm]
            residual=float(np.linalg.norm(A@unit-rhs/norm))
        else:delta=np.zeros(self.n);residual=0.;info=0
        if info or residual>2e-8:raise ArithmeticError(f'joint solve failed info={info} residual={residual}')
        return delta,gradient,dict(iterations=iterations[0],relative_residual=residual,seconds=time.monotonic()-start)


def optimise(graph,output,identity,resume=False,max_steps=100):
    output=Path(output);checkpoint=output.with_suffix('.checkpoint.npz');state_path=output.with_suffix('.state.json')
    x=np.zeros(graph.n);history=[]
    signature=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
    if resume and checkpoint.exists():
        with np.load(checkpoint,allow_pickle=False) as z:
            state=json.loads(str(z['metadata']))
            if state['signature']!=signature:raise ValueError('checkpoint identity mismatch')
            x=z['mean'].copy()
            if str(z['signature'])!=signature or int(z['iteration'])!=state['next_iteration']:
                raise ValueError('checkpoint/state pair incomplete')
        history=state['history']
    start=time.monotonic();loss=graph.objective(x)
    for step in range(len(history),max_steps):
        delta,gradient,check=graph.direction(x,verbose=True)
        max_delta=float(np.max(np.abs(delta)))
        if max_delta<.005:
            status='converged';break
        scale=1.;directional=float(gradient@delta)
        for _ in range(35):
            proposal=x+scale*delta;newloss=graph.objective(proposal)
            if newloss<=loss+1e-4*scale*directional+1e-9:break
            scale*=.5
        else:raise ArithmeticError('descent line search failed')
        x=proposal;loss=newloss
        row=dict(iteration=step,objective=loss,max_step=scale*max_delta,scale=scale,**check)
        history.append(row)
        state=dict(signature=signature,identity=identity,next_iteration=len(history),history=history,objective=loss,status='optimising',release_approved=False)
        with checkpoint.with_suffix('.tmp').open('wb') as f:
            np.savez_compressed(f,mean=x,signature=np.asarray(signature),iteration=np.asarray(len(history)),metadata=np.asarray(json.dumps(state)))
        checkpoint.with_suffix('.tmp').replace(checkpoint)
        state_path.with_suffix('.tmp').write_text(json.dumps(state,indent=2)+'\n');state_path.with_suffix('.tmp').replace(state_path)
        print(json.dumps(dict(stage='optimisation',**row,total_seconds=time.monotonic()-start)),flush=True)
    else:status='step_limit'
    # No record tables or forecast scores: those require separate validation.
    first=graph.node_day==graph.node_day.min();constant=1500.-float(x[first].mean())
    result=dict(signature=signature,identity=identity,status=status,objective=loss,
        iterations=len(history),history=history,states=graph.n,matches=graph.m,
        first_date_cohort_constant=constant,
        retrospective=True,forecast_validation_done=False,
        peak_uncertainty_eligibility_done=False,release_approved=False,
        seconds=time.monotonic()-start)
    output.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k not in ('identity','history')}),flush=True)
    return result


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--input',type=Path,required=True)
    ap.add_argument('--output',type=Path,required=True);ap.add_argument('--resume',action='store_true')
    ap.add_argument('--max-steps',type=int,default=100);args=ap.parse_args()
    with np.load(args.input,allow_pickle=False) as z:arrays={k:z[k].copy() for k in z.files}
    metadata=json.loads(args.input.with_suffix('.json').read_text())
    graph=TemporalGraph(arrays)
    identity=dict(input_sha256=metadata['input_sha256'],prepared_arrays_sha256=sha(args.input),
        input_metadata_sha256=sha(args.input.with_suffix('.json')),
        source_sha256=sha(__file__),link_source_sha256=sha(ROOT/'temporal_graph_prototype.py'),
        through=metadata['through'],protocol_sha256=sha(ROOT/'temporal_real_protocol.md'),
        diffusion_sd_per_sqrt_year=185.,pair_mean_difference_prior_sd=1000.)
    optimise(graph,args.output,identity,args.resume,args.max_steps)


if __name__=='__main__':main()
