"""Joint rank intervals and league representation from the published club posterior."""
import numpy as np
from region_fit import INDEX, REGIONS
from world_model import DRIFT


def interval(samples):
    return [int(k) for k in np.quantile(samples,[.1,.9],method='inverted_cdf')]


def ranking_ranges(state, ranked, offsets, covariance, simulations=4096):
    """Sample the joint Gaussian used in matchup probabilities, including inactivity."""
    ix=np.array([state.ids[r['code']] for r in ranked],dtype=int)
    if not len(ix) or len(set(ix))!=len(ix):
        raise ValueError('Expected distinct ranked clubs')
    region=np.array([INDEX[r['strength_region']] for r in ranked])
    location=state.mean[ix]+offsets[region]
    # Multiplication by the full matrix reproduces D.T @ D / len(D).
    # Common regional uncertainty cancels within each confederation.
    deviations=state.draws[:,ix]/np.sqrt(len(state.draws))
    drift=np.sqrt(DRIFT*(state.cut-state.last[ix]))
    if (not np.isfinite(drift).all() or not np.isfinite(location).all()
            or not np.allclose(covariance,covariance.T,rtol=0.,atol=1e-8)):
        raise ValueError('Invalid joint ranking uncertainty')
    val,vec=np.linalg.eigh(covariance)
    if np.min(val)<-1e-7:
        raise ValueError('Regional covariance is not positive semidefinite')
    factor=vec*np.sqrt(np.maximum(val,0))
    rng=np.random.default_rng(20261220)
    draws=np.empty((simulations,len(ix)),dtype=np.int32)
    for begin in range(0,simulations,128):
        batch=draws[begin:begin+128]
        n=len(batch)
        strength=location+rng.standard_normal((n,len(deviations)))@deviations
        strength+=(rng.standard_normal((n,len(REGIONS)))@factor.T)[:,region]
        strength+=rng.standard_normal(strength.shape)*drift
        order=np.argsort(-strength,axis=1,kind='stable')
        np.put_along_axis(batch,order,np.arange(1,len(ix)+1)[None,:],axis=1)
    bounds=np.quantile(draws,[.1,.9],axis=0,method='inverted_cdf').T
    for row,pair in zip(ranked,bounds):
        row['rank_range']=[int(k) for k in pair]
    count={}
    for key,field,value in (('england','country','england'),('south_america','strength_region','South America')):
        group=np.array([r[field]==value for r in ranked])
        count[key]={}
        for size in (10,20,50,100):
            if size>len(ix):continue
            sample=(draws[:,group]<=size).sum(axis=1)
            count[key][str(size)]=dict(ranked=int(group[:size].sum()),mean=float(sample.mean()),
                                        range80=interval(sample))
    return dict(through=state.through,simulations=simulations,eligible=len(ix),counts=count)
