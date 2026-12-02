"""Exact Galerkin time coarse space; numerical acceleration, no model change."""
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import LinearOperator, splu
from temporal_entry_solver import ScalableEntryGraph


class CalendarEntryGraph(ScalableEntryGraph):
    def __init__(self, arrays, knot_days=365.25):
        super().__init__(arrays)
        if knot_days <= 0:
            raise ValueError('knot spacing must be positive')
        position = (self.node_day - self.node_day.min()) / knot_days
        left = np.floor(position).astype(np.int32)
        fraction = position-left
        rows = np.arange(self.n)
        basis = coo_matrix((np.r_[1.-fraction, fraction],
            (np.r_[rows, rows], np.r_[left, left+1])),
            shape=(self.n, int(left.max())+2)).tocsr()
        basis.data[:basis.indptr[1]] = 0.
        basis.eliminate_zeros()
        active = np.flatnonzero(np.asarray(basis.power(2).sum(axis=0)).ravel())
        self.calendar = basis[:, active].tocsr()

    def calendar_precision(self, curvature):
        p = self.calendar
        transition = (p[1:]-p[:-1]).tocsr()
        transition.eliminate_zeros()
        match = (p[self.home]-p[self.away]).tocsr()
        match.eliminate_zeros()
        initial = self.initial @ p
        return (transition.T @ transition.multiply(self.time_precision[:, None])
                + match.T @ match.multiply(curvature[:, None])
                + self.initial_precision * initial.T @ initial).tocsc()

    def preconditioner(self, curvature):
        base = super().preconditioner(curvature)
        p = self.calendar[1:].tocsr()
        pt = p.T.tocsr()
        factor = splu(self.calendar_precision(curvature))

        def solve(v):
            return base @ v + p @ factor.solve(pt @ v)

        return LinearOperator((self.n-1, self.n-1), matvec=solve, dtype=float)
