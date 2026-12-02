"""Joint rating model with persistent club strength and stationary group paths."""
from pathlib import Path
import sys
import time

import numpy as np
from scipy import sparse as sp

from regional_solver import SparseFactor, ArchiveFactor
RESEARCH = Path(__file__).resolve().parents[1] / 'nfelo_review/club_network_research'
sys.path.insert(0, str(RESEARCH))
from temporal_entry_prior import initialisation_matrix
from temporal_likelihood import probabilities

STEP = 365.25/12.
PARAMETERS = {'confederation': (95.,2920.), 'association': (105.,730.)}


class GroupGrid:
    def __init__(self, membership, node_club, node_day, end_day, scale, half_life):
        self.group = np.asarray(membership, dtype=np.int32)
        count = int(self.group.max())+1
        first_day = np.full(count, np.iinfo(np.int32).max, dtype=np.int32)
        np.minimum.at(first_day, self.group[node_club], node_day)
        if np.any(first_day > end_day):
            raise ValueError('Unused group or invalid forecast horizon')
        first = np.floor(first_day/STEP).astype(np.int32)
        last = int(np.floor(end_day/STEP))+1
        lengths = last-first+1
        starts = np.r_[0,np.cumsum(lengths[:-1])].astype(np.int32)
        self.offset = starts-first
        self.first = first
        self.last = last
        self.n = int(lengths.sum())
        rho = 2.**(-STEP/half_life)
        precision = 1./(scale**2*(1.-rho*rho))
        links = np.full(self.n-1,precision)
        links[starts[1:]-1] = 0.
        diag = np.r_[0.,links] + rho**2*np.r_[links,0.]
        diag[starts] += 1./scale**2
        self.prior = sp.diags((-rho*links,diag,-rho*links),(-1,0,1),format='csr')

    def weights(self, clubs, days):
        groups = self.group[clubs]
        raw = days/STEP
        knot = np.floor(raw).astype(np.int32)
        if np.any(knot < self.first[groups]) or np.any(knot >= self.last):
            raise ValueError('Date outside a group path')
        return self.offset[groups]+knot, raw-knot

    def basis(self, clubs, days):
        left, frac = self.weights(clubs, days)
        r = np.arange(len(clubs), dtype=np.int32)
        return sp.coo_matrix((np.r_[1.-frac,frac], (np.r_[r,r],np.r_[left,left+1])),
                             shape=(len(clubs),self.n)).tocsr()

    def contrasts(self, hc, ac, days):
        rows = np.flatnonzero(self.group[hc]!=self.group[ac])
        hl, hf = self.weights(hc[rows], days[rows])
        al, af = self.weights(ac[rows], days[rows])
        out = sp.coo_matrix((np.r_[1.-hf,hf,af-1.,-af],
                            (np.tile(rows,4),np.r_[hl,hl+1,al,al+1])),
                            shape=(len(hc),self.n)).tocsr()
        out.eliminate_zeros()
        return out


def incidence(h, a, n):
    rows = np.arange(len(h), dtype=np.int32)
    data = np.ones(len(h))
    both = sp.coo_matrix((np.r_[data,-data],(np.r_[rows,rows],np.r_[h,a])),
                         shape=(len(h),n)).tocsr()
    return both[:,1:]


class RatingModel:
    def __init__(self, a, memberships, end_day, entry=None):
        self.a = a
        self.days = a['node_day']
        self.clubs = a['node_club']
        self.n = len(self.days)
        self.grids = [GroupGrid(groups, self.clubs, self.days, end_day, *PARAMETERS[name])
                      for name,groups in memberships.items()]
        home, away = a['home'], a['away']
        self.X = self.contrasts(home,away,self.days[home])
        links = a['time_precision']
        local_prior = sp.diags((-links,np.r_[links,0.]+np.r_[0.,links],-links),
                               (-1,0,1),format='csr')[1:,1:]
        if entry is None:
            entry, translations = initialisation_matrix(a)
            if translations != int(self.clubs.max()):
                raise ValueError('Training graph is disconnected')
        pieces = [entry[:,1:]]
        if self.grids:
            touched = np.unique(entry.indices)
            selected = entry[:,touched]
            for grid in self.grids:
                group_entry = selected @ grid.basis(self.clubs[touched],self.days[touched])
                group_entry.data[np.abs(group_entry.data)<1e-12]=0.
                group_entry.eliminate_zeros()
                pieces.append(group_entry)
        self.entry = sp.hstack(pieces,format='csr')
        self.P = (sp.block_diag([local_prior]+[g.prior for g in self.grids],format='csr')
                  + (2./250.**2)*(self.entry.T@self.entry)).tocsr()
        self.dimension = self.X.shape[1]
        self.rows = np.arange(len(home))
        if self.n>400000:
            print('Model dimensions', self.X.shape, self.P.nnz, flush=True)

    def contrasts(self, home, away, days):
        return sp.hstack([incidence(home,away,self.n)] +
                         [g.contrasts(self.clubs[home],self.clubs[away],days) for g in self.grids],
                         format='csr')

    def total(self, x):
        total = np.r_[0.,x[:self.n-1]]
        offset = self.n-1
        for g in self.grids:
            total += g.basis(self.clubs,self.days) @ x[offset:offset+g.n]
            offset += g.n
        return total

    def likelihood(self, x, derivatives=True):
        a = self.a
        q,s,f = probabilities(self.X@x+a['advantage'])
        if 'target' in a:
            logs = np.sum(a['target']*np.log(q),axis=1)
            chosen = np.sum(a['target']*s,axis=1) if derivatives else None
        else:
            logs = np.log(q[self.rows,a['outcome']])
            chosen = s[self.rows,a['outcome']] if derivatives else None
        loss = -float(a['weights']@logs) + .5*float(x@(self.P@x))
        if not derivatives:
            return loss
        gradient = self.P@x - self.X.T@(a['weights']*chosen)
        curvature = a['weights']*f
        return loss,gradient,curvature

    def precision(self, curvature):
        return (self.P+self.X.T@self.X.multiply(curvature[:,None])).tocsr()

    def fit(self, initial=None, checkpoint=None, tolerance=.001):
        x = np.zeros(self.dimension) if initial is None else initial.copy()
        history = []
        factor = None
        start = time.monotonic()
        for iteration in range(60):
            loss, grad, curvature = self.likelihood(x)
            J = self.precision(curvature)
            if factor is None:
                factor = ArchiveFactor(J,self) if self.n>400000 else SparseFactor(J)
            else:
                factor.update(J)
            delta = factor.solve(-grad)
            res = float(np.linalg.norm(J@delta+grad)/max(1e-16,np.linalg.norm(grad)))
            length = float(np.max(np.abs(delta)))
            if res>3e-6 or not np.isfinite(length):
                raise ArithmeticError(('Mean solve residual', res, length))
            history.append(dict(iteration=iteration,objective=loss,max_step=length,residual=res))
            if self.n>400000:
                print('Mean iteration',iteration,loss,length,res,round(time.monotonic()-start,1),flush=True)
            if length<tolerance:
                return x,history,factor,J
            descent = float(grad@delta)
            if descent>=0.:
                raise ArithmeticError('Expected descent')
            scale = 1.
            for attempt in range(36):
                proposal = x+scale*delta
                if self.likelihood(proposal,False)<=loss+1.e-4*scale*descent+1.e-9:
                    break
                scale *= .5
            else:
                raise ArithmeticError('Descent line search failed')
            x = proposal
            if checkpoint:
                checkpoint(x,history)
            del J
        raise ArithmeticError('Mean fitting did not converge')
