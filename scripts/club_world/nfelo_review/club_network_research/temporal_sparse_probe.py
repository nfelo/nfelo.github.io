"""Frozen sparse/noisy schedule falsification, separate from the archive fit."""
import json
from pathlib import Path
import time
import numpy as np
from temporal_graph_solver import TemporalGraph
from temporal_likelihood import probabilities
from network import sha

ROOT = Path(__file__).resolve().parent


def round_robin(n, week):
    ring = list(range(n))
    for _ in range(week % (n - 1)):
        ring = [ring[0], ring[-1], *ring[1:-1]]
    pairs = [(ring[j], ring[-j-1]) for j in range(n // 2)]
    if week % 2:
        pairs = [(b, a) for a, b in pairs]
    return pairs


def make_case(offset=-400., entry=104, incumbents_only=False, seed=None):
    matches = []
    for week in range(208):
        countries = 4 if incumbents_only or week < entry else 8
        for country in range(countries):
            for h, a in round_robin(8, week):
                matches.append((week, 8*country+h, 8*country+a, 1., 45.))
        if week % 4 == 3:
            for h, a in round_robin(countries, week//4):
                for place in (6, 7):
                    matches.append((week, 8*h+place, 8*a+place, 1.12, 80.))
    matches = np.array(matches)
    week, hc, ac = matches[:, :3].astype(np.int32).T
    weights, advantage = matches[:, 3:].T
    keys = np.unique(np.r_[hc*208+week, ac*208+week])
    home = np.searchsorted(keys, hc*208+week).astype(np.int32)
    away = np.searchsorted(keys, ac*208+week).astype(np.int32)
    clubs = (keys//208).astype(np.int32)
    weeks = (keys%208).astype(np.int32)
    days = 7*weeks
    same = np.diff(clubs) == 0
    precision = np.zeros(len(keys)-1)
    precision[same] = 365./(185.**2*np.diff(days)[same])
    nc = int(clubs.max())+1
    pair, ids = np.unique(np.minimum(hc, ac)*nc+np.maximum(hc, ac), return_inverse=True)
    truth = np.tile(np.array([-200.,-140.,-80.,-20.,20.,80.,140.,200.]), nc//8)
    truth[32:] += offset
    q = probabilities(truth[hc]-truth[ac]+advantage)[0]
    arrays = dict(home=home, away=away, node_club=clubs, node_day=days,
        time_precision=precision, weights=weights, advantage=advantage,
        pair_id=ids, pair_low=pair//nc, pair_high=pair%nc,
        pair_sign=np.where(hc<ac, 1., -1.), pair_weight=np.bincount(ids, weights=weights))
    if seed is None:
        arrays['target'] = q
    else:
        u = np.random.default_rng(seed).uniform(size=len(home))
        arrays['outcome'] = np.sum(u[:, None] > np.cumsum(q, axis=1), axis=1).astype(np.int8)
    return arrays, truth, weeks


class SafeGraph(TemporalGraph):
    def likelihood(self, x):
        q, score, fisher = probabilities(self.differences(x)+self.advantage)
        if 'target' in self.a:
            gradient = np.sum(self.target*score, axis=1)
            loss = -float(np.sum(self.weights[:, None]*self.target*np.log(q)))
        else:
            idx = np.arange(self.m)
            gradient = score[idx, self.outcome]
            loss = -float(self.weights@np.log(q[idx, self.outcome]))
        return loss, gradient, self.weights*fisher


def fit(graph):
    x = np.zeros(graph.n)
    loss = graph.objective(x)
    history = []
    start = time.monotonic()
    for step in range(100):
        delta, gradient, check = graph.direction(x)
        maximum = float(np.max(np.abs(delta)))
        if maximum < .005:
            return x, dict(status='converged', iterations=len(history),
                objective=loss, seconds=time.monotonic()-start, history=history,
                final_max_proposed_step=maximum)
        scale = 1.
        directional = float(gradient@delta)
        for _ in range(35):
            proposal = x+scale*delta
            newloss = graph.objective(proposal)
            if newloss <= loss+1e-4*scale*directional+1e-9:
                break
            scale *= .5
        else:
            raise ArithmeticError('sparse probe descent failed')
        x = proposal
        loss = newloss
        history.append(dict(iteration=step, max_step=scale*maximum,
                            objective=loss, scale=scale, **check))
    raise ArithmeticError('sparse probe did not converge')


def assess(graph, x, truth, weeks):
    # One constant shift to the true incumbent mean in the first comparison
    # window. This changes no shift, contrast, or peak-date statistic.
    old = graph.node_club < 32
    first = (weeks >= 52) & (weeks < 104)
    last = weeks >= 156
    aligned = x-float(np.mean(x[old & first]))
    counts = np.bincount(np.r_[graph.home, graph.away], minlength=graph.n)
    eligible = np.zeros(graph.n, dtype=bool)
    for c in range(graph.nc):
        mask = graph.node_club == c
        eligible[mask] = np.cumsum(counts[mask]) >= 50
    individual = []
    for c in range(32):
        mask = graph.node_club == c
        a = aligned[mask & first]
        b = aligned[mask & last]
        peak = float(np.max(aligned[mask & eligible]))
        fixed = float(aligned[mask & (weeks == 103)][0])
        individual.append(dict(club=c, truth=float(truth[c]),
            early_point_maximum=float(a.max()), late_point_maximum=float(b.max()),
            paired_peak_difference=float(b.max()-a.max()),
            all_eligible_maximum=peak, fixed_week_103=fixed,
            selected_peak_minus_fixed_date=peak-fixed,
            selected_peak_error=peak-float(truth[c])))
    entrant = graph.node_club >= 32
    gap = (float(aligned[old & last].mean()-aligned[entrant & last].mean())
           if np.any(entrant) else None)
    return dict(incumbent_mean_shift=float(aligned[old & last].mean()-aligned[old & first].mean()),
        final_window_incumbent_minus_entrant=gap,
        final_window_gap_error=gap-float(truth[:32].mean()-truth[32:].mean()) if gap is not None else None,
        aligned_state_rmse=float(np.sqrt(np.mean((aligned-truth[graph.node_club])**2))),
        mean_paired_peak_difference=float(np.mean([r['paired_peak_difference'] for r in individual])),
        mean_selected_peak_minus_fixed_date=float(np.mean([r['selected_peak_minus_fixed_date'] for r in individual])),
        mean_selected_peak_error=float(np.mean([r['selected_peak_error'] for r in individual])),
        individual_incumbents=individual)


def main():
    out = ROOT/'results/temporal-sparse-probe.json'
    identity = dict(source_sha256=sha(__file__),
        protocol_sha256=sha(ROOT/'temporal_sparse_probe_protocol.md'),
        solver_source_sha256=sha(ROOT/'temporal_graph_solver.py'),
        link_source_sha256=sha(ROOT/'temporal_likelihood.py'))
    if out.exists():
        result = json.loads(out.read_text())
        if result['identity'] != identity:
            raise ValueError('sparse-probe resume identity mismatch')
    else:
        result = dict(identity=identity, expected=[], sampled=[],
                      release_approved=False, forecast_validation_done=False)
    specs = [dict(name='incumbents_only', incumbents_only=True),
        dict(name='equal_late', offset=0.), dict(name='weak_late'),
        dict(name='strong_late', offset=400.), dict(name='weak_early', entry=0)]
    for name, specifications in [('expected', specs),
            ('sampled', [dict(name=f'weak_late_{seed}', seed=seed) for seed in range(64100,64116)])]:
        done = {r['name'] for r in result[name]}
        for specification in specifications:
            spec = dict(specification)
            case = spec.pop('name')
            if case in done:
                continue
            arrays, truth, weeks = make_case(**spec)
            graph = SafeGraph(arrays)
            mean, fitted = fit(graph)
            row = dict(name=case, specification=spec, states=graph.n, matches=graph.m,
                       **fitted, **assess(graph, mean, truth, weeks))
            result[name].append(row)
            temporary = out.with_suffix('.json.tmp')
            temporary.write_text(json.dumps(result, indent=2)+'\n')
            temporary.replace(out)
            print(json.dumps({k:v for k,v in row.items() if k not in ('history','individual_incumbents')}), flush=True)
    metrics = ['incumbent_mean_shift','final_window_gap_error','aligned_state_rmse',
        'mean_paired_peak_difference','mean_selected_peak_minus_fixed_date','mean_selected_peak_error']
    summary = {}
    for metric in metrics:
        v = np.array([r[metric] for r in result['sampled']])
        summary[metric] = dict(mean=float(v.mean()), sd_across_runs=float(v.std(ddof=1)),
            monte_carlo_se_of_mean=float(v.std(ddof=1)/np.sqrt(len(v))),
            minimum=float(v.min()), maximum=float(v.max()))
    result['sampled_summary'] = summary
    result['status'] = 'completed'
    out.write_text(json.dumps(result, indent=2)+'\n')
    print(json.dumps(dict(status=result['status'], sampled_summary=summary)), flush=True)


if __name__ == '__main__':
    main()
