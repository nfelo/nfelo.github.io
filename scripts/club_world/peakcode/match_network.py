"""Which clubs can be compared across leagues on a given playing date?"""
import ctypes
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile

import duckdb
import numpy as np

WINDOW = 730
# A club in another association can share a domestic league. Such games connect
# the two opponents but do not count as international tournament appearances.
INTERNATIONAL = """h.country <> a.country AND
    (m.kind IN ('global','intercontinental','continental') OR
     (m.kind='super_cup' AND m.cross_border AND
      m.competition IN ('Recopa Sudamericana','UEFA Super Cup','CAF Super Cup')))"""


def native(work):
    source = Path(__file__).with_suffix('.c')
    key = hashlib.sha256(source.read_bytes()).hexdigest()[:16]
    target = work / ('match-network-' + key + '.so')
    if not target.is_file():
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            built = Path(tmp) / 'network.so'
            subprocess.run([os.environ.get('CC', 'cc'), '-O3', '-std=c99', '-fPIC',
                            '-shared', str(source), '-o', str(built)], check=True)
            built.replace(target)
    solve = ctypes.CDLL(str(target.resolve())).world_support
    i32 = np.ctypeslib.ndpointer(dtype=np.int32, ndim=1, flags='C_CONTIGUOUS')
    u8 = np.ctypeslib.ndpointer(dtype=np.uint8, flags='C_CONTIGUOUS')
    solve.argtypes = [ctypes.c_int] * 5 + [i32, i32, i32, i32, u8, i32, u8]
    solve.restype = ctypes.c_int
    return solve


def support(work, n, dates, day, home, away, interregional, window=WINDOW):
    dates, day, home, away = [np.ascontiguousarray(x, dtype=np.int32)
                              for x in (dates, day, home, away)]
    interregional = np.ascontiguousarray(interregional, dtype=np.uint8)
    if (window < 1 or n < 1 or not (day.shape == home.shape == away.shape == interregional.shape)
            or np.any(day[1:] < day[:-1]) or np.any(dates[1:] <= dates[:-1])
            or np.any(home == away) or np.any(home < 0) or np.any(away < 0)
            or np.any(home >= n) or np.any(away >= n)):
        raise ValueError('Invalid dated match network')
    result = np.zeros((len(dates), (n+7)//8), dtype=np.uint8)
    if day.size == 0 or interregional.sum() < 2:
        return result
    keys = np.minimum(home, away).astype(np.int64)*n + np.maximum(home, away)
    pairs, idx = np.unique(keys, return_inverse=True)
    left, right = (np.ascontiguousarray(p, dtype=np.int32) for p in divmod(pairs,n))
    failure = native(work)(n, len(pairs), len(day), len(dates), window, left, right,
                           day, np.ascontiguousarray(idx, dtype=np.int32), interregional, dates, result)
    if failure:
        raise MemoryError('Unable to allocate the historical match network')
    return result


def ledger_games(database, clubs, through):
    # The solver's connected component uses these exact integer IDs in the reviewed database.
    ids = np.array([r[0] for r in clubs], dtype=np.int32)
    with duckdb.connect(str(database), read_only=True) as db:
        data = db.execute(f"""
            SELECT m.day, m.home, m.away,
                   ({INTERNATIONAL}) AND h.strength_region <> a.strength_region AS interregional
            FROM cup_matches_for_rating m
            JOIN clubs_for_rating h ON m.home=h.club JOIN clubs_for_rating a ON m.away=a.club
            WHERE m.day <= ? ORDER BY m.day,m.match_id""", [through]).fetchnumpy()
    size = max(int(ids.max()), int(data['home'].max()), int(data['away'].max())) + 1
    remap = np.full(size,-1,dtype=np.int32)
    remap[ids] = np.arange(len(ids), dtype=np.int32)
    h, a = remap[data['home']], remap[data['away']]
    keep = (h >= 0) & (a >= 0)
    day = data['day'].astype('datetime64[D]').astype(np.int32)
    return day[keep], h[keep], a[keep], data['interregional'][keep]


def members(bits, indices):
    return ((bits[indices >> 3] >> (indices & 7)) & 1).astype(bool)
