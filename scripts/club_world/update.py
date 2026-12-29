#!/usr/bin/env python3
"""Refresh the installed NFElo club site from its own exported match feed."""
import argparse
import contextlib
import csv
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parent
os.environ['OPENBLAS_NUM_THREADS']='1'
os.environ['OMP_NUM_THREADS']='1'
# The peak comparison changed between these releases. The underlying club fit,
# its current-state draws and the dated regional calibration are compatible.
PEAK_REVISIONS = {
    ('2c4c35f27a00b598967e4d3c58f009957340b7d0b230805e4db3be592bc696db',
     '91291b89c0362cbbba1db9bbf66fa28b2bcb80d74feb3f6f379d7ee8ea1c78c5'),
    # Largest robust group first. Only the historical eligibility and export changed.
    ('c148ca2cd3361ffc5825878264949203b6d22c317c08e7965aca148f9b87ab08',
     '2912fe253ccc6f4c4362341e2d0cf605789bbb55c40dae1112d86f97c351b78c'),
}


# These two builds differ only in displayed cup divisions. The league rows,
# fitted inputs, eligibility and peak definitions are identical.
DIVISION_REVISION = (
    'a7c718674798fce3010305601a2d3ea535327ec625f79731423387d4da3bf532',
    'a0b59382321c95666e664d43e0c68dc35e95c8c38fd26d521bede7cb0cc3e3e9',
)


def compatible_export(previous, current):
    return previous == current or (previous, current) == DIVISION_REVISION


def compatible_state(previous, current):
    # Peak-only revisions may reuse estimates and calibration, but not peak exports.
    return compatible_export(previous, current) or (previous, current) in PEAK_REVISIONS


def paths(data):
    os.environ['NFELO_CLUB_DATA_DIR']=str(data.resolve())
    for directory in ('peakcode','identity_repair/intercontinental','identity_repair','nfelo_review/club_network_research'):
        sys.path.insert(0,str(ROOT/directory))


