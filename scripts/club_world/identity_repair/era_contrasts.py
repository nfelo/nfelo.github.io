"""Joint, same-date contrasts against an explicitly fixed reference cohort.

The cohort is selected from fitted means, not reselected within a draw.
Unobserved local Brownian bridges are independent conditional on endpoint
states; their contribution is retained analytically. Regional covariance is
part of the joint draw. No global or regional uncertainty is subtracted.
"""
import numpy as np
from scipy.sparse import coo_matrix


class DateCohorts:
    def __init__(self, node_day, node_club, days, cohorts, local_sd=60., graph=None):
        self.nd = np.asarray(node_day)
        self.nc = np.asarray(node_club)
        self.days = np.asarray(days)
        self.cohorts = np.asarray(cohorts)
        self.graph = graph
        self.q2 = float(local_sd)**2 / 365.
        self.starts = np.r_[0, np.flatnonzero(np.diff(self.nc)) + 1]
        self.ends = np.r_[self.starts[1:], len(self.nd)]
        self.nclub = len(self.starts)
        if self.cohorts.ndim != 2 or len(self.cohorts) != len(self.days):
            raise ValueError('One fixed-size cohort per date required')
        if np.any(np.diff(self.days) <= 0):
            raise ValueError('Dates must be strictly increasing')
        self.size = self.cohorts.shape[1]
        if not self.size:
            raise ValueError('Empty cohort')
        self.valid = np.all(self.cohorts >= 0, axis=1)
        if np.any(np.any(self.cohorts >= 0, axis=1) != self.valid):
            raise ValueError('Partially specified cohort')
        selected = self.cohorts[self.valid]
        if np.any(selected >= self.nclub):
            raise ValueError('Unknown reference club')
        if np.any(np.diff(np.sort(selected, axis=1), axis=1) == 0):
            raise ValueError('Duplicate reference club')
        rows = np.repeat(np.flatnonzero(self.valid), self.size)
        clubs = selected.ravel()
        query_days = np.repeat(self.days[self.valid], self.size)
        minimum = min(int(self.nd.min()), int(self.days.min()))
        span = max(int(self.nd.max()), int(self.days.max())) - minimum + 1
        keys = self.nc.astype(np.int64)*span + self.nd - minimum
        left = np.searchsorted(keys, clubs*span + query_days-minimum, side='right')-1
        if np.any(left < self.starts[clubs]) or np.any(query_days < self.nd[left]):
            raise ValueError('Reference before club debut')
        right = np.minimum(left+1, self.ends[clubs]-1)
        f = np.where(right > left, (query_days-self.nd[left]) /
                     np.maximum(1, self.nd[right]-self.nd[left]), 0.)
        if np.any(f < 0) or np.any(f > 1):
            raise ValueError('Invalid interpolation')
        weights = np.full(len(rows), 1./self.size)
        self.a = coo_matrix((np.r_[(1.-f)*weights, f*weights],
                            (np.r_[rows, rows], np.r_[left, right])),
                           shape=(len(self.days), len(self.nd))).tocsr()
        self.a.eliminate_zeros()
        self.c = None
        if graph is not None:
            pool = coo_matrix((weights, (rows, np.arange(len(rows)))),
                              shape=(len(self.days), len(rows))).tocsr()
            correction = (graph.basis(graph.regions[clubs], query_days)
                          - graph.phi[left].multiply((1.-f)[:, None])
                          - graph.phi[right].multiply(f[:, None]))
            self.c = (pool @ correction).tocsr()
            self.c.eliminate_zeros()
        bridge = self.q2*(query_days-self.nd[left])*(1.-f)
        self.bridge_variance = np.bincount(rows, weights=bridge*weights**2,
                                           minlength=len(self.days)).astype(float, copy=False)
        self.bridge_variance[~self.valid] = np.nan

    def baseline(self, theta, gamma=None):
        result = self.a @ theta
        if self.c is not None:
            if gamma is None:
                raise ValueError('Joint regional draw required')
            result += self.c @ gamma
        result[~self.valid] = np.nan
        return result

    def playing_contrasts(self, theta, gamma=None):
        index = np.searchsorted(self.days, self.nd)
        if np.any(index >= len(self.days)) or np.any(self.days[index] != self.nd):
            raise ValueError('All playing dates required')
        return theta-self.baseline(theta, gamma)[index]

    def current_contrasts(self, theta, gamma=None):
        day = self.days[-1]
        ends = self.ends-1
        now = theta[ends].copy()
        if self.graph is not None:
            now += (self.graph.basis(self.graph.regions, np.full(self.nclub, day))
                    - self.graph.phi[ends]) @ gamma
        return now-self.baseline(theta, gamma)[-1]

    def current_residual_variance(self):
        """Include covariance when the rated club also belongs to the cohort."""
        if self.days[-1] < self.nd.max():
            raise ValueError('Current calculation must follow all observed states')
        future = self.q2*(self.days[-1]-self.nd[self.ends-1])
        result = future + self.bridge_variance[-1]
        members = self.cohorts[-1]
        if np.any(members < 0):
            return np.full(self.nclub, np.nan)
        result[members] -= 2.*future[members]/self.size
        if np.any(result < -1e-9):
            raise ArithmeticError('Negative residual contrast variance')
        return result


def query_draw(view, graph, day, theta, gamma=None):
    """Conditional same-date means and local bridge variances for every active club."""
    q = view.query(int(day))
    clubs, left = q['clubs'], q['left']
    right = np.minimum(left+1, view.ends[clubs]-1)
    f = np.where(right > left, (day-view.nd[left]) /
                 np.maximum(1, view.nd[right]-view.nd[left]), 0.)
    perturbation = (1.-f)*theta[left] + f*theta[right]
    if gamma is not None:
        correction = (graph.basis(graph.regions[clubs], np.full(len(clubs), day))
                      - graph.phi[left].multiply((1.-f)[:, None])
                      - graph.phi[right].multiply(f[:, None]))
        perturbation += correction @ gamma
    bridge = 60.**2*(day-view.nd[left])*(1.-f)/365.
    return q, perturbation, bridge
