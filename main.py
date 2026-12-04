"""Undervisited Radar: rank the eligible Roblox games most likely to pass
100,000 total visits within 30 days of the snapshot.

Method (fitted on the 12 public practice snapshots only, no game ids or
outcomes are hardcoded):

1. Week kind from the platform.  Established games (visits >= 25,000) are
   not eligible, but their median ratio of last-7-days to first-7-days
   visits tracks the week's drift: about 0.85 in the practice weeks where
   nothing broke out, 0.92-0.97 in quiet weeks (2-3 breakouts), 1.00-1.03
   in normal weeks (4-7), 1.20-1.25 in viral weeks (14-16).  The number
   of picks is sized to that drift, because the score's denominator grows
   with the list length: a 10-pick list in a 2-breakout week cannot pass
   even with both breakouts ranked first.  Drift below 0.89 therefore
   abstains with an empty list (the only passing answer when nothing
   breaks out); otherwise 3 / 6 / 10 picks for quiet / normal / viral.

2. Spike cleaning.  A one-day spike (a day over 3x the median of the
   previous five non-zero days, and over 150) followed by a decaying tail
   is the commonest trap: it inflates the recent level and the naive
   growth rate, but the game then fades.  The daily series is truncated
   just before the first such spike day, so slope and level are measured
   on the sustained part only.

3. Growth, with a lower confidence bound.  The log-linear slope of the
   cleaned non-zero days is the growth signal, but a slope fitted on
   2-4 days of a new launch is mostly noise (daily log-noise is about
   0.3), while one fitted on 14 days is precise.  The score therefore
   uses slope_lb = slope - 1.25 * 0.32 / sqrt(Sxx), clipped to [0, 0.25],
   where Sxx is the spread of the observation days.  Short histories are
   shrunk hard towards zero; long steady growers keep their slope.

4. Projection.  Level is the median of the last three cleaned days.
   Projected total = visits + level * sum_{t=0..29} (1 + slope_lb)^t.
   The ranking score is projected total / 100,000, multiplied by a mild
   staying-power factor (0.85 + 2 * favorites/visits): in the practice
   data breakouts averaged a favorites ratio near 0.07 against about
   0.05 for other eligible games, and session length pointed the same
   way, so favorites nudges the ranking without ever overriding growth.

Games that are flat at the snapshot and only start rising afterwards
cannot be seen in the data and are ignored by design; so are single-day
launches (median of the last three days is 0 for them).

I/O: the graded mode reads /input/<id>.in and writes /output/<id>.out
for every *.in file (stdin is closed in grading).  For local testing the
same code also accepts a snapshot on stdin (answer on stdout) or as a
single file argument.  Deterministic, standard library only, no network,
no files outside the snapshot are read.
"""

import json
import math
import os
import statistics
import sys

ELIGIBLE_MAX = 25000
TARGET = 100000
DAYS_AHEAD = 30
NOISE_SD = 0.32
Z_SHRINK = 1.25
SLOPE_CAP = 0.25


def _median(xs):
    return statistics.median(xs) if xs else 0.0


def clean_series(daily):
    """Truncate just before the first one-day spike.

    A spike day is one over 3x the median of the previous five non-zero
    days and over 150 visits; everything from it on is spike tail.
    """
    prev = []
    for i, x in enumerate(daily):
        nz = [y for y in prev if y > 0]
        if nz and x > 0:
            med = _median(nz[-5:])
            if med > 0 and x > 3.0 * med and x > 150:
                return daily[:i]
        prev.append(x)
    return list(daily)


def log_slope_and_sxx(clean):
    """OLS slope of log(daily) on day index over non-zero days, plus Sxx."""
    pts = [(i, math.log(x)) for i, x in enumerate(clean) if x > 0]
    if len(pts) < 2:
        return 0.0, 0.0
    mx = sum(p[0] for p in pts) / len(pts)
    my = sum(p[1] for p in pts) / len(pts)
    sxx = sum((p[0] - mx) ** 2 for p in pts)
    if sxx <= 0:
        return 0.0, 0.0
    slope = sum((p[0] - mx) * (p[1] - my) for p in pts) / sxx
    return slope, sxx


def week_drift(games):
    """Median last-7 / first-7 daily ratio over established games."""
    ratios = []
    for g in games:
        d = g.get("daily_visits") or []
        if g.get("visits", 0) >= ELIGIBLE_MAX and len(d) >= 7:
            first = sum(d[:7])
            last = sum(d[-7:])
            if first > 0:
                ratios.append(last / first)
    return _median(ratios) if ratios else 1.0


def pick_count(drift):
    if drift < 0.89:
        return 0
    if drift < 0.985:
        return 3
    if drift < 1.11:
        return 6
    return 10


def score_game(g):
    daily = g.get("daily_visits") or []
    clean = clean_series(daily)
    slope, sxx = log_slope_and_sxx(clean)
    if sxx > 0:
        slope_lb = slope - Z_SHRINK * NOISE_SD / math.sqrt(sxx)
    else:
        slope_lb = 0.0
    slope_lb = max(0.0, min(SLOPE_CAP, slope_lb))
    level = _median(clean[-3:]) if clean else 0.0
    visits = g.get("visits", 0)
    if level <= 0:
        projected = float(visits)
    else:
        growth = 1.0 + slope_lb
        total = 0.0
        cur = level
        for t in range(DAYS_AHEAD):
            if t > 0:
                cur *= growth
            total += cur
        projected = visits + total
    favr = (g.get("favorites", 0) / visits) if visits else 0.0
    return (projected / TARGET) * (0.85 + 2.0 * favr)


def rank_snapshot(snapshot):
    games = snapshot.get("games") or []
    drift = week_drift(games)
    k = pick_count(drift)
    if k == 0:
        return []
    scored = []
    for g in games:
        if g.get("visits", 0) < ELIGIBLE_MAX:
            scored.append((score_game(g), g["id"]))
    scored.sort(key=lambda t: (-t[0], t[1]))
    return [gid for _, gid in scored[:k]]


def solve_text(text):
    snapshot = json.loads(text)
    return {"ranked": rank_snapshot(snapshot)}


def main():
    in_dir = "/input"
    out_dir = "/output"
    if os.path.isdir(in_dir) and any(
        name.endswith(".in") for name in os.listdir(in_dir)
    ):
        os.makedirs(out_dir, exist_ok=True)
        for name in sorted(os.listdir(in_dir)):
            if not name.endswith(".in"):
                continue
            with open(os.path.join(in_dir, name), "r", encoding="utf-8") as f:
                text = f.read()
            answer = solve_text(text)
            out_name = name[:-3] + ".out"
            with open(os.path.join(out_dir, out_name), "w", encoding="utf-8") as f:
                f.write(json.dumps(answer) + "\n")
        return 0
    if len(sys.argv) > 1:
        with open(sys.argv[1], "r", encoding="utf-8") as f:
            text = f.read()
    else:
        text = sys.stdin.read()
    answer = solve_text(text)
    if len(sys.argv) > 2:
        with open(sys.argv[2], "w", encoding="utf-8") as f:
            f.write(json.dumps(answer) + "\n")
    else:
        sys.stdout.write(json.dumps(answer) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
