# Dataset inspection report – `5b0a8a48-…_3.csv` (Nagpur DWLR)

| Item | Finding |
|---|---|
| Records / columns | 299,164 rows × 20 columns |
| Stations | 91 (Maharashtra GW agency, Nagpur district, 15 tehsils); 1,024–4,216 readings each |
| Timestamp | `dd-mm-yyyy HH:MM`, 2022-12-19 → 2025-12-31, no unparsable values |
| Cadence | 6-hourly (00/06/12/18 h). 294,815 steps are exactly 6 h; 3,466 gaps > 6 h (3,129 > 24 h; longest ≈ 456 days); ~400 off-grid stamps (e.g. 15:45) |
| Value column | `Groundwater Level Telemetry 6 Hourly (meter)` – float, **negative = metres below ground** (−13.21 = 13.21 m bgl). Seasonal pattern confirms it (deepest May–June, shallowest Sep–Oct) |
| Missing / duplicates | 5 missing values; 0 duplicate records; 0 duplicate (station, timestamp) |
| Statistical summary | median −7.56 m, IQR −13.2 … −3.8, 1 %/99 % = −51.9 / 0.0; range −89.1 … +273.8 |
| Suspicious values | 2,039 positive readings (above ground): exactly **+1.000** repeats (1,091 rows; Vivara alone 502) = placeholder; isolated extremes (+273.8, +39.99); 803 further out-of-range |
| Temporal patterns | 13 % of steps unchanged (0.00); 279 runs ≥ 8 identical readings (max 483); 124 isolated jump-and-return events > 3 m; step changes 99.9 % quantile 14 m |
| Anomaly labels | **None** → unsupervised Isolation Forest + residual-based XGBoost, validated with synthetic injections |
| Other columns | River/Basin/Tributary… are all "-"; lat/lon/RL_MSL/tehsil retained for the explorer |
