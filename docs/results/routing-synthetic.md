# Routing comparison (simulated, synthetic cassettes standing in for cheap/strong tiers, local machine)

git `2552c37` · 42 held-out items · cassette assumptions: cheap right 97% on easy / 30% on hard, strong right 95%. **These are invented assumptions, not model measurements.** Prices are config placeholders.

| mode | pass rate (95% CI) | tier-equivalent cost (USD) | strong share |
|---|---|---|---|
| always-cheap | 69.0% (54.8%-83.3%) | 0.000097 | 0% |
| always-strong | 100.0% (100.0%-100.0%) | 0.001118 | 100% |
| complexity<0.1 | 78.6% (66.7%-90.5%) | 0.000655 | 26% |
| complexity<0.2 | 78.6% (66.7%-90.5%) | 0.000655 | 26% |
| complexity<0.3 | 69.0% (54.8%-83.3%) | 0.000097 | 0% |
| cascade | 69.0% (54.8%-83.3%) | 0.000097 | 0% |
| ml>=0.5 | 81.0% (69.0%-92.9%) | 0.000446 | 26% |
| ml>=0.7 | 88.1% (78.6%-97.6%) | 0.000699 | 43% |
| ml>=0.9 | 92.9% (85.7%-100.0%) | 0.000833 | 60% |
