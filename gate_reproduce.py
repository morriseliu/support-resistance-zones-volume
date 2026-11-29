"""Gate reproduction (SPEC_FROZEN_VARIANT_20261129.md section 7).

Runs the COPIED scan_a.py process_one (volume filter DISABLED) on benchmark
2026-11-26 over exactly the symbols in the published snapshot
~/workspace/sr-levels/docs/data/a_scan.json, then compares per-symbol danger
flags and zone lists against the published records.

Universe entries are taken from the published file itself (code/name/
exchange/close/market_cap_yi) so no Tencent snapshot/live fetch is involved;
only Sina K-lines are fetched (into this directory's own cache, never the
original's). Volume filter is not applied anywhere in this script.

Usage: python3 gate_reproduce.py [--limit N] [--workers N]
Outputs: data/gate_scan_20261126.json, data/gate_diff.json (printed summary).
"""
import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import scan_a  # noqa: E402  (the copied scanner; engine.py is imported by it)

PUBLISHED = Path.home() / "workspace/sr-levels/docs/data/a_scan.json"
BENCHMARK = "2026-11-26"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()

    published = json.loads(PUBLISHED.read_text(encoding="utf-8"))
    entries = []
    for r in published:
        entries.append({
            "code": r["symbol"], "name": r["name"], "exchange": r["exchange"],
            "close": r["close"], "market_cap_yi": r["market_cap_yi"],
            "volume_hands": 1, "source": "published_snapshot",
        })
    if args.limit:
        entries = entries[: args.limit]

    out_dir = HERE / "data"
    kline_dir = out_dir / "kline" / "a"
    cache_dir = out_dir / "kline_cache_a"
    kline_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)

    records = {}
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(scan_a.process_one, e, BENCHMARK, kline_dir,
                          cache_dir, 600): e for e in entries}
        done = 0
        for fut in as_completed(futs):
            entry = futs[fut]
            rec, _ = fut.result()
            records[entry["code"]] = rec
            done += 1
            if done % 200 == 0:
                print("progress %d/%d" % (done, len(entries)), file=sys.stderr)
    ordered = [records[e["code"]] for e in entries]
    (out_dir / "gate_scan_20261126.json").write_text(
        json.dumps(ordered, ensure_ascii=False, indent=1), encoding="utf-8")

    # ---- comparison -------------------------------------------------
    pub_by = {r["symbol"]: r for r in published}
    diff = {"flag_diffs": [], "zone_diffs": [], "close_diffs": [],
            "published_error_now_ok": [], "published_error_still_error": [],
            "support_set_published": [], "support_set_mine": []}
    scanned_codes = [e["code"] for e in entries]
    for r in published:
        if r["symbol"] not in records:
            continue
        mine = records[r["symbol"]]
        if r.get("error"):
            if mine["error"] is None:
                diff["published_error_now_ok"].append({
                    "symbol": r["symbol"], "name": r["name"],
                    "published_error": r["error"],
                    "in_support_danger": mine["in_support_danger"],
                    "in_resistance_danger": mine["in_resistance_danger"]})
            else:
                diff["published_error_still_error"].append(r["symbol"])
            continue
        if mine["error"] is not None:
            diff["flag_diffs"].append({"symbol": r["symbol"],
                                      "reason": "mine_errored",
                                      "error": mine["error"]})
            continue
        for flag in ("in_support_danger", "in_resistance_danger"):
            if bool(r.get(flag)) != bool(mine.get(flag)):
                diff["flag_diffs"].append({"symbol": r["symbol"], "flag": flag,
                                          "published": r.get(flag),
                                          "mine": mine.get(flag)})
        for key in ("supports", "resistances", "flipped_supports",
                    "flipped_resistances"):
            pz = [{k: z[k] for k in ("lo", "hi", "n_touches", "distance",
                                     "first_touch", "last_touch")}
                  for z in r.get(key) or []]
            mz = [{k: z[k] for k in ("lo", "hi", "n_touches", "distance",
                                     "first_touch", "last_touch")}
                  for z in mine.get(key) or []]
            if pz != mz:
                diff["zone_diffs"].append({"symbol": r["symbol"], "key": key,
                                          "published": pz, "mine": mz})
        if abs(float(r["close"]) - float(mine["close"])) > 0.011:
            diff["close_diffs"].append({"symbol": r["symbol"],
                                       "published": r["close"],
                                       "mine": mine["close"]})
    pub_sup = sorted(r["symbol"] for r in published
                     if r["symbol"] in records
                     and r.get("in_support_danger") and not r.get("error"))
    my_sup = sorted(records[e["code"]]["symbol"] for e in entries
                    if records[e["code"]]["error"] is None
                    and records[e["code"]]["in_support_danger"])
    diff["support_set_published"] = pub_sup
    diff["support_set_mine"] = my_sup
    diff["support_set_equal_on_comparable"] = (pub_sup == my_sup)
    diff["published_error_now_ok_danger"] = [
        d for d in diff["published_error_now_ok"] if d["in_support_danger"]]
    (out_dir / "gate_diff.json").write_text(
        json.dumps(diff, ensure_ascii=False, indent=1), encoding="utf-8")

    print("scanned=%d mine_errors=%d" % (
        len(ordered), sum(1 for r in ordered if r["error"])))
    print("flag_diffs=%d zone_diffs=%d close_diffs=%d" % (
        len(diff["flag_diffs"]), len(diff["zone_diffs"]), len(diff["close_diffs"])))
    print("published_error: now_ok=%d still_error=%d now_ok_and_danger=%d" % (
        len(diff["published_error_now_ok"]),
        len(diff["published_error_still_error"]),
        len(diff["published_error_now_ok_danger"])))
    print("support set equal on comparable symbols: %s (published=%d mine=%d)" % (
        diff["support_set_equal_on_comparable"], len(pub_sup), len(my_sup)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
