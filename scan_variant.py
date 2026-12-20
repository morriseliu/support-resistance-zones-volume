#!/usr/bin/env python3
"""Daily variant scan: original A-share scan + volume-filter annotation.

Runs the copied frozen scanner (scan_a.py, byte-identical to the original
repo's scanner) and then annotates every record with the frozen volume
rule from SPEC_FROZEN_VARIANT_20261129.md sec.3. Only the annotation is
new: zone construction, danger flags and all other record fields are
produced by the copied original code, untouched.

Benchmark date discipline (same as the original): --auto-date takes the
benchmark from sh600519's last Sina daily bar, i.e. the latest trading
day decided by the data itself. No date is ever invented: on a market
holiday the last bar is the previous trading day and the scan re-scans
that day; the publish step only marks "new danger" when the benchmark
date advances. Never publish a snapshot whose date is not backed by
bars (the validation gate enforces this).

Volume rule (frozen, sec.3):
  R = V_t / mean(V_{t-20..t-1}) from the truncated K-line cache
      (bars <= benchmark date, written by the copied scanner).
  expansion:   in_support_danger AND R >= 1.5
  contraction: in_support_danger AND R <= 0.7
  Fewer than 20 prior bars -> volume_ratio null, in neither variant list.

Usage (mirrors the original workflow step):
  python3 scan_variant.py --auto-date --universe-source tencent_live \
      --out-dir refresh_out/a --kline-dir refresh_out/kline/a
All scan_a.py options are passed through unchanged.
"""
import argparse
import csv
import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import scan_a  # noqa: E402  (copied frozen scanner, read-only use)

VOL_WINDOW = 20
EXPAND_MIN = 1.5
SHRINK_MAX = 0.7
SPEC_REF = "SPEC_FROZEN_VARIANT_20261129.md sec.3"


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="A-share SR volume-variant scan")
    p.add_argument("--date", default=None,
                   help="benchmark date YYYY-MM-DD (default 2026-11-20)")
    p.add_argument("--auto-date", action="store_true",
                   help="use sh600519 Sina last bar date as benchmark date")
    p.add_argument("--out-dir", default=None)
    p.add_argument("--kline-dir", default=None)
    p.add_argument("--cache-dir", default=None)
    p.add_argument("--universe-source",
                   choices=["snapshot_file", "tencent_live"],
                   default="tencent_live")
    p.add_argument("--snapshot-file", default=None)
    p.add_argument("--codes-file", default=None)
    p.add_argument("--fresh", action="store_true")
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--max-workers", type=int, default=8)
    p.add_argument("--datalen", type=int, default=600)
    return p.parse_args(argv)


def volume_ratio(cache_csv, benchmark_date):
    """R for the benchmark day from the truncated cache CSV, or None."""
    try:
        with cache_csv.open(newline="", encoding="utf-8") as fh:
            bars = [(r["date"], float(r["volume"]))
                    for r in csv.DictReader(fh)]
    except Exception:
        return None
    bars.sort(key=lambda b: b[0])
    bars = [b for b in bars if b[0] <= benchmark_date]
    if len(bars) < VOL_WINDOW + 1 or bars[-1][0] != benchmark_date:
        return None
    vols = [v for _d, v in bars]
    avg = sum(vols[-VOL_WINDOW - 1:-1]) / VOL_WINDOW
    if avg <= 0:
        return None
    return vols[-1] / avg


