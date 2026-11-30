"""Fast zone computation for the backtest ONLY (variant project).

Semantics are a line-by-line port of the COPIED frozen engine.py
(compute_zones + select_zones, daily bars only) to numpy/plain lists.
The weekly-bars pass and the weekly_same_price display flag are skipped:
they do not affect zone selection or danger flags (verified by
equiv_test.py against the original engine on real data).

This file never changes zone rules; any divergence found by the equivalence
test means this file is wrong, not the frozen engine.
"""
import math

import numpy as np

SWING = 5
LOOKBACK = 500
NEAR_PCT = 0.03
FLIP_PCT = 0.005


def compute_atr(high, low, close):
    """ATR(14) — computed with the SAME pandas operations as
    engine.add_atr (Series arithmetic + rolling(14).mean()), so results
    are bit-identical. A from-scratch numpy rolling mean differs by ~1e-15
    and that flips knife-edge width/ATR comparisons (observed on 000155:
    12.98-12.41 vs ATR 0.57). high/low/close: float arrays (ascending)."""
    import pandas as pd
    h = pd.Series(np.asarray(high, dtype=float))
    l = pd.Series(np.asarray(low, dtype=float))
    c = pd.Series(np.asarray(close, dtype=float))
    prev_close = c.shift()
    tr = np.maximum(h - l, np.maximum(abs(h - prev_close), abs(l - prev_close)))
    return tr.rolling(14).mean().values


def swing_points_np(high, low, atr):
    """Replicates engine.swing_points on a windowed slice.
    Returns list of dicts: dir, price, idx (position in window), atr.
    Order: ascending idx; R before S at the same idx (as the original loop
    appends R first). Ties: a bar qualifies when its high/low EQUALS the
    window max/min (same as the original == comparison)."""
    n = len(high)
    rows = []
    if n <= 2 * SWING:
        return rows
    # rolling max/min over [i-5, i+5] via stride tricks-free loop over 11
    # offsets (vectorised, exact: max over the 11 values).
    hmax = np.full(n, -np.inf)
    lmin = np.full(n, np.inf)
    for k in range(-SWING, SWING + 1):
        hshift = np.full(n, -np.inf)
        lshift = np.full(n, np.inf)
        if k < 0:
            hshift[:k] = high[-k:]
            lshift[:k] = low[-k:]
        elif k > 0:
            hshift[k:] = high[:-k]
            lshift[k:] = low[:-k]
        else:
            hshift[:] = high
            lshift[:] = low
        hmax = np.maximum(hmax, hshift)
        lmin = np.minimum(lmin, lshift)
    for i in range(SWING, n - SWING):
        if high[i] == hmax[i]:
            rows.append({"dir": "R", "price": float(high[i]), "idx": i,
                         "atr": float(atr[i])})
        if low[i] == lmin[i]:
            rows.append({"dir": "S", "price": float(low[i]), "idx": i,
                         "atr": float(atr[i])})
    return rows


def _dedup_touches(touches):
    kept = []
    for t in touches:
        if not kept or (t["idx"] - kept[-1]["idx"]) >= 5:
            kept.append(t)
    return kept


def _py_max(values):
    """Python max() semantics over a list (NaN comparisons are False, so a
    leading NaN survives). values: non-empty list of floats."""
    best = values[0]
    for v in values[1:]:
        if v > best:
            best = v
    return best


