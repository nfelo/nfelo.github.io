"""Selected full coupled Fisher uncertainty contrasts; no automatic approval."""
import argparse
import json
from pathlib import Path
import time
import numpy as np
from scipy.sparse.linalg import cg
from temporal_graph_solver import TemporalGraph
from network import sha

ROOT=Path(__file__).resolve().parent


def contrast_variance(operator,preconditioner,contrast):
    rhs=contrast[1:];norm=float(np.linalg.norm(rhs));start=time.monotonic();count=[0]
    if not norm:return dict(variance=0.,sd=0.,iterations=0,relative_residual=0.,seconds=0.)
    def progress(_):
        count[0]+=1
        if count[0]%80==0:print(json.dumps(dict(stage='uncertainty_cg',iteration=count[0],seconds=time.monotonic()-start)),flush=True)
    unit,info=cg(operator,rhs/norm,M=preconditioner,rtol=1e-10,atol=0.,maxiter=2000,callback=progress)
    residual=float(np.linalg.norm(operator@unit-rhs/norm))
    if info or residual>2e-8:raise ArithmeticError(f'uncertainty solve {info} {residual}')
    variance=float(rhs@unit*norm)
    if variance<0.:raise ArithmeticError('negative contrast variance')
    return dict(variance=variance,sd=float(np.sqrt(variance)),iterations=count[0],
        relative_residual=residual,seconds=time.monotonic()-start)


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--queries',type=Path,required=True)
    ap.add_argument('--output',type=Path,required=True);args=ap.parse_args()
    fit=json.loads((ROOT/'results/temporal-fit-full.json').read_text())
    if fit['status']!='converged':raise ValueError('fit incomplete')
    with np.load(ROOT/'results/temporal-input-full.npz',allow_pickle=False) as z:a={k:z[k].copy() for k in z.files}
    with np.load(ROOT/'results/temporal-fit-full.checkpoint.npz',allow_pickle=False) as z:
        mean=z['mean'].copy();metadata=json.loads(str(z['metadata']))
    assert metadata['signature']==fit['signature']
    graph=TemporalGraph(a);_,_,curvature=graph.likelihood(mean)
    operator=graph.operator(curvature);preconditioner=graph.preconditioner(curvature)
    specification=json.loads(args.queries.read_text())
    identity=dict(fit_signature=fit['signature'],queries_sha256=sha(args.queries),
        source_sha256=sha(__file__),solver_source_sha256=sha(ROOT/'temporal_graph_solver.py'))
    if args.output.exists():
        result=json.loads(args.output.read_text())
        if result['identity']!=identity:raise ValueError('uncertainty result identity mismatch')
    else:result=dict(identity=identity,results=[],
        interpretation='Numerically converged full inverse Fisher/penalty curvature contrasts. Not exact posterior credible intervals, not certified variance upper bounds, and not adjusted for selecting peaks.',
        release_approved=False)
    completed={r['id'] for r in result['results']}
    for q in specification['queries']:
        if q['id'] in completed:continue
        b=np.zeros(graph.n)
        for term in q['terms']:
            nodes=np.asarray(term['states'],dtype=int)
            if np.any(nodes<0) or np.any(nodes>=graph.n):raise ValueError('invalid state')
            np.add.at(b,nodes,float(term['weight'])/len(nodes))
        if abs(float(b.sum()))>1e-10:raise ValueError('uncertainty must concern a gauge-invariant contrast')
        estimate=float(b@mean);uncertainty=contrast_variance(operator,preconditioner,b)
        row=dict(q,estimate=estimate,**uncertainty);result['results'].append(row)
        temporary=args.output.with_suffix('.json.tmp');temporary.write_text(json.dumps(result,indent=2)+'\n');temporary.replace(args.output)
        print(json.dumps(row),flush=True)


if __name__=='__main__':main()
