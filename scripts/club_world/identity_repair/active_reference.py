"""Contemporaneous elite benchmark without sample-size/uncertainty membership bias."""
import numpy as np


def select_reference(clubs,means,size=10):
    clubs=np.asarray(clubs);means=np.asarray(means)
    if clubs.shape!=means.shape or not np.isfinite(means).all():raise ValueError('Invalid active means')
    if len(clubs)<size:return float('nan'),np.array([],dtype=int)
    chosen=np.lexsort((clubs,-means))[:size]
    return float(means[chosen].mean()),clubs[chosen]


class MeanView:
    def __init__(self,arrays,meta,mean,gamma=None):
        self.nd=arrays['node_day'];self.nc=arrays['node_club'];self.meta=meta;self.mean=mean
        self.starts=np.r_[0,np.flatnonzero(np.diff(self.nc))+1]
        self.ends=np.r_[self.starts[1:],len(self.nc)]
        self.nclub=len(self.starts);self.minimum=int(self.nd.min());self.maximum=int(self.nd.max())
        self.span=self.maximum-self.minimum+1
        self.keys=self.nc.astype(np.int64)*self.span+(self.nd-self.minimum)
        self.regions=np.unique([r['continent'] for r in meta['clubs']],return_inverse=True)[1]
        self.knots={};self.paths={};self.gamma=gamma
        self.local=mean.copy()
        if gamma is not None:
            off=0;step=365.25/12.
            for r in np.unique(self.regions):
                nodes=self.regions[self.nc]==r
                first=int(np.floor(self.nd[nodes].min()/step));last=int(np.ceil((self.maximum+1)/step))
                knots=np.arange(first,last+1)*step;size=len(knots)-1
                self.knots[r]=knots;self.paths[r]=np.r_[0.,gamma[off:off+size]];off+=size
                self.local[nodes]-=np.interp(self.nd[nodes],knots,self.paths[r])
            if off!=len(gamma):raise ValueError('Regional state alignment differs')

    def query(self,day,activity=550):
        if day<self.minimum or day>self.maximum:raise ValueError('Outside fitted date range')
        clubs=np.arange(self.nclub)
        left=np.searchsorted(self.keys,clubs*self.span+(day-self.minimum),side='right')-1
        available=left>=self.starts;left=np.maximum(left,self.starts)
        available &= self.nd[left]<=day
        if activity is not None:available &= self.nd[left]>=day-activity
        clubs=clubs[available];left=left[available]
        right=np.minimum(left+1,self.ends[clubs]-1)
        fraction=np.where(right>left,(day-self.nd[left])/np.maximum(1,self.nd[right]-self.nd[left]),0.)
        mu=(1.-fraction)*self.local[left]+fraction*self.local[right]
        if self.gamma is not None:
            for r in np.unique(self.regions[clubs]):
                mu[self.regions[clubs]==r]+=np.interp(day,self.knots[r],self.paths[r])
        return dict(clubs=clubs,mean=mu,left=left)

    def centered(self,day):
        q=self.query(day);baseline,elite=select_reference(q['clubs'],q['mean'])
        return {self.meta['clubs'][int(c)]['code']:float(mu-baseline) for c,mu in zip(q['clubs'],q['mean'])},baseline,elite
