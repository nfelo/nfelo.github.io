"""Three-level preconditioned solves. The rating objective and predictive information stay fixed."""
import time
import numpy as np
from scipy import sparse
from scipy.linalg.lapack import dpttrf,dpttrs
from scipy.sparse.linalg import LinearOperator,cg
from regional_solver import SparseFactor
from regional_revision import STEP
from temporal_likelihood import probabilities


def interpolation(labels,dates,knot):
    ids=np.flatnonzero(knot)
    free=np.flatnonzero(~knot)
    left=np.searchsorted(ids,free)-1
    if np.any(labels[ids[left]]!=labels[free]) or np.any(labels[ids[left+1]]!=labels[free]):
        raise ValueError('Interpolation crossed an entity boundary')
    frac=(dates[free]-dates[ids[left]])/(dates[ids[left+1]]-dates[ids[left]])
    R=sparse.coo_matrix((np.r_[np.ones(len(ids)),1.-frac,frac],
                         (np.r_[ids,free,free],np.r_[np.arange(len(ids)),left,left+1])),
                        shape=(len(knot),len(ids))).tocsr()
    return R,ids,free


def bridge(J,free,labels):
    d=J.diagonal()[free]
    e=np.where((np.diff(free)==1)&(labels[free[:-1]]==labels[free[1:]]),J.diagonal(-1)[free[:-1]],0.)
    d,e,status=dpttrf(d,e,overwrite_d=True,overwrite_e=True)
    if status:
        raise ArithmeticError('Bridge is not positive definite')
    return d,e


def smooth(rhs,free,factors):
    values,code=dpttrs(*factors,rhs[free,None],overwrite_b=True)
    if code:
        raise ArithmeticError('Bridge solve failed')
    return values[:,0]


class ThreeLevel:
    def __init__(self,J,model):
        dates,clubs=model.days,model.clubs
        change=np.diff(clubs)!=0
        long_break=(~change)&(np.diff(dates)>270)
        year_change=np.diff(np.floor(dates/365.25))!=0
        mask=np.r_[True,change|year_change|long_break]|np.r_[change|long_break,True]
        local,ids,f0=interpolation(clubs,dates,mask)
        ng=model.dimension-len(clubs)+1
        self.R=sparse.block_diag([local[1:,1:],sparse.eye(ng,format='csr')],format='csr')
        self.Rt=self.R.T.tocsr()
        self.f0=f0-1
        self.br0=bridge(J,self.f0,clubs[1:])
        # All entities use contiguous states. Club paths are anchored in coordinate zero.
        labs=[clubs[ids[1:]]];times=[dates[ids[1:]].astype(float)]
        next_label=int(clubs.max())+1
        for grid in model.grids:
            lengths=grid.last-grid.first+1
            starts=np.r_[0,np.cumsum(lengths[:-1])]
            labs.append(np.repeat(np.arange(len(lengths))+next_label,lengths))
            times.append(STEP*(np.arange(grid.n)-np.repeat(starts-grid.first,lengths)))
            next_label+=len(lengths)
        labs=np.concatenate(labs)
        times=np.concatenate(times)
        # One club knot every four years and one group knot per year on the final grid.
        years=np.floor(times/np.where(labs<=clubs.max(),1461.,365.25))
        changes=np.diff(labs)!=0
        gap=(~changes)&(np.diff(times)>900.)
        keep=np.r_[True,changes|gap|(np.diff(years)!=0)]|np.r_[changes|gap,True]
        self.S,_,self.f1=interpolation(labs,times,keep)
        self.St=self.S.T.tocsr()
        middle=(self.Rt@(J@self.R)).tocsr()
        self.br1=bridge(middle,self.f1,labs)
        small=(self.St@(middle@self.S)).tocsr()
        del middle
        self.low=SparseFactor(small)
        print('Three solver levels',J.shape[0],self.R.shape[1],small.shape[0],self.low.stats,flush=True)
        self.op=LinearOperator(J.shape,matvec=self.apply,dtype=np.float64)
        self.J=J

    def apply(self,rhs):
        middle=self.Rt@rhs
        mid=self.S@self.low.solve(self.St@middle)
        mid[self.f1]+=smooth(middle,self.f1,self.br1)
        out=self.R@mid
        out[self.f0]+=smooth(rhs,self.f0,self.br0)
        return out

    def solve(self,rhs,tol=6.e-8):
        count=[0]
        def note(_):
            count[0]+=1
        u,flag=cg(self.J,rhs,M=self.op,rtol=tol,atol=0.,maxiter=600,callback=note)
        residual=float(np.linalg.norm(self.J@u-rhs)/max(np.linalg.norm(rhs),1.e-30))
        if flag or residual>max(4.*tol,4.e-7):
            raise ArithmeticError(('Full solve',flag,count[0],residual))
        return u,count[0],residual

    def close(self):
        self.low.close()


def observed_information(d,a):
    alpha=.57
    beta=np.log(10.)/400.
    p=1./(1.+10.**np.clip(-d/400.,-12.,12.))
    s=p*(1.-p)
    def h(win):
        u=alpha*s/(1.-alpha+alpha*win)
        return beta**2*(s-(1.-2.*win)*u+u*u)
    v=np.stack((h(p),2.*beta**2*s,h(1.-p)),axis=1)
    return np.sum(a['target']*v,axis=1) if 'target' in a else v[np.arange(len(d)),a['outcome']]


def mean_fit(model,initial,save_mean):
    x=initial.copy()
    factor=None
    hist=[]
    started=time.monotonic()
    for k in range(30):
        loss,grad,fisher=model.likelihood(x)
        obs=model.a['weights']*observed_information(model.X@x+model.a['advantage'],model.a)
        metric=np.maximum(obs,.18*fisher)
        J=model.precision(metric)
        if factor is None:
            factor=ThreeLevel(J,model)
        factor.J=J
        direction,it,res=factor.solve(-grad,tol=7.e-7 if k<2 else 3.e-8)
        maxstep=float(np.max(abs(direction)))
        hist.append(dict(iteration=k,objective=loss,max_step=maxstep,relative_residual=res,cg_iterations=it))
        print('Mean',k,round(loss,8),round(maxstep,7),it,round(time.monotonic()-started,2),flush=True)
        if maxstep<.001:
            factor.J=model.precision(fisher)
            return x,hist,factor
        slope=float(grad@direction)
        if not slope<0:
            raise ArithmeticError('Expected descent')
        scale=1.
        # A handful of ULPs in a million-game sum should not block a converged step.
        slack=1e-10+160.*np.finfo(float).eps*max(1.,abs(loss))
        for attempt in range(36):
            cand=x+scale*direction
            if model.likelihood(cand,False)<=loss+1.e-4*scale*slope+slack:
                break
            scale*=.5
        else:
            raise ArithmeticError('Line search failed')
        x=cand
        save_mean(x,hist,False)
    raise ArithmeticError('Mean solve iteration limit')
