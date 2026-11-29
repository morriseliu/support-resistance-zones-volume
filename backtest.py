"""Backtest: original rule vs volume-expansion vs volume-contraction variants.

Frozen spec: SPEC_FROZEN_VARIANT_20261129.md (sections 3-5).
Reads Sina K-lines from this directory's own cache (data/bt_cache_a),
never the original project's files. Phases:

  scan      per-symbol, per-selection-date danger flags + volume ratios
            (fast_engine, verified equivalent to the frozen engine).
            Checkpointed JSONL; --resume skips finished symbols.
  simulate  three independent portfolio simulations from the scan history.
  validate  replays the paper test's two real days (2026-11-26/27) from the
            captured morning lists and compares against the ledger totals.
  all       scan + simulate.

Usage:
  python3 backtest.py --phase scan [--workers N] [--resume]
  python3 backtest.py --phase simulate
  python3 backtest.py --phase validate
"""
import argparse
import csv
import json
import math
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import fast_engine  # noqa: E402
import scan_a  # noqa: E402  (copied scanner: only its Sina fetcher is reused)

ORIG = Path.home() / "workspace/sr-levels"
CACHE_DIR = HERE / "data" / "bt_cache_a"
SCAN_PATH = HERE / "data" / "scan_history.jsonl"
RESULTS_PATH = HERE / "data" / "backtest_results.json"

START_CAPITAL = 2_000_000.0
SHARES = 100
TP_MULT = 1.05
SL_MULT = 0.97
VOL_WINDOW = 20
EXPAND_MIN = 1.5
SHRINK_MAX = 0.7
MIN_BARS = 250
SEL_START = "2026-05-29"
SEL_END = "2026-11-26"
LAST_DATE = "2026-11-27"


# ------------------------------------------------------------------ data

def fetch_history(code):
    """Fetch full Sina history (600 bars) into this project's cache."""
    symbol = ("sh" if code.startswith("6") else "sz") + code
    bars = scan_a.fetch_kline_sina(symbol, datalen=600)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with (CACHE_DIR / ("%s.csv" % code)).open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["date", "open", "high", "low", "close", "volume"])
        w.writeheader()
        for b in bars:
            w.writerow(b)
    return bars


def load_bars(code):
    """Returns list of (date, open, high, low, close, volume), ascending.
    Fetches from Sina if the cache is missing or ends before LAST_DATE."""
    path = CACHE_DIR / ("%s.csv" % code)
    bars = None
    if path.exists():
        with path.open(newline="", encoding="utf-8") as fh:
            bars = [(r["date"], float(r["open"]), float(r["high"]),
                     float(r["low"]), float(r["close"]), int(float(r["volume"])))
                    for r in csv.DictReader(fh)]
        bars.sort(key=lambda b: b[0])
        if bars and bars[-1][0] >= LAST_DATE:
            return bars
    fetched = fetch_history(code)
    if not fetched:
        raise RuntimeError("empty Sina fetch")
    return load_bars_no_fetch(code)


def load_bars_no_fetch(code):
    path = CACHE_DIR / ("%s.csv" % code)
    with path.open(newline="", encoding="utf-8") as fh:
        bars = [(r["date"], float(r["open"]), float(r["high"]),
                 float(r["low"]), float(r["close"]), int(float(r["volume"])))
                for r in csv.DictReader(fh)]
    bars.sort(key=lambda b: b[0])
    return bars


def universe_codes():
    codes = [ln.strip() for ln in
             (ORIG / "a_universe_codes.txt").read_text(encoding="utf-8").splitlines()
             if ln.strip()]
    return codes


def trading_calendar():
    """600519 bar dates = market trading days (the auto-date anchor)."""
    bars = load_bars("600519")
    return sorted({b[0] for b in bars if SEL_START <= b[0] <= LAST_DATE})


# ------------------------------------------------------------------ scan

def scan_stock(code, sel_dates):
    """Returns (code, [(date, danger, nsd, ratio), ...]) for eligible dates."""
    try:
        bars = load_bars(code)
    except Exception as exc:  # noqa: BLE001
        return code, [], "fetch_failed: %s" % exc
    if not bars:
        return code, [], "empty_bars"
    idx_of = {b[0]: i for i, b in enumerate(bars)}
    high = np.array([b[2] for b in bars], dtype=float)
    low = np.array([b[3] for b in bars], dtype=float)
    close = np.array([b[4] for b in bars], dtype=float)
    vol = np.array([b[5] for b in bars], dtype=float)
    out = []
    for d in sel_dates:
        i = idx_of.get(d)
        if i is None or i + 1 < MIN_BARS:
            continue
        danger, _, nsd, _ = fast_engine.danger_flags(
            high[:i + 1], low[:i + 1], close[:i + 1])
        ratio = None
        if i >= VOL_WINDOW:
            avg = float(vol[i - VOL_WINDOW:i].mean())
            ratio = float(vol[i] / avg) if avg > 0 else None
        out.append([d, bool(danger),
                    (None if nsd is None else round(float(nsd), 4)), ratio])
    return code, out, None


