"""One evolving adjustment per domestic system, conditional on earlier NFElo forecasts."""
from datetime import date
import numpy as np
from scipy.linalg import solve
from region_fit import probabilities

def ordinal(s):
    return date.fromisoformat(str(s)).toordinal()

def edges(h,a):
    i,inv=np.unique(np.r_[h,a],return_inverse=True)
    b=np.zeros((len(h),len(i)))
    j=np.arange(len(h))
    b[j,inv[:len(h)]]+=1.
    b[j,inv[len(h):]]-=1.
    return i,b

class Calibration:
    def __init__(self,names,scale,half,asof):
        self.names=list(names)
        self.index={k:j for j,k in enumerate(names)}
        if not (len(self.names)==len(self.index) and 0<=scale<=200 and .25<=half<=40):
            raise ValueError('Bad league state configuration')
        self.scale=float(scale)
        self.half=float(half)
        self.day=str(asof)
        self.mean=np.zeros(len(names))
        self.cov=np.eye(len(names))*self.scale**2
    def add(self,names):
        extra=sorted(set(names).difference(self.index))
        if not extra:return
        n=len(self.names)
        for k in extra:
            self.index[k]=len(self.names)
            self.names.append(k)
        self.mean=np.r_[self.mean,np.zeros(len(extra))]
        p=np.eye(len(self.names))*self.scale**2
        p[:n,:n]=self.cov
        self.cov=p
    def advance(self,until):
        days=ordinal(until)-ordinal(self.day)
        if days<0:raise ValueError('Forecast date moved backwards')
        if days:
            f=2.**(-days/(self.half*365.2425))
            self.mean*=f
            self.cov*=f*f
            self.cov.flat[::len(self.names)+1]+=self.scale**2*(1.-f*f)
            self.day=str(until)
    def contrast(self,h,a):
        h=np.atleast_1d(h);a=np.atleast_1d(a)
        v=self.cov[h,h]+self.cov[a,a]-2*self.cov[h,a]
        if v.min(initial=0)<-1.e-6:raise ArithmeticError('Invalid joint uncertainty')
        return self.mean[h]-self.mean[a],np.maximum(0.,v)
    def forecast(self,h,a,m,v):
        dm,dv=self.contrast(h,a)
        return probabilities(m+dm,v+dv),dm,dv
    def score_step(self,i,b,m,v,y):
        """One simultaneous, order-independent Fisher step conditional on earlier forecasts.
        The Woodbury update retains all cross-covariances with inactive leagues.
        """
        if self.scale==0 or len(y)==0:return
        p,der=probabilities(m+b@self.mean[i],v,derivatives=True)
        s=der/np.maximum(p,1.e-16)
        g=b.T@s[np.arange(len(y)),y]
        info=np.sum(der*s,axis=1)
        w=b.T@(info[:,None]*b)
        a=self.cov[:,i]
        t=solve(np.eye(len(i))+w@a[i],np.column_stack([g,w]),assume_a='gen',check_finite=False)
        self.mean+=a@t[:,0]
        self.cov-=(a@t[:,1:])@a.T
        self.cov=(self.cov+self.cov.T)*.5
    def assimilate(self,records,until):
        if any(not (r['origin']<=r['day']<until and self.day<=r['day'] and r['y'] in (0,1,2)
                    and r['hl']!=r['al']) for r in records):
            raise ValueError('Late, same-league or unobserved evidence')
        self.advance(until)
        if not records:return
        self.add(k for r in records for k in (r['hl'],r['al']))
        h=np.array([self.index[r['hl']] for r in records])
        a=np.array([self.index[r['al']] for r in records])
        m,v,y=[np.array([r[k] for r in records]) for k in ('mean','variance','y')]
        self.score_step(*edges(h,a),m,v,y)
    def validate(self):
        n=len(self.names)
        if self.mean.shape!=(n,) or self.cov.shape!=(n,n) or not np.isfinite(self.mean).all() or not np.isfinite(self.cov).all():
            raise ValueError('Invalid state shape or values')
        if not np.allclose(self.cov,self.cov.T,atol=1.e-8,rtol=0) or np.linalg.eigvalsh(self.cov).min(initial=0)<-1.e-6:
            raise ValueError('Invalid covariance')
        ordinal(self.day)
    def packed(self):
        self.validate()
        return dict(version=1,day=self.day,names=self.names,scale=self.scale,half=self.half,
                    mean=self.mean.tolist(),covariance=self.cov.tolist())
    @classmethod
    def load(cls,packet):
        if packet['version']!=1:raise ValueError('Unrecognised snapshot')
        state=cls(packet['names'],packet['scale'],packet['half'],packet['day'])
        state.mean=np.array(packet['mean'],dtype=float)
        state.cov=np.array(packet['covariance'],dtype=float)
        state.validate()
        return state