def _validate_piece(closes, touches, direction):
    """touches: chrono-ordered list of touch dicts (idx/price/atr).
    closes: full window close array. Returns [zone] or []."""
    touches = _dedup_touches(touches)
    if len(touches) < 2:
        return []
    lo = min(t["price"] for t in touches)
    hi = max(t["price"] for t in touches)
    width = hi - lo
    atr_max = _py_max([t["atr"] for t in touches])
    # atr_last: atr of the touch with max date; touches are chrono-ordered
    # with unique idx, so the last touch in idx order is the latest.
    latest = max(touches, key=lambda t: t["idx"])
    atr_last = latest["atr"]
    if width > atr_last:
        srt = sorted(touches, key=lambda t: t["price"])
        gaps = [srt[i + 1]["price"] - srt[i]["price"]
                for i in range(len(srt) - 1)]
        k = gaps.index(max(gaps))
        out = []
        for piece in (srt[:k + 1], srt[k + 1:]):
            out.extend(_validate_piece(closes, piece, direction))
        return out
    first_i, last_i = touches[0]["idx"], touches[-1]["idx"]
    between = closes[first_i + 1:last_i]
    after = closes[last_i + 1:]
    if direction == "S":
        n_between = int((between < lo).sum())
        worst_between = float(between.min()) if len(between) else None
        n_after = int((after < lo).sum())
        worst_after = float(after.min()) if len(after) else None
    else:
        n_between = int((between > hi).sum())
        worst_between = float(between.max()) if len(between) else None
        n_after = int((after > hi).sum())
        worst_after = float(after.max()) if len(after) else None
    if n_between > 0:
        return []
    return [{"dir": direction, "lo": round(lo, 4), "hi": round(hi, 4),
             "width": round(width, 4), "atr_max": round(atr_max, 4),
             "touches": [{"idx": t["idx"], "price": round(t["price"], 4)}
                         for t in touches],
             "n_touches": len(touches),
             "first_idx": first_i, "last_idx": last_i,
             "breaks_between": n_between, "worst_between": worst_between,
             "breaks_after": n_after, "worst_after": worst_after}]


def _segments_for_direction(closes, pts, direction):
    """pts: list of swing dicts for one direction, in idx order.
    Mirrors engine._segments_for_direction exactly. The price sort MUST
    use pandas sort_values, exactly like the original: its quicksort tie
    order for equal prices affects grouping when the tied swings have
    different ATRs, and a stable sort gives different groups."""
    import pandas as pd
    order = list(pd.DataFrame(pts).sort_values("price").index)
    pts = [pts[i] for i in order]
    groups = []
    cur = [pts[0]]
    for row in pts[1:]:
        gmin = min(x["price"] for x in cur)
        if row["price"] - gmin <= row["atr"]:
            cur.append(row)
        else:
            groups.append(cur)
            cur = [row]
    groups.append(cur)

    segments = []
    for g in groups:
        chrono = sorted(g, key=lambda x: x["idx"])
        parts = [[chrono[0]]]
        for row in chrono[1:]:
            curp = parts[-1]
            plo = min(min(x["price"] for x in curp), row["price"])
            phi = max(max(x["price"] for x in curp), row["price"])
            between = closes[curp[-1]["idx"] + 1:row["idx"]]
            if direction == "S":
                broken = bool((between < plo).any())
            else:
                broken = bool((between > phi).any())
            if broken:
                parts.append([row])
            else:
                curp.append(row)
        for part in parts:
            touches = _dedup_touches(part)
            if len(touches) < 2:
                continue
            lo = min(t["price"] for t in touches)
            hi = max(t["price"] for t in touches)
            width = hi - lo
            atr_max = _py_max([t["atr"] for t in touches])
            latest = max(touches, key=lambda t: t["idx"])
            atr_last = latest["atr"]
            if width > atr_last:
                srt = sorted(touches, key=lambda t: t["price"])
                gaps = [srt[i + 1]["price"] - srt[i]["price"]
                        for i in range(len(srt) - 1)]
                k = gaps.index(max(gaps))
                for piece in (srt[:k + 1], srt[k + 1:]):
                    if len(piece) >= 2:
                        segments.extend(_validate_piece(closes, piece, direction))
                continue
            first_i, last_i = touches[0]["idx"], touches[-1]["idx"]
            between = closes[first_i + 1:last_i]
            after = closes[last_i + 1:]
            if direction == "S":
                n_between = int((between < lo).sum())
                worst_between = float(between.min()) if len(between) else None
                n_after = int((after < lo).sum())
                worst_after = float(after.min()) if len(after) else None
            else:
                n_between = int((between > hi).sum())
                worst_between = float(between.max()) if len(between) else None
                n_after = int((after > hi).sum())
                worst_after = float(after.max()) if len(after) else None
            if n_between > 0:
                continue
            segments.append({
                "dir": direction, "lo": round(lo, 4), "hi": round(hi, 4),
                "width": round(width, 4), "atr_max": round(atr_max, 4),
                "touches": [{"idx": t["idx"], "price": round(t["price"], 4)}
                            for t in touches],
                "n_touches": len(touches),
                "first_idx": first_i, "last_idx": last_i,
                "breaks_between": n_between, "worst_between": worst_between,
                "breaks_after": n_after, "worst_after": worst_after,
            })
    return segments