def phase_scan(workers, resume):
    codes = universe_codes()
    done = set()
    if resume and SCAN_PATH.exists():
        with SCAN_PATH.open(encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    done.add(json.loads(line)["symbol"])
    todo = [c for c in codes if c not in done]
    print("universe=%d todo=%d done=%d" % (len(codes), len(todo), len(done)),
          file=sys.stderr)
    calendar = trading_calendar()
    sel_dates = [d for d in calendar if SEL_START <= d <= SEL_END]
    print("selection dates=%d (%s..%s)" % (len(sel_dates), sel_dates[0], sel_dates[-1]),
          file=sys.stderr)
    SCAN_PATH.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if resume else "w"
    n_ok = n_fail = 0
    with SCAN_PATH.open(mode, encoding="utf-8") as out_fh, \
            ProcessPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(scan_stock, c, sel_dates): c for c in todo}
        for fut in as_completed(futs):
            code, days, err = fut.result()
            if err:
                n_fail += 1
                print("FAIL %s %s" % (code, err), file=sys.stderr)
                continue
            out_fh.write(json.dumps({"symbol": code, "days": days},
                                    ensure_ascii=False) + "\n")
            out_fh.flush()
            n_ok += 1
            if (n_ok + n_fail) % 100 == 0:
                print("scan progress %d/%d" % (n_ok + n_fail, len(todo)),
                      file=sys.stderr)
    print("scan done ok=%d fail=%d" % (n_ok, n_fail), file=sys.stderr)


# -------------------------------------------------------------- simulate

from decimal import Decimal, ROUND_HALF_UP


def _round_half_up_2dp(amount):
    return float((Decimal(str(amount)).quantize(Decimal("0.01"))
                  * Decimal("0.0003")).quantize(Decimal("0.01"),
                                                rounding=ROUND_HALF_UP))


def commission(amount):
    return 0.5 if amount <= 10000 else _round_half_up_2dp(amount)


def stamp_tax(amount):
    return _round_half_up_2dp(amount)


def build_lists():
    """Returns {variant: {date: [(symbol, nsd), ...]}} for the three
    variants, plus per-date subset assertions."""
    per_symbol = {}
    with SCAN_PATH.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                rec = json.loads(line)
                per_symbol[rec["symbol"]] = rec["days"]
    by_date = {}
    for sym, days in per_symbol.items():
        for d, danger, nsd, ratio in days:
            by_date.setdefault(d, []).append((sym, danger, nsd, ratio))
    variants = {"original": {}, "expansion": {}, "contraction": {}}
    for d, rows in by_date.items():
        orig = [(s, n) for s, danger, n, _ in rows if danger]
        exp = [(s, n) for s, danger, n, r in rows
               if danger and r is not None and r >= EXPAND_MIN]
        shr = [(s, n) for s, danger, n, r in rows
               if danger and r is not None and r <= SHRINK_MAX]
        assert set(s for s, _ in exp) <= set(s for s, _ in orig), d
        assert set(s for s, _ in shr) <= set(s for s, _ in orig), d

        def sort_key(item):
            s, n = item
            return (1, s) if n is None else (0, n, s)
        variants["original"][d] = sorted(orig, key=sort_key)
        variants["expansion"][d] = sorted(exp, key=sort_key)
        variants["contraction"][d] = sorted(shr, key=sort_key)
    return variants


