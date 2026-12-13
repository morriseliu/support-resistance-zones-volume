# US volume-variant extension (new version, 2026-12-13)

Liu confirmed 2026-12-13: add US-stock expansion/contraction splits to the
existing volume-variant site. No new site. Frozen specs are untouched:
SPEC_FROZEN_VARIANT_20261129.md says "A shares only, no US stocks" and
stays byte-identical; this file is the new-version record.

## Rule

- Same volume rule as A-shares (frozen spec sec.3): R = benchmark-day
  volume / mean of the prior 20 trading-day volumes, from the truncated
  K-line cache. Expansion R >= 1.5, contraction R <= 0.7, both require
  in_support_danger. Fewer than 21 bars ending on the benchmark date
  (or a non-positive average) gives volume_ratio null, in neither list.
- US lists are INTACT-SUPPORT ONLY. A record is flipped-kind iff any
  flipped_supports zone has distance <= the danger threshold and
  hold_status is not 'invalid'/'unverifiable' (published US flipped
  zones carry no hold_status field; missing counts as valid, matching
  the live site predicate). Flipped-kind records never enter a US
  variant list, and the site shows no kind split for US stocks.
  Every US history entry carries "flipped": false for schema uniformity.
- Era caliber: snapshots through 2026-12-11 are 3% support caliber;
  live uses manifest near_pct (0.01) / near_pct_resistance (0.03).
  History kind classification for Dec 1-11 uses the 0.03 predicate;
  history is never recalculated. Consequence, verified: SLB is
  flipped-kind at 0.03 (flipped zone at distance 0.0175) but intact at
  0.01, so it is in the live 1% expansion list and out of the Dec-11
  3% history list. That difference is correct, not a bug.

## Files (all in morriseliu/support-resistance-zones-volume)

- scan_us.py: byte-identical copy of the original repo's frozen scanner.
- scan_variant_us.py: new; mirrors scan_variant.py (passthrough to
  scan_us.main, then volume_ratio annotation from the Yahoo K-line
  cache CSVs, intact-only variant flags, us_manifest counts).
- scripts/validate_variant.py: US side added (same checks as A, plus
  intact-only invariant). A-side behavior unchanged.
- scripts/publish_variant.py: publishes us_scan.json/csv,
  kline/us/*.json, and US fields into manifest.json when a US scan is
  present; without one, behavior is exactly the original A-only publish.
- .github/workflows/refresh.yml: US scan step added; same 18:00 Beijing
  schedule. The US benchmark comes from META's last Yahoo bar, so the
  evening run publishes the latest US close.
- docs/app.js (v7) + docs/index.html: A股/美股 market tabs mirroring
  the original site. US live + history views show intact-only lists
  with USD prices and detail charts from the published US K-lines.
  A-share rendering/behavior unchanged.
- docs/data/us_volume_lists.json: history backfill Dec 1-11 (below).
- README.md: US section appended (local copy; live README had no
  US section). Note: the live README's "06:20 and 06:50" refresh-time
  line is pre-existing staleness, left untouched here.
- History archive: archive_us_volume_lists.py in the goal workspace
  mirrors archive_volume_lists.py (threshold from live manifest
  near_pct, intact-only assert, PASS-only). The nightly archive cron
  must run it alongside the A-share archive (see below).

## History backfill Dec 1-11 (3% era, intact-only)

Per date: danger flags + kind predicate at 0.03 from that date's own
snapshot commit in morriseliu/support-resistance-zones history (newest
3%-era PASS commit, hold_validation_version 1, scan-code threshold
verified 0.03); R from the kline/us/*.json files at that same commit.
Closes spot-checked against bars: 38/38, 0 mismatches. Counts:

| date | danger | expansion | contraction |
|------|--------|-----------|-------------|
| 2026-12-01 | 80 | 0 | 1 |
| 2026-12-02 | 90 | 0 | 3 |
| 2026-12-03 | 92 | 1 | 4 |
| 2026-12-04 | 98 | 0 | 2 |
| 2026-12-07 | 98 | 0 | 3 |
| 2026-12-08 | 92 | 2 | 3 |
| 2026-12-09 | 98 | 4 | 2 |
| 2026-12-10 | 139 | 4 | 3 |
| 2026-12-11 | 127 | 5 | 1 |

Dec-11 live replay (1% caliber, for contrast, not history): danger 52,
intact 31, expansion 6 (MPC, SNOW, APO, SRE, USB, SLB), contraction 0.

## Verification (local, 2026-12-13, before publish)

- scan_us.py byte-identical to a fresh clone of the original repo;
  frozen specs byte-identical.
- Dec-11 replay with the shipped annotation functions: 52 / 31 / 6 / 0
  exactly as predicted; py_compile + node --check clean; workflow YAML parses.
- Publish dry-run on fabricated refresh_out: without a US scan, output
  is byte-identical to the original publisher; with a US scan, US files
  + manifest fields publish correctly and the gate refuses a
  flipped-kind record in a US variant list.
- Site smoke test in node with DOM/fetch stubs: US expansion renders
  the 6 symbols, contraction renders empty, original tab renders 31
  intact rows, BRK/B detail loads BRK-B.json, US history renders the
  Dec-11 3% entry (expansion 5 / contraction 1); A-share rendering
  unchanged (expansion 23 / contraction 8 / support danger 78 on the
  same Dec-11 data).

## Cron change needed (parent)

sr-volume-history-archive (Mon-Fri 22:00) must also run
hidden_files/archive_us_volume_lists.py and report
us_volume_history_updated alongside volume_history_updated, so new US
dates get published the same way A-share dates do.

## No US backtest

No US backtest has been run. Nothing here is a trading signal.
