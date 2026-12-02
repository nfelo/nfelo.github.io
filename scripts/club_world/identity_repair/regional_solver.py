"""Sparse positive-definite factor for the joint club and group precision."""
import ctypes
import os
from pathlib import Path

import numpy as np
from scipy import sparse
from scipy.sparse.linalg import splu


class SparseFactor:
    def __init__(self, matrix):
        self.library = None
        self.handle = None
        self.fallback = None
        self.n = matrix.shape[0]
        self.stats = None
        location = Path(os.environ.get('NFELO_CHOLMOD', Path(__file__).resolve().parents[1] / 'solver-build/regional_cholmod.so'))
        if location.is_file():
            self.library = lib = ctypes.CDLL(str(location))
            p, i = ctypes.c_void_p, ctypes.c_int
            for name, types, result in [('elo_analyze', [i,p,p,p,p], p), ('elo_factor', [p,p,p,p], i),
                                        ('elo_solve', [p,i,p,p], i), ('elo_free', [p], None)]:
                func = getattr(lib, name)
                func.argtypes = types
                func.restype = result
        elif self.n > 400000:
            raise RuntimeError('Compile regional_cholmod.c or supply NFELO_CHOLMOD for a full archive')
        self.update(matrix)

    def update(self, matrix):
        if self.library is None:
            self.fallback = splu(matrix.tocsc())
            return
        lower = sparse.tril(matrix, format='csc')
        lower.sort_indices()
        if lower.indices.dtype != np.int32 or lower.data.dtype != np.float64:
            raise TypeError('CHOLMOD matrix types')
        arguments = (lower.indptr.ctypes.data, lower.indices.ctypes.data, lower.data.ctypes.data)
        if self.handle is None:
            stats = np.zeros(2)
            self.handle = self.library.elo_analyze(self.n, *arguments, stats.ctypes.data)
            if not self.handle:
                raise ArithmeticError('Symbolic Cholesky failed')
            self.stats = stats.tolist()
            self.structure = lower.indptr.copy(), lower.indices.copy()
            if self.n > 400000:
                print('Cholesky symbolic entries and flops', self.stats, flush=True)
        elif not (np.array_equal(lower.indptr,self.structure[0]) and np.array_equal(lower.indices,self.structure[1])):
            # Exact cancellation in an off-diagonal can change explicit sparsity.
            self.close()
            return self.update(matrix)
        if not self.library.elo_factor(self.handle, *arguments):
            raise ArithmeticError('Joint precision is not positive definite')

    def solve(self, rhs):
        if self.library is None:
            return self.fallback.solve(rhs)
        rhs = np.asfortranarray(rhs, dtype=np.float64)
        if rhs.ndim not in (1,2) or rhs.shape[0] != self.n:
            raise ValueError('Right-hand side has wrong shape')
        solution = np.empty_like(rhs, order='F')
        if not self.library.elo_solve(self.handle, 1 if rhs.ndim == 1 else rhs.shape[1],
                                      rhs.ctypes.data, solution.ctypes.data):
            raise ArithmeticError('Cholesky solve failed')
        return solution

    def close(self):
        if self.handle:
            self.library.elo_free(self.handle)
            self.handle = None
        self.fallback = None

    def __del__(self):
        self.close()


class ArchiveFactor:
    """Solve the full system using a club-calendar coarse solve and local bridges.

    Interpolation spans every club's level and long-run changes. Fine coordinates
    are the departures between its selected playing dates. The preconditioner
    changes convergence speed only. Every returned vector solves the full J.
    """
    def __init__(self, matrix, model):
        from scipy.linalg.lapack import dpttrf
        from scipy.sparse.linalg import LinearOperator
        days, clubs = model.days, model.clubs
        n = len(days)
        changes = (np.diff(clubs)!=0)
        years = np.floor(days/365.25)
        new_year = (np.diff(years)!=0)
        long_break = (~changes)&(np.diff(days)>270)
        knot = np.r_[True, changes|new_year|long_break] | np.r_[changes|long_break, True]
        ids = np.flatnonzero(knot)
        free = np.flatnonzero(~knot)
        self.fine = free-1
        left = np.searchsorted(ids,free)-1
        frac = (days[free]-days[ids[left]])/(days[ids[left+1]]-days[ids[left]])
        rows = np.r_[ids,free,free]
        columns = np.r_[np.arange(len(ids)),left,left+1]
        local = sparse.coo_matrix((np.r_[np.ones(len(ids)),1.-frac,frac],(rows,columns)),
                                  shape=(n,len(ids))).tocsr()[1:,1:]
        shared = model.dimension-(n-1)
        R = sparse.block_diag([local,sparse.eye(shared,format='csr')],format='csr')
        R.eliminate_zeros()
        self.R = R
        self.Rt = R.T.tocsr()
        coarse = (self.Rt @ (matrix@R)).tocsr()
        print('Coarse dimensions',coarse.shape,coarse.nnz,flush=True)
        self.coarse = SparseFactor(coarse)
        diagonal = matrix.diagonal()[self.fine]
        off = np.where(np.diff(free)==1, -model.a['time_precision'][free[:-1]], 0.)
        self.d,self.e,status = dpttrf(diagonal,off,overwrite_d=True,overwrite_e=True)
        if status:
            raise ArithmeticError('Fine bridge factor is not positive definite')
        self.pre = LinearOperator(matrix.shape,matvec=self.apply_preconditioner,dtype=np.float64)
        self.J=matrix
        self.iterations=[]

    def apply_preconditioner(self, rhs):
        from scipy.linalg.lapack import dpttrs
        coarse = self.R @ self.coarse.solve(self.Rt@rhs)
        values,status = dpttrs(self.d,self.e,rhs[self.fine,None],overwrite_b=True)
        if status:
            raise ArithmeticError('Bridge backsolve failed')
        coarse[self.fine] += values[:,0]
        return coarse

    def update(self, matrix):
        self.J=matrix

    def solve(self, rhs):
        from scipy.sparse.linalg import cg
        if rhs.ndim==2:
            return np.column_stack([self.solve(rhs[:,j]) for j in range(rhs.shape[1])])
        iterations=[0]
        def observe(_):
            iterations[0]+=1
        solution,status=cg(self.J,rhs,M=self.pre,rtol=7e-9,atol=0.,maxiter=500,callback=observe)
        self.iterations.append(iterations[0])
        if status:
            raise ArithmeticError(('Full precision solve did not converge',status))
        return solution

    def close(self):
        self.coarse.close()
