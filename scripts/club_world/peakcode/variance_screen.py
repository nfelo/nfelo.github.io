"""Lower bounds on date variances using club-local solves and shared full-precision directions.

For a contrast c and any basis U, c'J^-1 c >= (c'U)(U'JU)^-1(U'c).
Here U includes every coordinate of the club and several solved global directions.
We eliminate the local coordinates analytically before applying the bound.
"""
import numpy as np
from scipy import sparse
from scipy.linalg import cho_factor, solve_triangular
from scipy.sparse.linalg import splu


class ClubDates:
    def __init__(self, club, geometry, reference_rows, means, counts, initial, precision):
        left, right = geometry.starts[club], geometry.ends[club]
        self.club = club
        self.nodes = np.arange(left, right)
        valid = (counts[left:right] >= 50) & np.isfinite(means[left:right])
        self.rows = self.nodes[valid]
        self.order = np.argsort(-means[self.rows], kind="stable")
        self.bound = initial[self.rows].copy()
        self.bridge = geometry.bridge_variance[reference_rows[self.rows]]
        self.cols = self.nodes[self.nodes > 0]
        # The first absolute state is anchored and is absent from the precision.
        local = sparse.csr_matrix((np.ones(len(self.rows)), (np.arange(len(self.rows)),
                                  self.rows-left)), shape=(len(self.rows), right-left))
        self.contrasts = (local[:, self.cols-left] -
                          geometry.a[reference_rows[self.rows]][:, self.cols]).tocsr()
        self.factor = splu(precision[self.cols-1][:, self.cols-1].tocsc())
        local_variances = np.empty(len(self.rows))
        for start in range(0, len(self.rows), 48):
            section = self.contrasts[start:start+48]
            rhs = section.T.toarray()
            solution = self.factor.solve(rhs)
            local_variances[start:start+len(solution.T)] = section.multiply(solution.T).sum(axis=1).A1
        self.local_variances = local_variances
        self.bound = np.maximum(self.bound, self.bridge + local_variances*(1.-1e-9)-1e-7)
        self.cross, self.raw_duals, self.local_duals = [], [], []
        self.solves = 0
        self.known = {}

    def append(self, projection, dual):
        correction = self.factor.solve(dual)
        self.cross.append(projection - self.contrasts @ correction)
        self.raw_duals.append(dual)
        self.local_duals.append(correction)

    def refine(self, global_gram, gram_error):
        cross = np.column_stack(self.cross)
        # Remove the part of the global basis already explained by the exact club coordinates.
        local_gram = np.column_stack(self.raw_duals).T @ np.column_stack(self.local_duals)
        matrix = global_gram - (local_gram + local_gram.T) * .5
        # The spectral error estimate bounds the residual of each global solve. Extra slack
        # covers the double-precision operations, including the local block factorization.
        pad = gram_error + 1e-7*max(1., np.linalg.norm(global_gram, ord=np.inf))
        matrix.flat[::len(matrix)+1] += pad
        factor, lower = cho_factor(matrix, lower=True, check_finite=False)
        y = solve_triangular(factor, cross.T, lower=lower, check_finite=False)
        bound = self.bridge + (self.local_variances + (y*y).sum(axis=0))*(1.-1e-8)-1e-6
        self.bound = np.maximum(self.bound, bound)
        for k, point in self.known.items():
            if self.bound[k] > point["upper"] + .001:
                raise ArithmeticError("A projection lower bound exceeds a direct upper bound")

    def candidate(self, limit):
        for k in self.order:
            if self.bound[k] > limit:
                continue
            if k in self.known:
                exact = self.known[k]
                if exact["upper"] <= limit:
                    return None, dict(node=int(self.rows[k]), sd=exact["sd"],
                                      sd_upper=float(np.sqrt(exact["upper"])), solves=self.solves)
                if exact["lower"] > limit:
                    continue
                raise ArithmeticError("Unresolved uncertainty threshold")
            return int(k), None
        return None, dict(node=None, solves=self.solves)


