"""Prefix-defined, symmetric initialisation of new comparison translations."""
import json
from pathlib import Path
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import LinearOperator
from temporal_sparse_probe import SafeGraph, make_case, fit, assess
from temporal_graph_prototype import synthetic_case
from network import sha

ROOT = Path(__file__).resolve().parent


def initialisation_matrix(arrays):
    club = arrays['node_club']
    days = arrays['node_day'][arrays['home']]
    if not np.array_equal(days, arrays['node_day'][arrays['away']]):
        raise ValueError('opponents must share a date')
    parent = np.arange(int(club.max())+1)

    def root(c):
        c = int(c)
        while parent[c] != c:
            parent[c] = parent[parent[c]]
            c = int(parent[c])
        return c

    rows, columns, values = [], [], []
    next_row = 0
    independent_translations = 0
    order = np.argsort(days, kind='stable')
    cuts = np.r_[0, np.flatnonzero(np.diff(days[order]))+1, len(days)]
    for begin, end in zip(cuts[:-1], cuts[1:]):
        matches = order[begin:end]
        edges = []
        nodes = {}
        adjacency = {}
        for m in matches:
            h, a = int(arrays['home'][m]), int(arrays['away'][m])
            rh, ra = root(club[h]), root(club[a])
            if rh == ra:
                continue
            edges.append((rh, ra))
            nodes.setdefault(rh, set()).add(h)
            nodes.setdefault(ra, set()).add(a)
            adjacency.setdefault(rh, set()).add(ra)
            adjacency.setdefault(ra, set()).add(rh)
        unseen = set(adjacency)
        groups = []
        while unseen:
            todo = [min(unseen)]
            unseen.remove(todo[0])
            group = []
            while todo:
                c = todo.pop()
                group.append(c)
                for d in adjacency[c]:
                    if d in unseen:
                        unseen.remove(d)
                        todo.append(d)
            groups.append(sorted(group))
        for group in groups:
            k = len(group)
            independent_translations += k-1
            # Each row is one component mean minus the mean of component means.
            # The rows' sum is zero; they span exactly k-1 new translations.
            for target in group:
                for source in group:
                    coefficient = ((1. if target == source else 0.)-1./k)/len(nodes[source])
                    for node in sorted(nodes[source]):
                        rows.append(next_row)
                        columns.append(node)
                        values.append(coefficient)
                next_row += 1
            for c in group[1:]:
                parent[root(c)] = root(group[0])
    matrix = coo_matrix((values,(rows,columns)), shape=(next_row,len(club))).tocsr()
    return matrix, independent_translations


class EntryGraph(SafeGraph):
    def __init__(self, arrays):
        super().__init__(arrays)
        self.initial, self.initialised_translations = initialisation_matrix(arrays)
        self.initial_precision = 2./1000.**2

    def prior_product(self, x):
        return self.temporal_product(x)+self.initial_precision*self.initial.T@(self.initial@x)

    def objective(self, x):
        loss, _, _ = self.likelihood(x)
        initial = self.initial@x
        return loss+.5*float(self.time_precision@np.diff(x)**2)+.5*self.initial_precision*float(initial@initial)

    def operator(self, curvature):
        def apply(v):
            x = np.r_[0.,v]
            return (self.prior_product(x)+self.transpose(curvature*self.differences(x)))[1:]
        return LinearOperator((self.n-1,self.n-1),matvec=apply,dtype=float)

    # The inherited preconditioner contains the former pair-mean approximation
    # only as a numerical aid. The objective and full solved operator do not.


def from_dense(p):
    nodes = np.array(p['nodes'])
    order = np.lexsort((nodes[:,0],nodes[:,1]))
    inverse = np.argsort(order)
    X = p['X']
    home, away = [], []
    for row in range(X.shape[0]):
        indices = X.indices[X.indptr[row]:X.indptr[row+1]]
        signs = X.data[X.indptr[row]:X.indptr[row+1]]
        home.append(inverse[indices[np.argmax(signs)]])
        away.append(inverse[indices[np.argmin(signs)]])
    home, away = np.array(home), np.array(away)
    clubs = nodes[order,1]
    day = 28*nodes[order,0]
    same = np.diff(clubs) == 0
    precision = np.zeros(len(clubs)-1)
    precision[same] = 365./(185.**2*np.diff(day)[same])
    nc = int(clubs.max())+1
    hc, ac = clubs[home],clubs[away]
    keys, ids = np.unique(np.minimum(hc,ac)*nc+np.maximum(hc,ac),return_inverse=True)
    return dict(home=home,away=away,node_club=clubs,node_day=day,time_precision=precision,
        weights=p['weights'],advantage=np.zeros(len(home)),target=p['qtrue'],
        pair_id=ids,pair_low=keys//nc,pair_high=keys%nc,
        pair_sign=np.where(hc<ac,1.,-1.),pair_weight=np.bincount(ids,weights=p['weights']))


