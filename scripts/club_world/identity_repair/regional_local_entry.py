"""The same shared paths with a first-comparison prior conditional on group strength."""
from scipy import sparse
from regional_revision import RatingModel


class LocalEntryModel(RatingModel):
    def __init__(self, a, memberships, end_day, entry=None):
        super().__init__(a,memberships,end_day,entry)
        # Changes only entry information. The likelihood and all predictive
        # contrasts include the two shared time-varying strengths.
        original=self.entry
        local=sparse.hstack([original[:,:self.n-1],
             sparse.csr_matrix((original.shape[0],self.dimension-self.n+1))],format='csr')
        self.P=(self.P+(2./250.**2)*(local.T@local-original.T@original)).tocsr()
        self.P.eliminate_zeros()
        self.entry=local
