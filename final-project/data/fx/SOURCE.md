# SOURCE.md - ECB FX snapshot provenance

## Source
- URL: https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.zip
- Retrieval time (UTC): 2026-11-16 09:40:15 UTC
- Zip file size (bytes): 643164
- SHA-256 (zip): 49d0b2a0fb8611e6063704b5229c356dc2f11f2a08fadcd097c99dcca2ec2937
- CSV inside zip: eurofxref-hist.csv

## Snapshot stats
- Rows (dates from 2016-01-01 to 2026-11-13): 2783
- First date: 2016-01-04
- Last date: 2026-11-13
- Kept per-EUR columns: USD, JPY, GBP, CNY, HKD (as in source; missing kept as "N/A")
- Date ordering: sorted ascending; dates unique and strictly ascending

## Missing values (kept columns)
- USD: 0 missing
- JPY: 0 missing
- GBP: 0 missing
- CNY: 0 missing
- HKD: 0 missing

## Derivation (USD-based crosses, full precision; rounding for display only)
- EUR_per_USD = 1 / USD
- JPY_per_USD = JPY / USD
- GBP_per_USD = GBP / USD
- CNY_per_USD = CNY / USD
- HKD_per_USD = HKD / USD
(both quotes are per 1 EUR, so EUR cancels; if USD is missing on a date, the derived
values for that date are missing too)

## ECB reuse / attribution terms
- Link: https://www.ecb.europa.eu/services/using-our-site/disclaimer/html/index.en.html
- Quote: "When such information is distributed or reproduced, it must appear accurately and the ECB must be cited as the source."
- Condition: modified information must be marked as modified.
- The USD cross rates in usd_cross_rates.csv are our own derivation from the ECB per-EUR quotes.
