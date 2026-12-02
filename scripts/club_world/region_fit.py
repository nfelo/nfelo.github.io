"""Fit six additive confederation offsets to earlier, out-of-sample regulation forecasts."""
from functools import lru_cache
import numpy as np
from numpy.polynomial.hermite import hermgauss
from scipy.optimize import minimize
from scipy.special import expit

REGIONS=("Africa","Asia","Europe","North America","Oceania","South America")
INDEX={r:i for i,r in enumerate(REGIONS)}
SCALE=np.log(10.)/400.
PRIOR=100.
HALF_LIFE=8.


@lru_cache(maxsize=4)
def quadrature(n=32):
    x,w=hermgauss(n)
    return np.sqrt(2.)*x,w/np.sqrt(np.pi)


def probabilities(mean,variance,n=32,derivatives=False):
    mean=np.atleast_1d(np.asarray(mean,dtype=float))
    variance=np.broadcast_to(np.asarray(variance,dtype=float),mean.shape)
    if np.any(variance < -1e-6) or not np.isfinite(mean).all() or not np.isfinite(variance).all():
        raise ValueError("Invalid matchup contrast")
    nodes,weights=quadrature(n)
    p=expit(SCALE*(mean[:,None]+np.sqrt(np.maximum(variance,0.))[:,None]*nodes))
    a=1.-p
    q=np.stack((p*(1.-.57*a),1.14*p*a,a*(1.-.57*p)),axis=2)
    probs=np.einsum('nqi,q->ni',q,weights)
    if not derivatives:return probs
    first=SCALE*p*a
    dq=np.stack((first*(.43+1.14*p),1.14*first*(1.-2.*p),-first*(.43+1.14*a)),axis=2)
    return probs,np.einsum('nqi,q->ni',dq,weights)


def region_design(home,away):
    a=np.zeros((len(home),len(REGIONS)))
    ix=np.arange(len(a));a[ix,[INDEX[r] for r in home]]+=1.;a[ix,[INDEX[r] for r in away]]-=1.
    return a


def estimate(rows,origin):
    before=[r for r in rows if r['day'] < origin]
    if not before:return np.zeros(6),np.eye(6)*PRIOR**2,0
    if any(r['origin']>r['day'] for r in before):raise ValueError("Training forecast made after match date")
    A=region_design([r['home_region'] for r in before],[r['away_region'] for r in before])
    m=np.asarray([r['mean'] for r in before]);v=np.asarray([r['variance'] for r in before])
    y=np.array([r['outcome'] for r in before],dtype=int);i=np.arange(len(y))
    dt=(np.datetime64(origin)-np.array([r['day'] for r in before],dtype='datetime64[D]')).astype(int)
    weight=2.**(-dt/(365.2425*HALF_LIFE))
    def objective(z):
        probs,deriv=probabilities(m+PRIOR*(A@z),v,derivatives=True)
        p=np.maximum(probs[i,y],1e-16)
        loss=float(-np.log(p)@weight+.5*z@z)
        gradient=z-PRIOR*A.T@(weight*deriv[i,y]/p)
        return loss,gradient
    fit=minimize(objective,np.zeros(len(REGIONS)),method='BFGS',jac=True,options={'gtol':4e-7,'maxiter':100})
    if not np.isfinite(fit.fun) or np.max(np.abs(fit.jac))>2e-5:
        raise ArithmeticError('Regional calibration did not converge')
    offset=PRIOR*fit.x
    p,d=probabilities(m+A@offset,v,derivatives=True)
    info=np.sum(d*d/np.maximum(p,1e-16),axis=1)
    cov=np.linalg.inv(np.eye(len(REGIONS))/PRIOR**2+A.T@((weight*info)[:,None]*A))
    return offset,cov,len(before)


def change(home,away,offset,cov):
    A=region_design(home,away)
    return A@offset,np.einsum("ij,jk,ik->i",A,cov,A)
