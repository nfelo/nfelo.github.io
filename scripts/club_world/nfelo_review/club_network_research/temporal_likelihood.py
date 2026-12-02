"""Boundary-safe vector likelihood for subsequent temporal-model development.

The completed/progressing frozen experiment uses its recorded prototype
source. This module corrects that prototype's fast-path range without changing
its archived source or checkpoint identity. Full-fit diagnostics certify the
frozen experiment stayed entirely below the affected extreme range.
"""
import numpy as np
from network import outcome_likelihood


def probabilities(d,alpha=.57):
    d=np.asarray(d,dtype=float)
    if d.ndim!=1:raise ValueError('one-dimensional rating differences required')
    if not 0.<alpha<1. or not np.all(np.isfinite(d)):
        raise ValueError('finite differences and 0 < alpha < 1 required')
    # The probability floor can activate before the exponent clipping.
    # Using each raw probability to choose the scalar path handles arbitrary
    # supported draw peaks, including peaks arbitrarily close to one half.
    exponent=np.clip(-d/400.,-12.,12.)
    odds=10.**exponent;p=1./(1.+odds);a=odds/(1.+odds)
    q=np.stack([p*(1-alpha+alpha*p),2*alpha*p*a,a*(1-alpha+alpha*a)],axis=1)
    beta=np.log(10.)/400.
    score=np.stack([beta*a*(1-alpha+2*alpha*p)/(1-alpha+alpha*p),
        beta*(a-p),-beta*p*(1-alpha+2*alpha*a)/(1-alpha+alpha*a)],axis=1)
    f=np.sum(q*score*score,axis=1)
    guarded=(np.abs(d)>=4800.)|np.any(q<=1e-12,axis=1)
    for i in np.flatnonzero(guarded):q[i],score[i],f[i]=outcome_likelihood(float(d[i]),alpha/2)
    return q,score,f
