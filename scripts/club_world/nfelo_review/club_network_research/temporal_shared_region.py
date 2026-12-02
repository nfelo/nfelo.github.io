"""Shared regional evolution without regional level priors or coverage centring.

Observed club strengths are theta. Their local increments are
D(theta - P gamma), while gamma has a regional Brownian prior on fixed monthly
knots. Gamma's initial value is zero; component-entry priors concern theta.
Gamma is integrated out exactly in the Gaussian prior. Likelihood is unchanged.
"""
import numpy as np
from scipy.sparse import coo_matrix,diags
from scipy.sparse.linalg import LinearOperator,cg,splu
from temporal_country_preconditioner import CountryCalendarGraph
from temporal_graph_solver import TemporalGraph


class SharedRegionGraph(CountryCalendarGraph):
    def __init__(self,arrays,regions,regional_sd,end_day=None,countries=None,knot_days=365.25/12.):
        regions=np.asarray(regions,dtype=int)
        if regional_sd<=0:raise ValueError('use the unchanged base graph for zero regional diffusion')
        super().__init__(arrays,regions if countries is None else countries)
        self.regions=regions;self.regional_sd=float(regional_sd)
        self.end_day=int(self.node_day.max())+1 if end_day is None else int(end_day)
        if self.end_day<=self.node_day.max():raise ValueError('regional endpoint must follow all training dates')
        self.regional_knots={};self.regional_offsets={};self.regional_precisions={}
        offset=0;diagonal=[];off_rows=[];off_cols=[];off_values=[]
        for region in np.unique(regions):
            first_day=float(self.node_day[regions[self.node_club]==region].min())
            first_index=int(np.floor(first_day/knot_days))
            last_index=int(np.ceil(self.end_day/knot_days))
            # A fixed epoch grid preserves the marginal prior when adding
            # future unobserved dates; a truncated last interval does not.
            knots=np.arange(first_index,last_index+1,dtype=float)*knot_days
            precision=365./(regional_sd**2*np.diff(knots));size=len(precision)
            self.regional_knots[int(region)]=knots;self.regional_offsets[int(region)]=offset
            self.regional_precisions[int(region)]=precision
            diagonal.extend(precision+np.r_[precision[1:],0.])
            ids=offset+np.arange(size-1)
            off_rows.extend(np.r_[ids,ids+1]);off_cols.extend(np.r_[ids+1,ids]);off_values.extend(np.r_[-precision[1:],-precision[1:]])
            offset+=size
        self.ng=offset
        self.regional_prior=(diags(diagonal)+coo_matrix((off_values,(off_rows,off_cols)),shape=(offset,offset))).tocsc()
        self.phi=self.basis(regions[self.node_club],self.node_day)
        self.phi_t=self.phi.T.tocsr()
        transition=(self.phi[1:]-self.phi[:-1]).tocsr();transition.eliminate_zeros()
        self.regional_conditional=(self.regional_prior+transition.T@transition.multiply(self.time_precision[:,None])).tocsc()
        self.regional_factor=splu(self.regional_conditional)

    def basis(self,regions,days):
        regions=np.asarray(regions);days=np.asarray(days);rows=[];columns=[];values=[]
        for region in np.unique(regions):
            ids=np.flatnonzero(regions==region);knots=self.regional_knots[int(region)]
            if np.any(days[ids]<knots[0]) or np.any(days[ids]>knots[-1]):raise ValueError('outside regional knot range')
            left=np.clip(np.searchsorted(knots,days[ids],side='right')-1,0,len(knots)-2)
            fraction=(days[ids]-knots[left])/(knots[left+1]-knots[left])
            offset=self.regional_offsets[int(region)]
            valid=left>0
            rows.extend(ids[valid]);columns.extend(offset+left[valid]-1);values.extend(1.-fraction[valid])
            rows.extend(ids);columns.extend(offset+left);values.extend(fraction)
        p=coo_matrix((values,(rows,columns)),shape=(len(days),self.ng)).tocsr();p.eliminate_zeros()
        return p

    def raw_temporal_product(self,x):
        return TemporalGraph.temporal_product(self,x)

    def profile_gamma(self,x):
        return self.regional_factor.solve(self.phi_t@self.raw_temporal_product(x))

    def temporal_product(self,x):
        gamma=self.profile_gamma(x)
        return self.raw_temporal_product(x-self.phi@gamma)

    def objective(self,x):
        loss,_,_=self.likelihood(x)
        gamma=self.profile_gamma(x);local=x-self.phi@gamma;initial=self.initial@x
        return (loss+.5*float(self.time_precision@np.diff(local)**2)
                +.5*float(gamma@(self.regional_prior@gamma))
                +.5*self.initial_precision*float(initial@initial))

    def preconditioner(self,curvature):
        base=super().preconditioner(curvature)
        match=(self.phi[self.home]-self.phi[self.away]).tocsr();match.eliminate_zeros()
        initial=self.initial@self.phi
        coarse=(self.regional_prior+match.T@match.multiply(curvature[:,None])
                +self.initial_precision*initial.T@initial).tocsc()
        factor=splu(coarse);p=self.phi[1:].tocsr();pt=p.T.tocsr()
        root=self.phi.getrow(0);root_ids=root.indices;root_values=root.data
        def solve(v):
            restricted=pt@v;restricted[root_ids]-=root_values*float(np.sum(v))
            gamma=factor.solve(restricted)
            return base@v+p@gamma-float(root_values@gamma[root_ids])
        return LinearOperator((self.n-1,self.n-1),matvec=solve,dtype=float)

    def joint_precision_noise(self,curvature,rng):
        theta=self.transpose(np.sqrt(curvature)*rng.standard_normal(self.m))
        flow=np.sqrt(self.time_precision)*rng.standard_normal(self.n-1)
        temporal=np.zeros(self.n);temporal[1:]+=flow;temporal[:-1]-=flow
        theta+=temporal
        theta+=np.sqrt(self.initial_precision)*self.initial.T@rng.standard_normal(self.initial.shape[0])
        gamma=-(self.phi_t@temporal)
        for region,precision in self.regional_precisions.items():
            offset=self.regional_offsets[region];size=len(precision)
            flow=np.sqrt(precision)*rng.standard_normal(size)
            gamma[offset:offset+size]+=flow
            gamma[offset:offset+size-1]-=flow[1:]
        return theta,gamma

    def gaussian_draw(self,curvature,operator,preconditioner,rng):
        theta_noise,gamma_noise=self.joint_precision_noise(curvature,rng)
        conditional=self.regional_factor.solve(gamma_noise)
        rhs=(theta_noise+self.raw_temporal_product(self.phi@conditional))[1:]
        norm=float(np.linalg.norm(rhs));count=[0]
        def callback(_):count[0]+=1
        unit,info=cg(operator,rhs/norm,M=preconditioner,rtol=1e-9,atol=0.,maxiter=2500,callback=callback)
        residual=float(np.linalg.norm(operator@unit-rhs/norm))
        if info or residual>2e-8:raise ArithmeticError(f'shared posterior solve {info} {residual}')
        theta=np.r_[0.,unit*norm]
        gamma=self.regional_factor.solve(gamma_noise+self.phi_t@self.raw_temporal_product(theta))
        return theta,gamma,dict(iterations=count[0],relative_residual=residual)
