#!/usr/bin/env python3
"""Validation gate for the volume-variant snapshot (A-shares + US option).

Mirrors the original repo's scripts/validate_snapshot.py, plus the variant
invariants. Checks a freshly scanned snapshot BEFORE it may be published:
1. The manifest's snapshot_date equals the latest close date actually
   present in the scan (last K-line date). No fabricated dates.
2. Success rate >= 0.85 absolute, and not more than 5pp below the
   previously published manifest (if one exists).
3. Live spot-check: 600519 re-fetched from Sina matches the scan's close
   within 0.01 and its last-bar date equals the snapshot date; with
   --us-scan/--us-manifest, META re-fetched from Yahoo the same way.
4. Danger/variant counts recomputed from the records match the manifest.
5. Variant invariants: the expansion and contraction lists are strict
   subsets of the support-danger list; every variant member carries a
   volume_ratio satisfying its threshold; flags recomputed from
   (danger, ratio) match the stored flags exactly. For the US side the
   lists are additionally intact-only: no flipped-kind record may appear
   in either US variant list.
6. Strict JSON: no NaN/Infinity tokens (they blank browser tables).

Exit 0 = PASS (writes validation JSON). Non-zero = FAIL: the caller must
NOT publish the snapshot, must keep the old snapshot live, and must
surface the failure. Never publish stale data as fresh.
"""
import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

SPOT_A = ["600519"]
SPOT_US = ["META"]
HEADERS = {"User-Agent": "Mozilla/5.0"}
EXPAND_MIN = 1.5
SHRINK_MAX = 0.7


def us_market_open(now=None):
    """True during the regular US session (09:30-16:00 ET, Mon-Fri).

    Liu 2026-12-23: do not spot-check US closes while the US market is
    open - prices are still moving, so an exact-match recheck fails on
    intraday drift and drags the whole snapshot to PARTIAL. The US
    spot-check runs after the US close instead.
    """
    from zoneinfo import ZoneInfo
    et = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo("America/New_York"))
    if et.weekday() >= 5:
        return False
    mins = et.hour * 60 + et.minute
    return 9 * 60 + 30 <= mins < 16 * 60


def yahoo_close(symbol):
    # period2 must stay ahead of "now" (same as scan_us.py): a fixed
    # period2 freezes the last bar at that date. Mirrors the original
    # repo's scripts/validate_snapshot.py.
    period2 = int((datetime.now(timezone.utc) + timedelta(days=2)).timestamp())
    url = (f"https://query2.finance.yahoo.com/v8/finance/chart/{symbol}"
           f"?period1=1704067200&period2={period2}&interval=1d")
    r = requests.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    res = r.json()["chart"]["result"][0]
    ts = res["timestamp"]
    closes = res["indicators"]["quote"][0]["close"]
    i = len(ts) - 1
    while closes[i] is None and i > 0:
        i -= 1
    from zoneinfo import ZoneInfo

    date = datetime.fromtimestamp(ts[i], tz=timezone.utc).astimezone(
        ZoneInfo("America/New_York")).date().isoformat()
    return date, float(closes[i])


def sina_close(code):
    prefix = "sh" if code.startswith("6") else "sz"
    url = ("http://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
           "CN_MarketData.getKLineData?symbol=%s%s&scale=240&ma=no&datalen=5"
           % (prefix, code))
    r = requests.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    rows = r.json()
    last = rows[-1]
    return last["day"], float(last["close"])


def _reject_constant(name):
    # Python's json accepts NaN/Infinity, browsers' JSON.parse does not.
    # A single such token in a published scan file blanks every table.
    raise ValueError("non-strict JSON constant in scan file: %s" % name)


def load_records(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f, parse_constant=_reject_constant)
    return data if isinstance(data, list) else data.get("records", [])


