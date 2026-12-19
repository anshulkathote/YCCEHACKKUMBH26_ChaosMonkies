"""Model 1 – XGBoost one-step-ahead expected-reading model (chronological split)."""
import numpy as np, pandas as pd, xgboost as xgb
from . import config as C
from .features import xgb_features, window_matrix, XGB_FEATURES


def make_xgb_frame(frame, stats, default):
    """frame: output of build_windows() (valid rows). Returns X, y(delta), index of usable rows."""
    f = frame[frame["ok"]]
    st_med = f["station"].map(lambda s: stats.get(s, default)["med"]).to_numpy()
    X = xgb_features(window_matrix(f), f["dt_h"].to_numpy(), f["ts"], st_med)
    y = (f["depth_bgl"] - f["L1"]).to_numpy(np.float32)
    return X, y, f


def train_xgb(frame, stats, default, masks):
    tr, va, te = masks
    sets = {}
    for name, m in [("train", tr), ("val", va), ("test", te)]:
        sets[name] = make_xgb_frame(frame[m.reindex(frame.index, fill_value=False)], stats, default)
    model = xgb.XGBRegressor(objective="reg:pseudohubererror", huber_slope=0.5, n_estimators=800,
                             learning_rate=0.05, max_depth=6, min_child_weight=5, subsample=0.8,
                             colsample_bytree=0.8, tree_method="hist", n_jobs=1, random_state=C.SEED,
                             early_stopping_rounds=40)
    model.fit(sets["train"][0], sets["train"][1], eval_set=[(sets["val"][0], sets["val"][1])], verbose=False)
    return model, sets


def metrics(model, sets):
    """MAE/RMSE/R2 for the level prediction (expected = L1 + delta_hat), the delta itself, and a persistence baseline."""
    out, resid = {}, {}
    for name, (X, y, f) in sets.items():
        d = model.predict(X)
        L1 = f["L1"].to_numpy()
        actual = L1 + y
        pred = L1 + d
        err = actual - pred
        base_err = actual - L1
        ss_lvl = ((actual - actual.mean()) ** 2).sum()
        ss_d = ((y - y.mean()) ** 2).sum()
        out[name] = {
            "n": int(len(y)),
            "level_MAE": float(np.abs(err).mean()), "level_RMSE": float(np.sqrt((err ** 2).mean())),
            "level_R2": float(1 - (err ** 2).sum() / ss_lvl),
            "delta_R2": float(1 - ((y - d) ** 2).sum() / ss_d),
            "persistence_MAE": float(np.abs(base_err).mean()), "persistence_RMSE": float(np.sqrt((base_err ** 2).mean())),
            "median_AE": float(np.median(np.abs(err))), "persistence_median_AE": float(np.median(np.abs(base_err))),
        }
        resid[name] = err
    return out, resid
