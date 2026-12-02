"""Extract current means and joint club uncertainty from the complete fitted match network."""
from pathlib import Path
import numpy as np
from compute import DRAWS,SEED,noise,fitted,save


def endpoints(through,work,output):
    a,teams,stamp,model,x,fisher,solver=fitted(through,work)
    last=np.r_[np.flatnonzero(np.diff(model.clubs)),model.n-1]
    first=np.r_[0,last[:-1]+1]
    counts=np.bincount(model.clubs[a["home"]],minlength=len(teams))+np.bincount(model.clubs[a["away"]],minlength=len(teams))
    full=np.r_[0.,x]
    draws=np.zeros((DRAWS,len(last)),dtype=np.float32)
    ck=output.with_suffix('.progress.npz');start=0
    if ck.exists():
        with np.load(ck) as z:
            if str(z['signature'])!=stamp:raise ValueError("Saved draws belong to another fit")
            start=int(z['done']);draws=z['draws']
    try:
        for j in range(start,DRAWS):
            rng=np.random.default_rng(np.random.SeedSequence([SEED,j]))
            v,_,_=solver.solve(noise(model,fisher,rng),tol=7e-8)
            draws[j]=np.r_[0.,v][last]
            if (j+1)%16==0:
                save(ck,signature=stamp,draws=draws,done=j+1)
                print('Current joint draws',j+1,flush=True)
        save(output,signature=stamp,through=through,teams=np.asarray([[c[1],c[2],c[3]] for c in teams]),
             mean=full[last],first_day=model.days[first],last_day=model.days[last],matches=counts,draws=draws)
        ck.unlink(missing_ok=True)
    finally:solver.close()


if __name__=='__main__':
    import sys
    endpoints(sys.argv[1],Path(sys.argv[2]),Path(sys.argv[3]))