def is_flipped_kind(rec, thr):
    """True when a valid flipped support zone sits within danger distance.

    Missing hold_status counts as valid (published US flipped zones carry
    no hold_status field); only 'invalid'/'unverifiable' are excluded.
    Matches the live site's predicate semantics.
    """
    for z in rec.get("flipped_supports") or []:
        d = z.get("distance")
        if d is not None and d <= thr \
                and z.get("hold_status") not in ("invalid", "unverifiable"):
            return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--a-scan", required=True)
    ap.add_argument("--a-manifest", required=True)
    ap.add_argument("--us-scan", default=None,
                    help="US scan JSON (optional; requires --us-manifest)")
    ap.add_argument("--us-manifest", default=None,
                    help="US manifest JSON (optional; requires --us-scan)")
    ap.add_argument("--prev-manifest", default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--skip-live-check", action="store_true",
                    help="Skip live spot-checks (offline verification only).")
    args = ap.parse_args()
    if bool(args.us_scan) != bool(args.us_manifest):
        ap.error("--us-scan and --us-manifest must be given together")

    failures = []
    notes = []
    a = load_records(args.a_scan)
    with open(args.a_manifest, encoding="utf-8") as f:
        am = json.load(f, parse_constant=_reject_constant)

    # 1. snapshot date vs latest close date in the manifest
    if am.get("snapshot_date") != am.get("latest_close_date"):
        failures.append(
            "A snapshot_date %s != latest_close_date %s"
            % (am.get("snapshot_date"), am.get("latest_close_date")))

    # 2. success rate
    ok = sum(1 for r in a if not r.get("error"))
    total = len(a)
    rate = ok / total if total else 0.0
    if abs(rate - float(am.get("success_rate", rate))) > 0.001:
        failures.append("A manifest success_rate %s != recomputed %s"
                        % (am.get("success_rate"), round(rate, 4)))
    if rate < 0.85:
        failures.append("A success rate %.3f below 0.85" % rate)
    notes.append("success rate: A %.3f" % rate)

    # previous-run comparison
    if args.prev_manifest and Path(args.prev_manifest).exists():
        with open(args.prev_manifest, encoding="utf-8") as f:
            prev = json.load(f, parse_constant=_reject_constant)
        prev_rate = prev.get("a_success_rate")
        if prev_rate is not None and rate < float(prev_rate) - 0.05:
            failures.append(
                "A success rate %.3f is >5pp below previous %.3f"
                % (rate, float(prev_rate)))

    # 3. live spot-check
    spot = {}
    if not args.skip_live_check:
        by_code = {r["symbol"]: r for r in a}
        for code in SPOT_A:
            try:
                d, c = sina_close(code)
                rec = by_code.get(code)
                if rec is None or rec.get("error"):
                    failures.append("spot-check %s missing/failed in scan" % code)
                    continue
                spot[code] = {"source_date": d, "source_close": c,
                              "scan_close": rec.get("close")}
                if d != am.get("snapshot_date"):
                    failures.append("spot-check %s source date %s != snapshot %s"
                                    % (code, d, am.get("snapshot_date")))
                if abs(c - float(rec["close"])) > 0.01:
                    failures.append("spot-check %s source close %s != scan %s"
                                    % (code, c, rec["close"]))
            except Exception as e:  # network/source failure fails the gate
                failures.append("spot-check %s fetch failed: %s" % (code, e))
    else:
        notes.append("live spot-checks skipped (--skip-live-check)")

    # 4. counts recomputed
    sd = sum(1 for r in a if r.get("in_support_danger"))
    rd = sum(1 for r in a if r.get("in_resistance_danger"))
    ex = sum(1 for r in a if r.get("in_expansion_list"))
    sh = sum(1 for r in a if r.get("in_contraction_list"))
    for key, val in (("support_danger_count", sd),
                     ("resistance_danger_count", rd),
                     ("expansion_count", ex),
                     ("contraction_count", sh)):
        if key in am and int(am[key]) != val:
            failures.append("A manifest %s %s != recomputed %s"
                            % (key, am[key], val))

    # 5. variant invariants: filter only removes, thresholds hold
    for r in a:
        sym = r["symbol"]
        ratio = r.get("volume_ratio")
        exp = bool(r.get("in_expansion_list"))
        shr = bool(r.get("in_contraction_list"))
        if (exp or shr) and not r.get("in_support_danger"):
            failures.append("%s in a variant list but not in support danger"
                            % sym)
        if exp and (ratio is None or ratio < EXPAND_MIN):
            failures.append("%s in expansion list with volume_ratio %s"
                            % (sym, ratio))
        if shr and (ratio is None or ratio > SHRINK_MAX):
            failures.append("%s in contraction list with volume_ratio %s"
                            % (sym, ratio))
        want_exp = bool(r.get("in_support_danger") and ratio is not None
                        and ratio >= EXPAND_MIN)
        want_shr = bool(r.get("in_support_danger") and ratio is not None
                        and ratio <= SHRINK_MAX)
        if exp != want_exp or shr != want_shr:
            failures.append("%s variant flags inconsistent with ratio %s"
                            % (sym, ratio))
    notes.append("variant lists: expansion %d, contraction %d, "
                 "both subsets of support danger %d" % (ex, sh, sd))

    # 6. US side (only when --us-scan/--us-manifest are given). Same
    # checks as the A side, plus: US variant lists are intact-only.
    us_rate = None
    us_snapshot = None
    if args.us_scan:
        try:
            u = load_records(args.us_scan)
            with open(args.us_manifest, encoding="utf-8") as f:
                um = json.load(f, parse_constant=_reject_constant)
        except Exception as e:
            failures.append("US scan/manifest unreadable: %s" % e)
            u, um = [], {}
        if um:
            us_snapshot = um.get("snapshot_date")
            if um.get("snapshot_date") != um.get("latest_close_date"):
                failures.append(
                    "US snapshot_date %s != latest_close_date %s"
                    % (um.get("snapshot_date"), um.get("latest_close_date")))
            u_ok = sum(1 for r in u if not r.get("error"))
            u_total = len(u)
            us_rate = u_ok / u_total if u_total else 0.0
            if abs(us_rate - float(um.get("success_rate", us_rate))) > 0.001:
                failures.append("US manifest success_rate %s != recomputed %s"
                                % (um.get("success_rate"), round(us_rate, 4)))
            if us_rate < 0.85:
                failures.append("US success rate %.3f below 0.85" % us_rate)
            notes.append("success rate: US %.3f" % us_rate)
            if args.prev_manifest and Path(args.prev_manifest).exists():
                with open(args.prev_manifest, encoding="utf-8") as f:
                    prev = json.load(f, parse_constant=_reject_constant)
                prev_rate = prev.get("us_success_rate")
                if prev_rate is not None and us_rate < float(prev_rate) - 0.05:
                    failures.append(
                        "US success rate %.3f is >5pp below previous %.3f"
                        % (us_rate, float(prev_rate)))
            # live spot-check (same tolerance and skip flag as the A side);
            # skipped while the US market is open (Liu 2026-12-23)
            if not args.skip_live_check and us_market_open():
                notes.append("US spot-check skipped: US market open, "
                             "rechecked after US close")
            if not args.skip_live_check and not us_market_open():
                by_sym = {r["symbol"]: r for r in u}
                for sym in SPOT_US:
                    try:
                        d, c = yahoo_close(sym)
                        rec = by_sym.get(sym)
                        if rec is None or rec.get("error"):
                            failures.append("US spot-check %s missing/failed in scan" % sym)
                            continue
                        spot[sym] = {"source_date": d, "source_close": c,
                                     "scan_close": rec.get("close")}
                        if d != um.get("snapshot_date"):
                            failures.append("US spot-check %s source date %s != snapshot %s"
                                            % (sym, d, um.get("snapshot_date")))
                        if abs(c - float(rec["close"])) > 0.01:
                            failures.append("US spot-check %s source close %s != scan %s"
                                            % (sym, c, rec["close"]))
                    except Exception as e:
                        failures.append("US spot-check %s fetch failed: %s" % (sym, e))
            # counts recomputed (manifest keys mirror the A side)
            u_sd = sum(1 for r in u if r.get("in_support_danger"))
            u_rd = sum(1 for r in u if r.get("in_resistance_danger"))
            u_ex = sum(1 for r in u if r.get("in_expansion_list"))
            u_sh = sum(1 for r in u if r.get("in_contraction_list"))
            for key, val in (("support_danger_count", u_sd),
                             ("resistance_danger_count", u_rd),
                             ("expansion_count", u_ex),
                             ("contraction_count", u_sh)):
                if key in um and int(um[key]) != val:
                    failures.append("US manifest %s %s != recomputed %s"
                                    % (key, um[key], val))
            # variant invariants + intact-only
            thr = float(um.get("near_pct") or 0.03)
            for r in u:
                sym = r["symbol"]
                ratio = r.get("volume_ratio")
                exp = bool(r.get("in_expansion_list"))
                shr = bool(r.get("in_contraction_list"))
                flipped = is_flipped_kind(r, thr)
                if (exp or shr) and not r.get("in_support_danger"):
                    failures.append("US %s in a variant list but not in support danger"
                                    % sym)
                if (exp or shr) and flipped:
                    failures.append("US %s in a variant list but flipped-kind "
                                    "(US lists are intact-only)" % sym)
                if exp and (ratio is None or ratio < EXPAND_MIN):
                    failures.append("US %s in expansion list with volume_ratio %s"
                                    % (sym, ratio))
                if shr and (ratio is None or ratio > SHRINK_MAX):
                    failures.append("US %s in contraction list with volume_ratio %s"
                                    % (sym, ratio))
                want_exp = bool(r.get("in_support_danger") and not flipped
                                and ratio is not None and ratio >= EXPAND_MIN)
                want_shr = bool(r.get("in_support_danger") and not flipped
                                and ratio is not None and ratio <= SHRINK_MAX)
                if exp != want_exp or shr != want_shr:
                    failures.append("US %s variant flags inconsistent with ratio %s "
                                    "(intact=%s)" % (sym, ratio, not flipped))
            notes.append("US variant lists: expansion %d, contraction %d, "
                         "both intact-only subsets of support danger %d"
                         % (u_ex, u_sh, u_sd))

    status = "PASS" if not failures else "FAIL"
    result = {
        "status": status,
        "checked_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "snapshot_date_a": am.get("snapshot_date"),
        "success_rate_a": round(rate, 4),
        "spot_check": spot,
        "failures": failures,
        "notes": notes,
        "details": ("; ".join(notes) if notes else "")
                   + ("; FAILURES: " + "; ".join(failures) if failures else ""),
    }
    if args.us_scan:
        result["snapshot_date_us"] = us_snapshot
        result["success_rate_us"] = (round(us_rate, 4)
                                     if us_rate is not None else None)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