class SolverDirections:
    def __init__(self, cases, geometry, ref_rows, solver, spectral):
        self.solver, self.spectral = solver, spectral
        self.ref_rows, self.geometry, self.cases = ref_rows, geometry, cases
        self.queries = np.concatenate([case.rows for case in cases])
        self.cols = np.concatenate([case.cols for case in cases])
        self.reference = geometry.a[ref_rows[self.queries]]
        self.bridges = geometry.bridge_variance[ref_rows[self.queries]]
        self.offsets = np.r_[0, np.cumsum([len(case.rows) for case in cases])]
        self.col_offsets = np.r_[0, np.cumsum([len(case.cols) for case in cases])]

    def evaluate(self, pivot):
        node = self.queries[pivot]
        b = -self.reference.getrow(pivot).toarray().ravel()
        b[node] += 1.
        b = b[1:]
        u, _, _ = self.solver.solve(b, tol=8e-9)
        ju = self.solver.J @ u
        value, energy = float(b@u), float(u@ju)
        residual = float(np.linalg.norm(ju-b))
        bridge = self.bridges[pivot]
        lower = bridge + value*value/energy*(1.-1e-9)-1e-7
        upper = (bridge + 2.*value-energy + self.spectral*residual**2)*(1.+1e-9)+1e-7
        if residual > 5e-7 or energy <= 0 or lower > upper + 1.e-5:
            raise ArithmeticError("Unconverged direct variance")
        point = dict(sd=float(np.sqrt(bridge+value)), lower=lower, upper=upper)
        full = np.r_[0., u]
        projection = full[self.queries] - self.reference @ full
        return pivot, point, projection, ju[self.cols-1], float(np.linalg.norm(u)), residual


_DIRECTIONS = None


def _evaluate(pivot):
    return _DIRECTIONS.evaluate(pivot)


def resolve(todo, state, workers, save_result):
    from multiprocessing import get_context
    global _DIRECTIONS
    if not todo:
        return
    mu, _, counts, co, ref_rows, solver, spectral, initial = state
    cases = [ClubDates(c, co, ref_rows, mu, counts, initial, solver.J) for c in todo]
    bank = SolverDirections(cases, co, ref_rows, solver, spectral)
    _DIRECTIONS = bank
    pivots, projections, norms, residuals = [], [], [], []
    unresolved = set(range(len(cases)))
    try:
        with get_context("fork").Pool(workers) as pool:
            while unresolved:
                queue = []
                for idx in sorted(unresolved):
                    case = cases[idx]
                    k, result = case.candidate(145.**2)
                    if result is not None:
                        save_result(case.club, result)
                        unresolved.remove(idx)
                    else:
                        queue.append((idx, k, int(bank.offsets[idx]+k)))
                if not queue:
                    break
                # Spread successive directions across clubs; reuse each one for every club.
                queue.sort(key=lambda item: (cases[item[0]].solves, item[0]))
                jobs = queue[:workers]
                for (idx, k, _), item in zip(jobs, pool.map(_evaluate, [j[2] for j in jobs])):
                    pivot, exact, projected, dual, norm, residual = item
                    cases[idx].solves += 1
                    cases[idx].known[k] = exact
                    pivots.append(pivot)
                    projections.append(projected)
                    norms.append(norm)
                    residuals.append(residual)
                    for i in unresolved:
                        row = slice(bank.offsets[i], bank.offsets[i+1])
                        col = slice(bank.col_offsets[i], bank.col_offsets[i+1])
                        cases[i].append(projected[row], dual[col])
                # U'JU differs from U'B by U'(JU-B); its symmetrized difference has
                # spectral norm at most ||U||_F ||JU-B||_F.
                gram = np.column_stack(projections)[pivots]
                gram = (gram+gram.T)*.5
                error = np.linalg.norm(norms)*np.linalg.norm(residuals)
                for i in unresolved:
                    cases[i].refine(gram, error)
                print("Shared directions", len(pivots), "clubs remaining", len(unresolved), flush=True)
    finally:
        _DIRECTIONS = None
