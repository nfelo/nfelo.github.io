"""Exact country/year Galerkin numerical acceleration; unchanged model."""
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import LinearOperator, splu
from temporal_entry_solver import ScalableEntryGraph
from temporal_time_preconditioner import CalendarEntryGraph


class CountryCalendarGraph(ScalableEntryGraph):
    def __init__(self, arrays, country, knot_days=365.25):
        super().__init__(arrays)
        country = np.asarray(country)
        year = np.floor((self.node_day-self.node_day.min())/knot_days).astype(np.int64)
        code = country[self.node_club] * (year.max()+1) + year
        groups, self.calendar_group = np.unique(code[1:], return_inverse=True)
        self.calendar = coo_matrix((np.ones(self.n-1),
            (np.arange(1, self.n), self.calendar_group)), shape=(self.n,len(groups))).tocsr()

    calendar_precision = CalendarEntryGraph.calendar_precision

    def preconditioner(self, curvature):
        base = super().preconditioner(curvature)
        factor = splu(self.calendar_precision(curvature))
        groups = self.calendar_group; count = self.calendar.shape[1]

        def solve(v):
            total = np.bincount(groups, weights=v, minlength=count)
            return base @ v + factor.solve(total)[groups]

        return LinearOperator((self.n-1,self.n-1),matvec=solve,dtype=float)