def _distance_to_zone(close, zone):
    if zone["lo"] <= close <= zone["hi"]:
        return 0.0, "inside"
    if zone["dir"] == "S":
        if close > zone["hi"]:
            return (close - zone["hi"]) / zone["hi"], "above"
        return (zone["lo"] - close) / zone["lo"], "crossed_below"
    if close < zone["lo"]:
        return (zone["lo"] - close) / zone["lo"], "below"
    return (close - zone["hi"]) / zone["hi"], "crossed_above"


def _select_zones(zones, close):
    """Mirrors engine.select_zones exactly."""
    supports, resistances = [], []
    flip_supports, flip_resistances = [], []
    for z in zones:
        z = dict(z)
        dist, pos = _distance_to_zone(close, z)
        z["distance"] = round(dist, 6)
        z["position"] = pos
        z["flipped"] = False
        z["crossed_edge"] = False
        ba = z["breaks_after"]
        if z["dir"] == "S":
            if pos == "above" or pos == "inside":
                if ba > 0 and close > z["hi"]:
                    continue
                supports.append(z)
            elif pos == "crossed_below":
                beyond = (z["lo"] - close) / z["lo"]
                if beyond > FLIP_PCT:
                    z["flipped"] = True
                    flip_resistances.append(z)
                else:
                    z["crossed_edge"] = True
                    supports.append(z)
        else:
            if pos == "below" or pos == "inside":
                if ba > 0 and close < z["lo"]:
                    continue
                resistances.append(z)
            elif pos == "crossed_above":
                beyond = (close - z["hi"]) / z["hi"]
                if beyond > FLIP_PCT:
                    z["flipped"] = True
                    flip_supports.append(z)
                else:
                    z["crossed_edge"] = True
                    resistances.append(z)

    def _void_inside(z):
        return z["breaks_after"] > 0 and z["position"] == "inside"
    supports = [z for z in supports if not _void_inside(z)]
    resistances = [z for z in resistances if not _void_inside(z)]
    for lst in (supports, resistances, flip_supports, flip_resistances):
        lst.sort(key=lambda z: z["distance"])
    return supports[:3], resistances[:3], flip_supports[:3], flip_resistances[:3]


def analyze_window(high, low, close):
    """high/low/close: full-history float arrays (ascending date).
    Uses the last LOOKBACK bars (engine.compute_zones does add_atr on the
    full frame, then tail(500)). Returns (supports, resistances,
    flipped_supports, flipped_resistances, close_last)."""
    atr_full = compute_atr(high, low, close)
    n = len(close)
    start = max(0, n - LOOKBACK)
    h = high[start:]
    l = low[start:]
    c = close[start:]
    a = atr_full[start:]
    sw = swing_points_np(h, l, a)
    zones = []
    for direction in ("S", "R"):
        pts = [p for p in sw if p["dir"] == direction]
        if pts:
            zones.extend(_segments_for_direction(c, pts, direction))
    close_last = float(c[-1])
    supports, resistances, fs, fr = _select_zones(zones, close_last)
    return supports, resistances, fs, fr, close_last


def danger_flags(high, low, close):
    """Returns (in_support_danger, in_resistance_danger,
    nearest_support_distance, nearest_resistance_distance) for the window
    ending at the last bar, mirroring build_record's flag logic."""
    supports, resistances, fs, fr, _ = analyze_window(high, low, close)
    # Rule change 2026-11-30 (same predicate as scan_a.build_record):
    # crossed-below intact support zones do not count toward danger.
    sup_all = [z for z in supports + fs
               if not (z.get("dir") == "S"
                       and z.get("position") == "crossed_below")]
    res_all = resistances + fr

    def nearest(zones):
        return min((z["distance"] for z in zones), default=None)
    nsd = nearest(sup_all)
    nrd = nearest(res_all)
    return (any(z["distance"] <= NEAR_PCT for z in sup_all),
            any(z["distance"] <= NEAR_PCT for z in res_all),
            nsd, nrd)