def main(argv=None):
    args = parse_args(argv)
    passthrough = []
    if args.date:
        passthrough += ["--date", args.date]
    if args.auto_date:
        passthrough.append("--auto-date")
    passthrough += ["--universe-source", args.universe_source]
    if args.out_dir:
        passthrough += ["--out-dir", args.out_dir]
    if args.kline_dir:
        passthrough += ["--kline-dir", args.kline_dir]
    if args.cache_dir:
        passthrough += ["--cache-dir", args.cache_dir]
    if args.snapshot_file:
        passthrough += ["--snapshot-file", args.snapshot_file]
    if args.codes_file:
        passthrough += ["--codes-file", args.codes_file]
    if args.fresh:
        passthrough.append("--fresh")
    if args.limit:
        passthrough += ["--limit", str(args.limit)]
    passthrough += ["--max-workers", str(args.max_workers),
                    "--datalen", str(args.datalen)]
    rc = scan_a.main(passthrough)
    if rc != 0:
        return rc

    out_dir = Path(args.out_dir) if args.out_dir else (SCRIPT_DIR / "output")
    cache_dir = (Path(args.cache_dir) if args.cache_dir
                 else (out_dir / "kline_cache_a"))
    manifest_path = out_dir / "a_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    benchmark_date = manifest["snapshot_date"]
    tag = benchmark_date.replace("-", "")
    scan_path = out_dir / ("a_scan_%s.json" % tag)
    records = json.loads(scan_path.read_text(encoding="utf-8"))

    n_exp = n_shr = n_ratio = 0
    for rec in records:
        ratio = volume_ratio(cache_dir / ("%s.csv" % rec["symbol"]),
                             benchmark_date)
        rec["volume_ratio"] = (round(ratio, 4) if ratio is not None else None)
        if ratio is not None:
            n_ratio += 1
        rec["in_expansion_list"] = bool(
            rec["in_support_danger"] and ratio is not None
            and ratio >= EXPAND_MIN)
        rec["in_contraction_list"] = bool(
            rec["in_support_danger"] and ratio is not None
            and ratio <= SHRINK_MAX)
        n_exp += int(rec["in_expansion_list"])
        n_shr += int(rec["in_contraction_list"])

    scan_path.write_text(json.dumps(records, ensure_ascii=False, indent=1),
                         encoding="utf-8")

    # CSV: original columns + the three variant columns, same rows/order.
    fieldnames = ["symbol", "name", "exchange", "market", "close",
                  "benchmark_date", "market_cap_yi", "currency",
                  "supports", "resistances",
                  "flipped_supports", "flipped_resistances",
                  "nearest_support_distance", "nearest_resistance_distance",
                  "in_support_danger", "in_resistance_danger",
                  "has_valid_zone", "error",
                  "volume_ratio", "mild_volume", "in_expansion_list", "in_contraction_list"]
    scan_csv = out_dir / ("a_scan_%s.csv" % tag)
    with scan_csv.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames)
        w.writeheader()
        for r in records:
            row = dict(r)
            for k in ("supports", "resistances",
                      "flipped_supports", "flipped_resistances"):
                row[k] = json.dumps(r[k], ensure_ascii=False)
            w.writerow(row)

    manifest["support_danger_count"] = sum(
        1 for r in records if r["in_support_danger"])
    manifest["resistance_danger_count"] = sum(
        1 for r in records if r["in_resistance_danger"])
    manifest["expansion_count"] = n_exp
    manifest["contraction_count"] = n_shr
    manifest["volume_ratio_count"] = n_ratio
    manifest["volume_rule"] = {
        "window": VOL_WINDOW,
        "expansion_min": EXPAND_MIN,
        "contraction_max": SHRINK_MAX,
        "spec": SPEC_REF,
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1),
                             encoding="utf-8")

    summary = {
        "benchmark_date": benchmark_date,
        "scanned": len(records),
        "support_danger_count": manifest["support_danger_count"],
        "resistance_danger_count": manifest["resistance_danger_count"],
        "expansion_count": n_exp,
        "contraction_count": n_shr,
        "volume_ratio_count": n_ratio,
        "volume_rule": manifest["volume_rule"],
        "spec": SPEC_REF,
    }
    (out_dir / ("a_variant_summary_%s.json" % tag)).write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print("variant: benchmark=%s scanned=%d support_danger=%d "
          "expansion=%d contraction=%d (ratio computed for %d)"
          % (benchmark_date, len(records),
             manifest["support_danger_count"], n_exp, n_shr, n_ratio),
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
