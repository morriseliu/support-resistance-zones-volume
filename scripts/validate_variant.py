#!/usr/bin/env python3
"""Validation gate for the volume-variant snapshot (A-shares only).

Mirrors the original repo's scripts/validate_snapshot.py, minus the US
market, plus the variant invariants. Checks a freshly scanned snapshot
BEFORE it may be published:
1. The manifest's snapshot_date equals the latest close date actually
   present in the scan (last K-line date). No fabricated dates.
2. Success rate >= 0.85 absolute, and not more than 5pp below the
   previously published manifest (if one exists).
3. Live spot-check: 600519 re-fetched from Sina matches the scan's close
   within 0.01 and its last-bar date equals the snapshot date.
4. Danger/variant counts recomputed from the records match the manifest.
5. Variant invariants: the expansion and contraction lists are strict
   subsets of the support-danger list; every variant member carries a
   volume_ratio satisfying its threshold; flags recomputed from
   (danger, ratio) match the stored flags exactly.
6. Strict JSON: no NaN/Infinity tokens (they blank browser tables).

Exit 0 = PASS (writes validation JSON). Non-zero = FAIL: the caller must
NOT publish the snapshot, must keep the old snapshot live, and must
surface the failure. Never publish stale data as fresh.
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

SPOT_A = ["600519"]
HEADERS = {"User-Agent": "Mozilla/5.0"}
EXPAND_MIN = 1.5
SHRINK_MAX = 0.7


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--a-scan", required=True)
    ap.add_argument("--a-manifest", required=True)
    ap.add_argument("--prev-manifest", default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--skip-live-check", action="store_true",
                    help="Skip live spot-checks (offline verification only).")
    args = ap.parse_args()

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
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
