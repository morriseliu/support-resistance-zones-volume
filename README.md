# Support/Resistance Volume Variants (A-shares + US stocks)

This is a volume-variant copy of the original frozen support/resistance model. It compares two volume-filtered variants against the original: an expansion variant (R>=1.5) and a contraction variant (R<=0.7).

Data refreshes automatically every day at 06:20 and 06:50 Beijing time.

Website: https://morriseliu.github.io/support-resistance-zones-volume/

## Backtest conclusion

From 2026-05-29 to 2026-11-26, all three versions lost money: the original version -8.43%, the expansion variant -2.50%, and the contraction variant -6.44%.

For research only. This is not a trading signal.

## US extension (2026-12-13)

US stocks use the same volume rule (R >= 1.5 expansion, R <= 0.7 contraction, 20-day window) on the US support-danger list, but intact support only: flipped-kind stocks never enter the US variant lists and no kind split is shown. The frozen variant spec (A-shares only) is untouched; see US_VOLUME_EXTENSION_20261213.md. The site shows A-shares and US stocks under separate market tabs; US history is archived the same way from 2026-12-01.

No US backtest has been run. For research only. This is not a trading signal.
