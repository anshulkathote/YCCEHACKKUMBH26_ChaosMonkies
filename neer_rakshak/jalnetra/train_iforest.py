"""Model 2 – Isolation Forest (unsupervised) on station-scaled causal features."""
import numpy as np
from sklearn.ensemble import IsolationForest
from . import config as C
from .features import if_features, window_matrix


def make_if_matrix(frame, stats, default):
    f = frame[frame["ok"]]
    g = lambda k: f["station"].map(lambda s: stats.get(s, default)[k]).to_numpy()
    X = if_features(f["depth_bgl"].to_numpy(), window_matrix(f), g("diff_scale"), g("med"), g("iqr"))
    return X, f


def train_iforest(frame, stats, default, train_mask, flag_quantile=0.01):
    X, f = make_if_matrix(frame[train_mask.reindex(frame.index, fill_value=False)], stats, default)
    rng = np.random.RandomState(C.SEED)
    idx = rng.choice(len(X), size=min(len(X), 120_000), replace=False)   # subsample for speed
    model = IsolationForest(n_estimators=200, max_samples=512, contamination="auto", random_state=C.SEED, n_jobs=1)
    model.fit(X[idx])
    scores = model.decision_function(X)
    thr = float(np.quantile(scores, flag_quantile))      # flag the most isolated 1 % of normal training behaviour
    return model, thr
