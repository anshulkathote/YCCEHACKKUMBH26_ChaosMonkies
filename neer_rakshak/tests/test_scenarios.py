"""pytest -q : the four canonical scenarios from the brief + feature parity (train/serve skew) check."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np, pandas as pd, joblib, pytest
from jalnetra.classifier import Models, StationEngine
from jalnetra import config as C

MODELS = Models()
# The brief's sequences are illustrative; they are embedded after a 20-reading quiet preamble (engine needs 8 trusted
# readings) and the depletion / high cases are extended with readings that hold the new level for persist_k=3 readings.
PRE = 12.0 + np.random.RandomState(1).normal(0, 0.06, 20)


def run(seq, crit=15.5, high=9.0):
    e = StationEngine("TEST", MODELS, thresholds={"critical": crit, "high": high},
                      stats=dict(MODELS.default, med=12.0, sigma_res=0.15, diff_scale=0.1, iqr=2.0))
    ts0, kinds = pd.Timestamp("2025-03-01"), []
    for i, v in enumerate(list(PRE) + list(seq)):
        kinds += [a["kind"] for a in e.step(ts0 + pd.Timedelta(hours=6 * i), -v)["alerts"]]
    return kinds


def test_isolated_spike_is_sensor_fault():
    k = run([12.0, 12.2, 12.1, 12.3, 25.0, 12.2, 12.1, 12.3])
    assert "sensor_spike" in k and not {"depletion_warning", "critical_low", "high_groundwater"} & set(k)


def test_isolated_drop_is_sensor_fault():
    k = run([12.0, 12.1, 12.2, 4.0, 12.2, 12.1])
    assert "sensor_drop" in k and not {"depletion_warning", "critical_low", "high_groundwater"} & set(k)


def test_genuine_depletion_escalates_to_critical():
    k = run([12.0, 12.4, 12.8, 13.5, 14.2, 15.0, 16.0, 16.2, 16.3])
    assert "depletion_warning" in k and "critical_low" in k and not {"sensor_spike", "sensor_drop"} & set(k)


def test_genuine_high_groundwater():
    k = run([12.0, 11.5, 10.8, 9.5, 8.0, 7.9, 7.8])
    assert "high_groundwater" in k and not {"sensor_spike", "sensor_drop"} & set(k)


def test_high_not_raised_if_threshold_not_crossed():
    assert "high_groundwater" not in run([12.0, 11.5, 10.8, 9.5, 8.0, 7.9, 7.8], high=5.0)


def test_flatline_and_gap():
    e = StationEngine("TEST", MODELS, thresholds={}, stats=dict(MODELS.default, med=12.0, sigma_res=0.15, diff_scale=0.1, iqr=2.0))
    ts0, kinds = pd.Timestamp("2025-03-01"), []
    for i, v in enumerate(list(PRE) + [12.0] * 14):
        kinds += [a["kind"] for a in e.step(ts0 + pd.Timedelta(hours=6 * i), -v)["alerts"]]
    assert "sensor_flatline" in kinds
    kinds = [a["kind"] for a in e.step(ts0 + pd.Timedelta(hours=6 * 60), -12.0)["alerts"]]
    assert "data_gap" in kinds


def test_feature_parity_live_vs_batch():
    from jalnetra.features import build_windows, window_matrix, xgb_features
    clean = joblib.load(C.ARTIFACT_DIR / "clean.joblib")
    g = clean[(clean.station == "Kadholi") & clean.valid].reset_index(drop=True).iloc[:400]
    fr = build_windows(g)
    f = fr[fr.ok].iloc[:60]
    Xb = xgb_features(window_matrix(f), f["dt_h"].to_numpy(), f["ts"], MODELS.station_stats("Kadholi")["med"])
    e = StationEngine("Kadholi", MODELS)
    mism = 0
    for i in range(len(g)):
        row = g.iloc[i]
        if len(e.hv) >= 8 and i in f.index and e._warm(row.ts):
            exp, _ = e._predict(row.ts)
            batch = f.loc[i, "L1"] + MODELS.booster.inplace_predict(Xb[list(f.index).index(i)][None, :])[0]
            mism += abs(exp - batch) > 1e-4
        e.hv.append(row.depth_bgl); e.ht.append(row.ts)       # trusted history == raw here
    assert mism == 0