def main():
    out = ROOT/'results/temporal-entry-probe.json'
    identity = dict(source_sha256=sha(__file__),protocol_sha256=sha(ROOT/'temporal_entry_protocol.md'),
        solver_source_sha256=sha(ROOT/'temporal_graph_solver.py'),
        sparse_probe_source_sha256=sha(ROOT/'temporal_sparse_probe.py'))
    result = dict(identity=identity,expected=[],sampled=[],dense=[],
        release_approved=False,forecast_validation_done=False)

    def save():
        temporary=out.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(result,indent=2)+'\n')
        temporary.replace(out)

    specs = [dict(name='incumbents_only',incumbents_only=True),
        dict(name='equal_late',offset=0.),dict(name='weak_late'),
        dict(name='strong_late',offset=400.),dict(name='weak_early',entry=0)]
    for section, specifications in [('expected',specs),
            ('sampled',[dict(name=f'weak_late_{seed}',seed=seed) for seed in range(64100,64116)])]:
        for specification in specifications:
            spec=dict(specification)
            name=spec.pop('name')
            a,truth,weeks=make_case(**spec)
            graph=EntryGraph(a)
            x,fitted=fit(graph)
            row=dict(name=name,specification=spec,**fitted,**assess(graph,x,truth,weeks))
            result[section].append(row)
            save()
            print(json.dumps({k:v for k,v in row.items() if k not in ('history','individual_incumbents')}),flush=True)
    dense_specs=[dict(name='equal_entrants',entrant=0.),dict(name='weak_connected_late'),
        dict(name='strong_connected_late',entrant=400.),
        dict(name='weak_connected_early',entry_round=0),
        dict(name='genuine_club_improvement',improvement='club'),
        dict(name='genuine_region_improvement',improvement='region'),
        dict(name='weak_isolated',isolated=True)]
    for spec in dense_specs:
        problem=synthetic_case(**spec)
        if problem['n_components']!=1:
            row=dict(spec,status='cross_component_order_unidentified',components=problem['n_components'])
        else:
            a=from_dense(problem)
            graph=EntryGraph(a)
            x,fitted=fit(graph)
            week=a['node_day']//28
            c=a['node_club']
            old=c<16
            improved=1 if spec.get('improvement')=='club' else 8
            relative=[]
            for w in (25,103):
                relative.append(float(x[(c<improved)&(week==w)].mean()-x[(c>=improved)&old&(week==w)].mean()))
            row=dict(spec,**fitted,
                incumbent_change=float(x[old&(week==103)].mean()-x[old&(week==25)].mean()),
                relative_change=relative[1]-relative[0],
                final_incumbent_minus_entrant=float(x[old&(week==103)].mean()-x[(~old)&(week==103)].mean()))
        result['dense'].append(row)
        save()
        print(json.dumps({k:v for k,v in row.items() if k!='history'}),flush=True)
    by={r['name']:r for r in result['dense']}
    result['dense_checks']=dict(
        equal_entrants_no_shift=abs(by['equal_entrants']['incumbent_change'])<1e-6,
        weak_coverage_shift_under_one_point=abs(by['weak_connected_late']['incumbent_change'])<1.,
        strong_coverage_shift_under_one_point=abs(by['strong_connected_late']['incumbent_change'])<1.,
        mirrored_entrant_symmetry=abs(by['weak_connected_late']['incumbent_change']+by['strong_connected_late']['incumbent_change'])<1e-5,
        stationary_gap_within_five=abs(by['weak_connected_late']['final_incumbent_minus_entrant']-400.)<5.,
        club_improvement_within_ten=abs(by['genuine_club_improvement']['relative_change']-200.)<10.,
        region_improvement_within_ten=abs(by['genuine_region_improvement']['relative_change']-200.)<10.,
        disconnected_graph_not_globally_ranked=by['weak_isolated']['status']=='cross_component_order_unidentified')
    result['sampled_summary']={}
    for metric in ['incumbent_mean_shift','final_window_gap_error','aligned_state_rmse',
            'mean_paired_peak_difference','mean_selected_peak_minus_fixed_date','mean_selected_peak_error']:
        v=np.array([r[metric] for r in result['sampled']])
        result['sampled_summary'][metric]=dict(mean=float(v.mean()),sd_across_runs=float(v.std(ddof=1)),
            monte_carlo_se_of_mean=float(v.std(ddof=1)/4),minimum=float(v.min()),maximum=float(v.max()))
    result['status']='structural_gate_passed' if all(result['dense_checks'].values()) else 'structural_gate_failed'
    save()
    print(json.dumps(dict(status=result['status'],dense_checks=result['dense_checks'],sampled_summary=result['sampled_summary'])),flush=True)


if __name__=='__main__':main()
