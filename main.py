#!/usr/bin/env python3
"""Undervisited Radar: rank the Roblox games most likely to pass 100,000
visits within 30 days of the snapshot.

How it is run: the grader mounts one case at a time under /input and
expects the answer under /output, so when /input holds .in files this
program processes each of them and writes the matching .out file.
For local use it also takes a snapshot file as its first argument
(writing the answer to the second argument, when given) or reads the
snapshot from stdin and prints the answer.  Python 3.13, standard
library only, deterministic, no network, nothing read from outside
the snapshot given.

How it works
------------
1.  Week type.  Established games (25,000 visits or more) show the
    platform's drift: the median, over those games, of second-half
    daily visits divided by first-half daily visits.  In the practice
    data that drift is about 0.85 in a week where nothing breaks out,
    0.92-0.97 in a quiet week, 1.00-1.03 in a normal week and 1.20-1.25
    in a viral week, so the shortlist is sized to it: 0, 3, 6 or 10
    picks.  An empty list is the only passing answer when nothing
    breaks out, and a long list dilutes the score whenever the number
    of breakouts is small, so the size matters as much as the order.

2.  Spike removal.  A single day far above the days before it is a
    one-day spike that fades, not growth.  A game's series is cut just
    before the first day that is both over 150 visits and over four
    times the median of the previous five non-zero days.

3.  Growth, discounted for short histories.  On the cleaned series
    (leading zeros, the days before release, dropped) a straight line
    is fitted to the log of daily visits.  The fitted slope is
    lowered by 1.25 standard errors (0.32 / sqrt(Sxx)) and clipped to
    the range 0 to 0.25, so a slope fitted on two or three days of a
    new launch is trusted far less than one fitted on a fortnight of
    steady growth, and a falling series is never projected to grow.

4.  Projection.  The game's current level is its most recent cleaned
    day; that level is grown at the discounted slope for 30 days and
    added to its total visits so far.  The projected total, as a
    fraction of 100,000, is the game's reach.  Only games whose
    projected total reaches at least 80% of 100,000 are picked at all:
    a pick below that is a guess whose cost, through the score's
    denominator, outweighs its chance.

5.  Staying power.  Games whose visits turn into favorites tend to
    keep their players, so the reach is weighted by
    (0.85 + 2 * favorites / visits) before ranking.

Nothing is hardcoded: no game id, name, creator or outcome is used.
"""

import json
import math
import os
import sys

ELIGIBLE_VISITS = 25000
TARGET_VISITS = 100000
HORIZON_DAYS = 30
MAX_PICKS = 10
MIN_REACH = 0.8


def _median(values):
    ordered = sorted(values)
    count = len(ordered)
    if count == 0:
        return 0.0
    middle = count // 2
    if count % 2:
        return float(ordered[middle])
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def _week_drift(games):
    """Median second-half / first-half daily visits of established games."""
    ratios = []
    for game in games:
        if game.get("visits", 0) < ELIGIBLE_VISITS:
            continue
        daily = game.get("daily_visits") or []
        half = len(daily) // 2
        if half == 0:
            continue
        first = sum(daily[:half])
        second = sum(daily[half:])
        if first > 0:
            ratios.append(second / first)
    return _median(ratios) if ratios else 1.0


def _pick_limit(drift):
    if drift < 0.89:
        return 0
    if drift < 0.985:
        return 3
    if drift < 1.10:
        return 6
    return MAX_PICKS


def _despiked(series):
    """Cut a daily series just before its first one-day spike."""
    kept = []
    for index, value in enumerate(series):
        earlier = [v for v in series[max(0, index - 5):index] if v > 0]
        if earlier and value > 150 and value > 4.0 * _median(earlier):
            break
        kept.append(value)
    return kept


def _projected_reach(game):
    """Projected 30-day total as a fraction of 100,000, or 0 if hopeless.

    Returns (rank_score, reach): rank_score folds in the favorites
    ratio, reach is the plain projected fraction.
    """
    daily = _despiked(game.get("daily_visits") or [])
    start = 0
    while start < len(daily) and daily[start] <= 0:
        start += 1
    series = daily[start:]
    if len(series) < 2:
        return 0.0, 0.0

    points = len(series)
    xs = list(range(points))
    ys = [math.log(max(v, 1)) for v in series]
    mean_x = sum(xs) / points
    mean_y = sum(ys) / points
    spread = sum((x - mean_x) ** 2 for x in xs)
    if spread <= 0:
        return 0.0, 0.0
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / spread
    # Discount the slope for how little history supports it.
    slope = slope - 1.25 * 0.32 / math.sqrt(spread)
    slope = max(0.0, min(0.25, slope))

    level = float(series[-1])
    if level <= 0:
        return 0.0, 0.0
    future = sum(level * math.exp(slope * day) for day in range(1, HORIZON_DAYS + 1))
    reach = (game.get("visits", 0) + future) / TARGET_VISITS
    visits = game.get("visits", 0)
    fav_ratio = (game.get("favorites", 0) / visits) if visits else 0.0
    return reach * (0.85 + 2.0 * fav_ratio), reach


def rank_games(snapshot):
    games = snapshot.get("games") or []
    limit = _pick_limit(_week_drift(games))
    if limit == 0:
        return []
    scored = []
    for game in games:
        if game.get("visits", 0) >= ELIGIBLE_VISITS:
            continue
        score, reach = _projected_reach(game)
        if reach < MIN_REACH:
            continue
        scored.append((score, str(game["id"])))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [game_id for _, game_id in scored[:limit]]


def _answer_for(text):
    snapshot = json.loads(text)
    return json.dumps({"ranked": rank_games(snapshot)}, ensure_ascii=False) + "\n"


def main(argv):
    input_dir, output_dir = "/input", "/output"
    if os.path.isdir(input_dir):
        names = [n for n in sorted(os.listdir(input_dir)) if n.endswith(".in")]
        if names:
            os.makedirs(output_dir, exist_ok=True)
            for name in names:
                with open(os.path.join(input_dir, name), encoding="utf-8") as handle:
                    text = handle.read()
                out_name = name[:-3] + ".out"
                with open(os.path.join(output_dir, out_name), "w", encoding="utf-8") as handle:
                    handle.write(_answer_for(text))
            return 0
    if len(argv) >= 1:
        with open(argv[0], encoding="utf-8") as handle:
            text = handle.read()
    else:
        text = sys.stdin.read()
    answer = _answer_for(text)
    if len(argv) >= 2:
        with open(argv[1], "w", encoding="utf-8") as handle:
            handle.write(answer)
    else:
        sys.stdout.write(answer)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
