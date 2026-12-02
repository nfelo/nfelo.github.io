"""Generate fixed-cutoff, 90-minute probabilities and score the played UEFA fixtures."""
import argparse
import csv
from pathlib import Path

import numpy as np

from compute import fitted, json_write
from replay import integrate
from ledger import NEW, digest


def write_rows(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def run(through, work, fixtures, output):
    if (through != "2026-10-25" or digest(NEW) != "644746756dffcfc169e4bffbc8b97152941bd14ac5e727962ef91334f0cd1e78"
            or digest(fixtures) != "86939c178fbf983617927306526c6919638c88a9ce2cf3d4ff1c5afd3a6f035e"):
        raise ValueError("Reproducing the dated packet requires its original reviewed database, date and fixture list")
    with fixtures.open(encoding="utf-8", newline="") as file:
        games = list(csv.DictReader(file))
    data, clubs, signature, model, x, _, solver = fitted(through, work)
    by_id = {club[1]: i for i, club in enumerate(clubs)}
    last = np.r_[np.flatnonzero(np.diff(model.clubs)), model.n - 1]
    tested, future, expected, actual, losses, briers = [], [], [], [], [], []
    try:
        for game in games:
            first, second = [by_id[game[side + "_id"]] for side in ("first", "second")]
            h, a = last[first], last[second]
            day = int(np.datetime64(game["day"], "D").astype(int))
            if game["day"] <= through or game["venue"] not in {"home", "neutral"}:
                raise ValueError("Invalid forecast origin or venue")
            b = model.contrasts(np.array([h]), np.array([a]), np.array([day])).toarray().ravel()
            u, _, residual = solver.solve(b, tol=2e-7)
            variance = float(b @ u + 60**2 * (2*day - model.days[h] - model.days[a]) / 365)
            mean = float(b @ x + (80 if game["venue"] == "home" else 0))
            p = integrate(mean, variance, 128)
            if residual >= 1e-6 or variance <= 0 or min(p) <= 0 or abs(sum(p)-1) > 1e-10:
                raise ArithmeticError("Invalid distribution")
            row = dict(ratings_through=through, day=game["day"], competition=game["competition"],
                       first=clubs[first][2], second=clubs[second][2], first_id=game["first_id"],
                       second_id=game["second_id"], venue=game["venue"], condition=game["condition"],
                       first_win_90=f"{p[0]:.10f}", draw_90=f"{p[1]:.10f}", second_win_90=f"{p[2]:.10f}")
            if game["condition"] != "played":
                future.append(dict(forecast_recorded="2026-11-29", **row))
                continue
            g1, g2 = int(game["first_goals"]), int(game["second_goals"])
            y = 0 if g1 > g2 else 2 if g1 < g2 else 1
            if (clubs[first][3] == "england") == (clubs[second][3] == "england"):
                raise ValueError("English sample must contain exactly one English club per match")
            pos = 0 if clubs[first][3] == "england" else 2
            exp = float(p[pos] + .5*p[1])
            obs = 1.0 if y == pos else .5 if y == 1 else 0.
            expected.append(exp)
            actual.append(obs)
            losses.append(float(-np.log(p[y])))
            briers.append(float(np.sum((p-np.eye(3)[y])**2)))
            tested.append(dict(**row, first_goals_90=g1, second_goals_90=g2,
                               english_expected=f"{exp:.10f}", english_actual=obs,
                               log_loss=f"{losses[-1]:.10f}", brier=f"{briers[-1]:.10f}"))
    finally:
        solver.close()
    output.mkdir(parents=True, exist_ok=True)
    write_rows(output/"NFElo_Intercontinental_Forecasts_2026-12.csv", future)
    write_rows(output/"NFElo_UEFA_England_2026-11.csv", tested)
    json_write(output/"november-summary.json",
               dict(ratings_through=through, training_games=len(data["home"]), signature=signature,
                    games=len(actual), wins=actual.count(1.), draws=actual.count(.5), losses=actual.count(0.),
                    result_points=sum(actual), expected_points=sum(expected),
                    observed_share=float(np.mean(actual)), forecast_share=float(np.mean(expected)),
                    log_loss=float(np.mean(losses)), brier=float(np.mean(briers))))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("through")
    p.add_argument("work", type=Path)
    p.add_argument("fixtures", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    run(args.through, args.work, args.fixtures, args.output)
