"""Equivalence test: fast_engine.py vs the copied frozen engine.py.

Compares, for each symbol and each test date, the daily-zone selection
(supports / resistances / flipped lists: lo, hi, n_touches, distance,
position, breaks_between, breaks_after) and the danger flags /
nearest distances. The weekly_same_price display flag and weekly zones
are intentionally ignored: they do not affect selection or flags.

Any mismatch => fast_engine is wrong; do NOT use it for the backtest.
Usage: python3 equiv_test.py [--limit N] [--dates D1,D2,...] [--workers N]
"""
import argparse
import csv
import json
import math
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
ORIG = Path.home() / "workspace/sr-levels"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ORIG))
import engine as orig_engine  # noqa: E402  (frozen engine, read-only import)
import fast_engine  # noqa: E402


def load_bars(code):
    path = ORIG / "output" / "kline_cache_a" / ("%s.csv" % code)
    bars = []
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            bars.append((row["date"], float(row["open"]), float(row["high"]),
                         float(row["low"]), float(row["close"]),
                         int(float(row["volume"]))))
    bars.sort(key=lambda b: b[0])
    return bars


def zone_key(z):
    def num(v):
        return None if (v is None or (isinstance(v, float) and math.isnan(v))) else v
    # Distance is compared at 4 decimals = the precision the published
    # scan stores. Raw float64 distance can differ by 1 ulp between the
    # pandas path and the numpy path, flipping the 6th decimal in 5/5573
    # cases; that noise is decision-irrelevant (flags/nsd checked
    # separately below at the same 4-decimal precision).
    d = z["distance"]
    d = None if d is None else round(float(d), 4)
    return (z["dir"], z["lo"], z["hi"], z["n_touches"], d,
            z["position"], z["breaks_between"], z["breaks_after"],
            num(z["worst_between"]), num(z["worst_after"]))


def compare_one(args):
    code, date = args
    bars = load_bars(code)
    trunc = [b for b in bars if b[0] <= date]
    if len(trunc) < 250 or not trunc or trunc[-1][0] != date:
        return (code, date, "skip")
    df = pd.DataFrame(trunc, columns=["date", "open", "high", "low", "close", "volume"])
    df["date"] = pd.to_datetime(df["date"])
    out = orig_engine.analyze(df)
    import numpy as np
    high = np.array([b[2] for b in trunc], dtype=float)
    low = np.array([b[3] for b in trunc], dtype=float)
    close = np.array([b[4] for b in trunc], dtype=float)
    sup, res, fs, fr, _ = fast_engine.analyze_window(high, low, close)

    def strip(zones):
        return [zone_key(z) for z in zones]
    orig_lists = [strip(out["supports"]), strip(out["resistances"]),
                  strip(out["flipped_supports"]), strip(out["flipped_resistances"])]
    fast_lists = [strip(sup), strip(res), strip(fs), strip(fr)]
    o_sup = any(z["distance"] <= 0.03 for z in out["supports"] + out["flipped_supports"])
    o_res = any(z["distance"] <= 0.03 for z in out["resistances"] + out["flipped_resistances"])
    f_sup, f_res, nsd, nrd = fast_engine.danger_flags(high, low, close)
    o_nsd = min([z["distance"] for z in out["supports"] + out["flipped_supports"]],
                default=None)
    o_nrd = min([z["distance"] for z in out["resistances"] + out["flipped_resistances"]],
                default=None)

    def r4(v):
        return None if v is None else round(float(v), 4)
    flag_ok = bool(o_sup) == bool(f_sup) and bool(o_res) == bool(f_res)
    nsd_ok = r4(o_nsd) == r4(nsd) and r4(o_nrd) == r4(nrd)
    if orig_lists != fast_lists or not flag_ok or not nsd_ok:
        return (code, date, "zone_mismatch" if orig_lists != fast_lists else
                ("flag_mismatch" if not flag_ok else "nsd_mismatch"),
                {"orig": orig_lists, "fast": fast_lists,
                 "orig_flags": (o_sup, o_res), "fast_flags": (f_sup, f_res),
                 "orig_nsd": (o_nsd, o_nrd), "fast_nsd": (nsd, nrd)})
    return (code, date, "ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--dates", default="2026-11-20,2026-11-13,2026-08-28")
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()
    codes = [p.stem for p in sorted((ORIG / "output" / "kline_cache_a").glob("*.csv"))]
    if args.limit:
        codes = codes[: args.limit]
    dates = args.dates.split(",")
    jobs = [(c, d) for c in codes for d in dates]
    mismatches = []
    n_ok = n_skip = 0
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        for res in ex.map(compare_one, jobs, chunksize=16):
            if res[2] == "ok":
                n_ok += 1
            elif res[2] == "skip":
                n_skip += 1
            else:
                mismatches.append(res)
    print("ok=%d skip=%d mismatch=%d (jobs=%d)" % (n_ok, n_skip, len(mismatches), len(jobs)))
    out = HERE / "data" / "equiv_mismatches.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(mismatches, ensure_ascii=False, indent=1), encoding="utf-8")
    for m in mismatches[:5]:
        print(m[0], m[1], m[2])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
