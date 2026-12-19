# NeerRakshak · DWLR Groundwater Monitoring, Anomaly Detection & Real-Time Alert Simulation
HackKumbh 2026 · SDG-04 (Nagpur / DWLR). Two models (XGBoost + Isolation Forest) + a temporal decision engine that
separates **sensor faults** from **genuine groundwater change**, shown in a Streamlit control room that replays a DWLR stream one reading at a time.

## Setup (local, no external services)
```bash
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python scripts/train_all.py        # ~10 s: cleans data, trains both models, writes artifacts/ (already included)
python scripts/run_eval.py 12      # ~4 min: model comparison + fault-injection suite -> artifacts/eval_metrics.json
python -m pytest -q tests          # the 4 canonical scenarios + live/batch feature parity
streamlit run app.py
```
Trained models are saved in `artifacts/`, so the dashboard starts instantly without retraining.
Dataset: `data/dwlr_nagpur.csv` (the provided CGWB/India-WRIS Nagpur export).

## Measurement convention (verified before any threshold was set)
Column `Groundwater Level Telemetry 6 Hourly (meter)` is the water level **relative to ground, stored negative**
(−13.21 = 13.21 m below ground). Pipeline: `depth_bgl = −value`. **Bigger depth = water table falling (depletion);
smaller depth = water table rising (high groundwater).** Charts invert the y-axis so a falling table plots downward.

## Project layout
| Module | Role |
|---|---|
| `jalnetra/config.py` | all thresholds/actions (`EngineConfig`), split dates, QC limits |
| `jalnetra/data_ingestion.py` | CSV / upload / manual-entry loaders (raw values untouched) |
| `jalnetra/preprocessing.py` | sort, de-duplicate, QC flags, chronological split, station thresholds |
| `jalnetra/features.py` | causal lag / rolling / trend / time features – **same code for training and live engine** |
| `jalnetra/train_xgb.py` | Model 1: one-step expected-reading regressor (pseudo-Huber, early stopping on validation) |
| `jalnetra/train_iforest.py` | Model 2: unsupervised Isolation Forest on station-scaled features |
| `jalnetra/classifier.py` | temporal anomaly-classification engine (state machine per station) |
| `jalnetra/simulation.py` | sequential stream simulator, peer-trend computation |
| `jalnetra/alerts.py` | alert text generated from observed numbers, alert store, CSV export |
| `jalnetra/synthetic.py` / `evaluate.py` | fault injection suite, model comparison, evaluation |
| `app.py` | Streamlit dashboard (Overview · Live Monitoring · Anomaly Detection · Model Performance · Alert History · Dataset Explorer) |
| `tests/test_scenarios.py` | spike, drop, genuine depletion, genuine high groundwater, flatline/gap, feature parity |

## How decisions are made
1. QC: missing, placeholder `+1.000` and out-of-range values are excluded (never silently imputed).
2. XGBoost predicts the expected depth from the last 8 **trusted** readings; residual ÷ station σ (σ calibrated on validation residuals) = z.
3. Isolation Forest scores isolation; its flag threshold is the 1 % tail of training scores.
4. A reading becomes only **suspect** if |z| ≥ 10, or |z| ≥ 5 with an Isolation-Forest flag (values chosen on validation).
5. Resolution: returns to baseline in < 3 readings ⇒ **spike/drop fault**; stays on one side ⇒ **rapid persistent change**; erratic ⇒ **sensor burst**.
6. Depletion / critical / high alerts are evaluated **only on trusted readings**, so faults cannot raise a groundwater crisis. Alerts fire on state entry (hysteresis), not every reading.

### Thresholds – how they are selected
Station-specific and data-driven, **not official limits**: critical-low = 95th percentile and high-water = 5th percentile of that station's *training-period* depth
(disabled when the station barely moves). Every threshold, persistence length and detection constant is editable in the sidebar. Recommended actions are general, configurable suggestions (`config.ACTIONS`).

## Using the dashboard
Sidebar: data source (built-in / upload / manual), station, start date, **synthetic scenario** (spike, drop, drift, flatline, missing, depletion, high – injected into a *copy*, labelled SYNTHETIC),
thresholds, tick interval (1/2/5/10 s), playback speed (1–32 readings per tick), Start / Pause / Resume / Stop / Reset.
The simulation advances while **Live Monitoring** is on screen (Streamlit fragment with `run_every`).
Upload format: columns for station (optional), timestamp (`dd-mm-yyyy HH:MM`) and value (negative = m below ground). Manual entry takes depths in m bgl.

## Known limitations (honest)
* No real anomaly labels exist → no real-world precision/recall is claimed; evaluation uses controlled injections.
* Sensor drift cannot be told apart from a slow natural trend using one station alone; the engine uses peer-station comparison (built-in data) or a noise-free-ramp rule, and flags crisis alerts "verify" while drift is suspected.
* Noisy, pumped stations (large σ) can mask moderate injected faults. Raw `+1.000` is treated as a placeholder code (1,091 rows) – confirm with CGWB.
* One-step expected-reading model only; 7-day / 1-month / 6-month forecasting, LSTM/hybrid model, recharge analytics, grounded policy retrieval, Bhashini alerts and role-based governance are separate modules for the larger JalNetra app.