def sha(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()


def model_key():
    files=[ROOT/'club_lineage.py',ROOT.parent/'v10/reviewed_teams.json',ROOT.parent/'v10/brazil_2026.json',ROOT/'seed/state.npz',ROOT/'world_model.py',ROOT/'region_fit.py',ROOT/'ledger_sync.py',ROOT/'division_history.py',ROOT/'overlay/manifest.json',
           ROOT/'evidence/calibration-history.json',ROOT/'evidence/decision.json',
           ROOT/'evidence/december-original.csv',ROOT/'identity-labels.json',ROOT/'evidence/americas-returns.json']
    files += [ROOT/'history_import.py', *(ROOT/'history').glob('*.csv')]
    for folder in ('peakcode','identity_repair','nfelo_review'):
        files.extend(p for p in (ROOT/folder).rglob('*') if p.suffix in ('.py','.c','.json'))
    return hashlib.sha256(''.join(f'{p.relative_to(ROOT.parent)} {sha(p)}\n' for p in sorted(files)).encode()).hexdigest()


def compiled(cache):
    if (location:=os.environ.get('NFELO_CHOLMOD')) and Path(location).is_file():return
    src=ROOT/'identity_repair/regional_cholmod_ordered.c'
    lib=cache/('cholmod-'+sha(src)[:12]+'.so')
    if not lib.is_file():
        temp=lib.with_suffix('.tmp.so')
        subprocess.run([os.environ.get('CC','cc'),'-O3','-fPIC','-shared','-I/usr/include/suitesparse',
                        str(src),'-lcholmod','-o',str(temp)],check=True)
        temp.replace(lib)
    os.environ['NFELO_CHOLMOD']=str(lib)


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def verified_snapshot(candidate):
    if candidate is None or not (candidate/'generation.json').is_file():return None
    d=read(candidate/'generation.json')
    for name in ('state.npz','calibration-history.json','peak-records.json','peak-summary.json','NFElo_Historical_Club_Peaks.html','historical-peaks.csv'):
        if d.get('files',{}).get(name)!=sha(candidate/name):raise ValueError('Snapshot differs: '+str(candidate/name))
    if 'league_feed_sha256' in d and sha(candidate/'league-forecasts.json')!=d['league_feed_sha256']:
        raise ValueError('League forecast archive differs from the published generation')
    return d


def package_fit(fit, dest, through):
    import numpy as np
    from export import rows_from_fit, write_csv, render, RULES
    from site_records import stage
    from ledger_sync import write_json
    dest.mkdir(parents=True,exist_ok=True)
    with np.load(fit/'current.npz',allow_pickle=False) as z:
        if str(z['through'])!=through:raise ValueError('Current fit date mismatch')
        with np.load(fit/'means.npz',allow_pickle=False) as means:
            if str(z['signature'])!=str(means['signature']):raise ValueError('Historical and current fits differ')
        np.savez_compressed(dest/'state.npz',**{k:z[k] for k in z.files})
    summary,rows=rows_from_fit(fit)
    labels=read(ROOT/'identity-labels.json')
    for r in rows:
        r['club']=labels.get(r['club_id'],r['club'])
        r['opponent']=labels.get(r['opponent_id'],r['opponent'])
    write_csv(dest/'historical-peaks.csv',rows)
    peak_csv=dest/'historical-peaks.csv'
    peak_csv.write_bytes(peak_csv.read_bytes().replace(b'\r\n',b'\n'))
    render(summary,rows,dest)
    write_json(dest/'peak-summary.json',summary)
    blank=dest/'empty-records.json';blank.write_text('{"peaks":[],"definitions":{"peaks":{}}}')
    staged=dest/'peak-records.json';stage(blank,staged,rows,RULES,limit=None);blank.unlink()
    record=read(staged);write_json(staged,dict(peaks=record['peaks'],rules=RULES))


def render_cached_peaks(world, snapshot):
    from export import render
    from ledger_sync import write_json

    numeric = ('rank', 'matches_at_peak', 'goals_for', 'goals_against',
               'international_matches_730d', 'international_opponents_730d')
    with (world/'historical-peaks.csv').open(encoding='utf-8', newline='') as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        for field in numeric:
            row[field] = int(row[field])
    render(read(world/'peak-summary.json'), rows, world)
    name = 'NFElo_Historical_Club_Peaks.html'
    snapshot['files'][name] = sha(world/name)
    write_json(world/'generation.json', snapshot)


def generation(dest, sync, history, missing):
    from ledger_sync import write_json
    write_json(dest/'calibration-history.json',history)
    write_json(dest/'calibration-holds.json',missing)
    write_json(dest/'ledger-report.json',sync)
    files=['state.npz','calibration-history.json','peak-records.json','peak-summary.json','NFElo_Historical_Club_Peaks.html','historical-peaks.csv']
    header=dict(model=model_key(),upstream=sync['upstream'],overlay=sync['overlay'],through=sync['through'],files={n:sha(dest/n) for n in files})
    write_json(dest/'generation.json',header)
    return header


def bundle_lock(path):
    path.parent.mkdir(parents=True,exist_ok=True)
    file=path.open('a+');fcntl.flock(file,fcntl.LOCK_EX);return contextlib.closing(file)


def republish_profiles(site, bundle):
    """Upgrade an existing Pages export using its verified, already-fitted ratings."""
    from ledger_sync import build, verified_parts, write_json
    from presentation import publish
    from world_model import Current, adjusted, roster

    world = site / 'world'
    release = verified_snapshot(world)
    if not release:
        raise ValueError('Missing regional club rating snapshot')
    with tempfile.TemporaryDirectory() as work:
        db = Path(work) / 'reviewed.duckdb'
        sync = build(bundle, db)
        if any(sync[k] != release[k] for k in ('upstream', 'overlay', 'through')):
            raise ValueError('Club match history differs from the published ratings generation')
        files, _, _ = verified_parts(bundle)
        state = Current(world / 'state.npz')
        if state.through != sync['through']:
            raise ValueError('Rating cutoff differs from the reviewed results')
        history = read(world / 'calibration-history.json')
        offsets, covariance = adjusted(history, state.through, True)
        from league_layer import apply
        clubs=roster(db)
        state=apply(world,db,state,clubs,[(world,release),(ROOT/'seed',verified_snapshot(ROOT/'seed'))])
        publish(site, world, state, clubs, history, offsets, covariance, sync, db, files)
        write_json(world / 'ledger-report.json', sync)


def swap(temp, target):
    backup=target.with_name('.'+target.name+'-world-previous')
    if target.exists():
        if backup.exists():shutil.rmtree(backup)
        target.rename(backup)
    try:temp.rename(target)
    except BaseException:
        if backup.is_dir() and not target.exists():backup.rename(target)
        raise
    if backup.exists():shutil.rmtree(backup)


def run(repo, out, work, previous, workers):
    from ledger_sync import verified_parts,build,write_json
    from world_model import Current, adjusted,refresh_history,roster
    from presentation import publish
    if not read(ROOT/'evidence/decision.json')['calibrated_selected']:
        raise ValueError('This model has not passed the published selection rule')
    source=repo/'public/clubs'; upstream=repo/'club-state'
    if out!=source and (out.is_relative_to(source) or source.is_relative_to(out)):raise ValueError('Choose a separate staging directory')
    if out.is_dir() and not (out/'data/records.json').is_file():raise ValueError('Destination is not a club site')
    if not (source/'clubs.js').is_file():raise ValueError('Missing source club site')
    source_parts,source_key,_=verified_parts(upstream)
    model=model_key(); root=work/(source_key[:24]+'-'+model[:16])
    db=root/'data/club-matches-cups.duckdb';log=root/'ledger.json';root.mkdir(parents=True,exist_ok=True)
    if log.is_file() and db.is_file() and read(log)['database_sha256']==sha(db):
        sync=read(log)['sync']
    else:
        sync=build(upstream,db);write_json(log,{'database_sha256':sha(db),'sync':sync})
    paths(db.parent)
    candidates=[]
    for p in (previous,out/'world',source/'world',ROOT/'seed'):
        if p and p not in [v[0] for v in candidates]:
            g=verified_snapshot(p)
            if g is not None:candidates.append((p,g))
    eligible=[(p,g) for p,g in candidates if compatible_export(g['model'],model)]
    matched=next((p for p,g in eligible if g['upstream']==source_key and g['overlay']==sync['overlay']),None)
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent,prefix='.world-build-') as tmp:
        stage=Path(tmp)/'clubs'
        shutil.copytree(source,stage,ignore=lambda directory,names: {'world'} if Path(directory)==source else set())
        browser=stage/'clubs.js'
        if '/* NFElo regional club release */' in browser.read_text(encoding='utf-8'):
            shutil.copyfile(repo/'scripts/v10/assets/clubs/clubs.js',browser)
        world=stage/'world';world.mkdir()
        if matched:
            gen=read(matched/'generation.json')
            gen['model']=model
            for n in [*gen['files'],'calibration-holds.json']:
                if n!='NFElo_Historical_Club_Peaks.html':
                    shutil.copy2(matched/n,world/n)
            render_cached_peaks(world,gen)
            write_json(world/'ledger-report.json',sync)
            history=read(world/'calibration-history.json')
        else:
            compiled(work)
            from compute import states
            from eligibility import rank
            fit=root/'fit';fit.mkdir(exist_ok=True)
            if not (fit/'deviations.npz').is_file():states(sync['through'],fit)
            if not (fit/'selected.json').is_file():rank(sync['through'],fit,workers)
            package_fit(fit,world,sync['through'])
            prior=[(p,g) for p,g in candidates if g['through']<=sync['through']
                   and compatible_state(g['model'],model)]
            best=max(prior,key=lambda pg:pg[1]['through'])[0] if prior else None
            same_inputs=next((p for p,g in prior if g['upstream']==source_key
                              and g['overlay']==sync['overlay'] and g['through']==sync['through']),None)
            if same_inputs:
                shutil.copyfile(same_inputs/'state.npz',world/'state.npz')
                history=read(same_inputs/'calibration-history.json')
                missing=read(same_inputs/'calibration-holds.json')
            else:
                archived=read(ROOT/'evidence/calibration-history.json')
                # Keep the original validation sample immutable. Additional
                # contrasts were fitted at the same pre-tournament origins.
                keys=tuple(archived[0])
                verified=set(sync['identities']['verified_historical_returns'])
                archived.extend({k:r[k] for k in keys} for r in read(ROOT/'evidence/americas-returns.json')
                                if r['match_id'] in verified)
                history,missing=refresh_history(db,archived,read(best/'calibration-history.json') if best else [],
                                                Current(best/'state.npz') if best else None)
            generation(world,sync,history,missing)
        for f in (ROOT/'evidence').iterdir():
            if f.is_file() and f.name!='calibration-history.json':shutil.copyfile(f,world/f.name)
        current=Current(world/'state.npz')
        if current.through!=sync['through']:raise ValueError('Rating cutoff differs from result feed')
        off,cov=adjusted(history,current.through,True)
        from league_layer import apply
        clubs=roster(db)
        current=apply(world,db,current,clubs,candidates)
        info=publish(stage,world,current,clubs,history,off,cov,sync,db,source_parts)
        from prospective import publish as collect_forecasts
        collect_forecasts(stage,[previous,out/'world',source/'world'],current,clubs,off,cov,db)
        from trends import publish_trends
        compiled(work)
        with tempfile.TemporaryDirectory(dir=root, prefix='movement-') as temp:
            publish_trends(stage, db, Path(temp))
        from standalone import render
        render(stage)
        write_json(world/'status.json',dict(**info,through=current.through,retained=sync['matches'],
                  fit_matches=int(current.matches.sum()//2),calibration_matches=len(history),offsets=off.tolist()))
        # The changed files enter the club updater's existing single commit only after the stage succeeds.
        swap(stage,out)
        return dict(**info,through=current.through,retained=sync['matches'],fit_source='reused' if matched else 'rebuilt')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--republish-profiles',type=Path,help='Upgrade the profiles of an existing fitted club export')
    parser.add_argument('--repo',type=Path,default=Path('.'));parser.add_argument('--stage',type=Path)
    parser.add_argument('--work',type=Path);parser.add_argument('--previous',type=Path);parser.add_argument('--workers',type=int,default=2)
    a=parser.parse_args();repo=a.repo.resolve();out=(a.stage or repo/'public/clubs').resolve()
    if a.republish_profiles:
        republish_profiles(a.republish_profiles.resolve(), repo/'club-state')
        return
    work=(a.work or repo/'.club-cache/club-world').resolve()
    if not 1<=a.workers<=8:parser.error('workers must be between 1 and 8')
    with bundle_lock(repo/'.club-cache/club-world'/('world-target-'+hashlib.sha256(str(out).encode()).hexdigest()[:20]+'.lock')):
        backup=out.with_name('.'+out.name+'-world-previous')
        if not out.exists() and backup.is_dir():backup.rename(out)
        with bundle_lock(work/'update.lock'):
            print(json.dumps(run(repo,out,work,a.previous.resolve() if a.previous else None,a.workers),indent=2))


if __name__=='__main__':main()