def simulate(lists_by_date, bars_by_symbol, calendar):
    """Paper-test rules (frozen spec section 4). lists_by_date maps a
    selection (close) date to the ordered buy list for the NEXT trading
    day. Returns (metrics dict, daily totals list, trades list)."""
    cash = START_CAPITAL
    available = START_CAPITAL
    holdings = {}  # symbol -> dict(buy_date, buy_price, tp, sl)
    trades = []  # closed trades
    daily = []  # (date, total)
    prev_date = None
    for d in calendar:
        # Buys FIRST, at the open, against the pre-exit holdings set:
        # a name held from a prior day is skipped even if it is sold
        # later this same day (the paper test's 2026-11-27 settlement
        # proves this: 600095 was held, sold intraday, and NOT rebought).
        # Buys use `available` only; today's sale proceeds are not reused.
        if prev_date is not None and prev_date in lists_by_date:
            for sym, _nsd in lists_by_date[prev_date]:
                if sym in holdings:
                    continue
                bars = bars_by_symbol.get(sym)
                bar = bars.get(d) if bars else None
                if bar is None:
                    continue
                price = bar[1]
                cost = price * SHARES
                comm = commission(cost)
                if cost + comm > available:
                    continue
                available -= cost + comm
                cash -= cost + comm
                holdings[sym] = {"buy_date": d, "buy_price": price,
                                 "tp": price * TP_MULT, "sl": price * SL_MULT}
        # Exits during the day (holdings bought on an earlier trading day).
        for sym in list(holdings):
            h = holdings[sym]
            bars = bars_by_symbol.get(sym)
            bar = bars.get(d) if bars else None
            if bar is None:
                continue
            if h["buy_date"] >= d:
                continue
            _, o, hi, lo, _c, _v = bar
            sell_price = None
            sell_type = None
            if lo <= h["sl"] and hi >= h["tp"]:
                sell_price, sell_type = h["sl"], "SL"
            elif lo <= h["sl"]:
                sell_price, sell_type = h["sl"], "SL"
            elif hi >= h["tp"]:
                sell_price, sell_type = h["tp"], "TP"
            if sell_price is not None:
                gross = sell_price * SHARES
                comm = commission(gross)
                stamp = stamp_tax(gross)
                net = gross - comm - stamp
                cost = h["buy_price"] * SHARES
                buy_comm = commission(cost)
                trades.append({
                    "symbol": sym, "buy_date": h["buy_date"],
                    "sell_date": d, "buy_price": h["buy_price"],
                    "sell_price": sell_price, "sell_type": sell_type,
                    "pnl": round(net - cost - buy_comm, 2),
                })
                cash += net
                del holdings[sym]
        # end-of-day valuation (sale proceeds of today count in cash;
        # they were never added to `available` until tomorrow)
        total = cash
        for sym, h in holdings.items():
            bars = bars_by_symbol.get(sym)
            c = None
            if bars:
                for dd in reversed(calendar):
                    if dd <= d and dd in bars:
                        c = bars[dd][4]
                        break
            total += SHARES * (c if c is not None else h["buy_price"])
        daily.append([d, round(total, 2)])
        available = cash
        prev_date = d
    # final holdings at last close
    final_holdings = []
    for sym, h in holdings.items():
        bars = bars_by_symbol.get(sym)
        c = h["buy_price"]
        if bars:
            for dd in reversed(calendar):
                if dd in bars:
                    c = bars[dd][4]
                    break
        final_holdings.append({"symbol": sym, "buy_date": h["buy_date"],
                               "buy_price": h["buy_price"],
                               "last_close": c, "value": round(SHARES * c, 2)})
    final_total = daily[-1][1] if daily else START_CAPITAL
    closed = trades
    wins = sum(1 for t in closed if t["pnl"] > 0)
    peak = -math.inf
    max_dd = 0.0
    for _d, v in daily:
        peak = max(peak, v)
        if peak > 0:
            max_dd = min(max_dd, v / peak - 1)
    hold_days = []
    cal_index = {d: i for i, d in enumerate(calendar)}
    for t in closed:
        hold_days.append(cal_index[t["sell_date"]] - cal_index[t["buy_date"]])
    metrics = {
        "start_capital": START_CAPITAL,
        "final_total": final_total,
        "total_return": round(final_total / START_CAPITAL - 1, 6),
        "total_pnl": round(final_total - START_CAPITAL, 2),
        "buys": len(closed) + len(final_holdings),
        "closed_trades": len(closed),
        "wins": wins,
        "win_rate": round(wins / len(closed), 6) if closed else None,
        "open_holdings": len(final_holdings),
        "max_drawdown": round(max_dd, 6),
        "avg_hold_days": round(sum(hold_days) / len(hold_days), 2) if hold_days else None,
        "final_cash": round(cash, 2),
    }
    return metrics, daily, trades, final_holdings


def load_all_bars(codes):
    out = {}
    for code in codes:
        try:
            bars = load_bars_no_fetch(code)
        except (FileNotFoundError, KeyError, ValueError):
            continue
        if bars:
            out[code] = {b[0]: b for b in bars}
    return out


def phase_simulate():
    variants = build_lists()
    codes = universe_codes()
    bars_by_symbol = load_all_bars(codes)
    calendar = trading_calendar()
    results = {}
    for name, lists in variants.items():
        metrics, daily, trades, final_holdings = simulate(lists, bars_by_symbol, calendar)
        sizes = [len(v) for v in lists.values()]
        sizes_sorted = sorted(sizes)
        metrics["list_days"] = len(lists)
        metrics["list_median"] = sizes_sorted[len(sizes_sorted) // 2] if sizes_sorted else 0
        metrics["list_mean"] = round(sum(sizes) / len(sizes), 2) if sizes else 0
        metrics["list_max"] = max(sizes) if sizes else 0
        metrics["list_on_2026_11_27_surge"] = len(lists.get("2026-11-26", []))
        results[name] = {"metrics": metrics, "daily": daily,
                         "final_holdings": final_holdings,
                         "trades": trades}
        print(name, json.dumps(metrics, ensure_ascii=False), file=sys.stderr)
    RESULTS_PATH.write_text(json.dumps(results, ensure_ascii=False, indent=1),
                            encoding="utf-8")
    print("results written to %s" % RESULTS_PATH, file=sys.stderr)


# -------------------------------------------------------------- validate

def phase_validate():
    base = Path.home() / ("workspace/goals/support-and-resistance-zone-"
                          "model-daily-whole-market-scan/hidden_files/sr-paper-test")
    lists = {}
    for day in ("2026-11-26", "2026-11-27"):
        doc = json.loads((base / ("list-%s.json" % day)).read_text(encoding="utf-8"))
        lists[day] = [row["symbol"] for row in doc["list"]]
    codes = sorted({s for lst in lists.values() for s in lst})
    bars_by_symbol = load_all_bars(codes)
    # simulate the two days with the captured lists, in file order
    cash = START_CAPITAL
    available = START_CAPITAL
    holdings = {}
    trades = []
    calendar = ["2026-11-26", "2026-11-27"]
    prev = None
    for d in calendar:
        # buys at the open, against pre-exit holdings (see simulate())
        if d in lists:
            buys = 0
            for sym in lists[d]:
                if sym in holdings:
                    continue
                bar = bars_by_symbol[sym].get(d)
                if bar is None:
                    continue
                price = bar[1]
                cost = price * SHARES
                comm = commission(cost)
                if cost + comm > available:
                    continue
                available -= cost + comm
                cash -= cost + comm
                holdings[sym] = {"buy_date": d, "buy_price": price,
                                 "tp": price * TP_MULT, "sl": price * SL_MULT}
                buys += 1
            print("buys %s: %d" % (d, buys))
        # exits during the day
        for sym in list(holdings):
            h = holdings[sym]
            bar = bars_by_symbol[sym].get(d)
            if bar is None or h["buy_date"] >= d:
                continue
            _, _o, hi, lo, _c, _v = bar
            sp = st = None
            if lo <= h["sl"] and hi >= h["tp"]:
                sp, st = h["sl"], "SL"
            elif lo <= h["sl"]:
                sp, st = h["sl"], "SL"
            elif hi >= h["tp"]:
                sp, st = h["tp"], "TP"
            if sp is not None:
                gross = sp * SHARES
                cash += gross - commission(gross) - stamp_tax(gross)
                trades.append((sym, st))
                del holdings[sym]
        total = cash + sum(
            SHARES * bars_by_symbol[s][d][4] for s in holdings
            if d in bars_by_symbol[s])
        print("%s cash=%.2f holdings=%d total=%.2f" % (d, cash, len(holdings), total))
        available = cash
        prev = d
    from collections import Counter
    print("sells:", Counter(st for _s, st in trades), "n=", len(trades))
    print("ledger expects: 11-26 buys 520 sells 0 cash 503773.44; "
          "11-27 buys 149 sells 334 (TP 159 / SL 175) cash 1163931.03 "
          "holdings 335 total 2034763.03")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", choices=["scan", "simulate", "validate", "all"],
                    required=True)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--resume", action="store_true")
    args = ap.parse_args()
    t0 = time.time()
    if args.phase in ("scan", "all"):
        phase_scan(args.workers, args.resume)
    if args.phase in ("simulate", "all"):
        phase_simulate()
    if args.phase == "validate":
        phase_validate()
    print("elapsed %.1fs" % (time.time() - t0), file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
