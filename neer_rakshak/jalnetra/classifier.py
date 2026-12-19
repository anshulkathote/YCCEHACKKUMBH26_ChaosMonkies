"""Temporal anomaly-classification engine.

Combines (1) XGBoost expected-reading residuals, (2) Isolation-Forest isolation scores and (3) temporal rules.
A single unusual reading becomes only *suspect*. It is resolved by what follows:
  returns to baseline within <confirm_n readings -> sensor spike / drop
  stays away, consistently on one side           -> genuine rapid change (feeds depletion / high-water logic)
  stays away but jumps around                    -> erratic sensor
Groundwater alerts (depletion / critical / high) are only evaluated on TRUSTED readings, i.e. readings that were
not classified as faults. Faulty readings never enter the history used by the models.
All depths are m below ground level (positive, bigger = deeper)."""
from collections import deque
import numpy as np
import pandas as pd
import xgboost as xgb
import joblib
from . import config as C
from .config import EngineConfig, N_HIST, MAX_SPAN_H, INTERVAL_H
from .features import xgb_features, if_features
from .alerts import make_alert


class Models:
    """Loads the saved artifacts once (shared by all engines)."""
    def __init__(self, art_dir=C.ARTIFACT_DIR):
        self.booster = xgb.Booster()
        self.booster.load_model(str(art_dir / "xgb_model.json"))
        self.iso = joblib.load(art_dir / "iforest.joblib")
        meta = joblib.load(art_dir / "meta.joblib")
        self.stats, self.default, self.if_thr = meta["stats"], meta["default"], meta["if_threshold"]
        self.meta = meta

    def station_stats(self, station):
        return self.stats.get(station, self.default)

    def predict_delta(self, X):
        return float(self.booster.inplace_predict(X)[0])

    def if_score(self, X):
        return float(self.iso.decision_function(X)[0])


class StationEngine:
    def __init__(self, station, models: Models, cfg: EngineConfig = None, thresholds=None, stats=None, actions=None):
        self.station, self.m, self.cfg = station, models, cfg or EngineConfig()
        self.st = stats or models.station_stats(station)
        thr = thresholds if thresholds is not None else self.st.get("thresholds", {})
        self.crit, self.high = thr.get("critical"), thr.get("high")
        self.actions = actions
        self.reset()

    # ------------------------------------------------------------------ state
    def reset(self):
        self.hv, self.ht = deque(maxlen=64), deque(maxlen=64)
        self.last_ts = None
        self.pending, self.baseline = [], None
        self.last_raw, self.raw_run = None, 0
        self.crit_run = self.high_run = 0
        self.crit_on = self.high_on = self.depl_on = self.flat_on = self.drift_on = False
        self.range_on = self.missing_on = False
        self.n_seen = 0

    def _alert(self, kind, ts, actual, expected, model, **detail):
        return make_alert(kind, ts, self.station, actual, expected, model, detail, self.actions)

    # --------------------------------------------------------------- features
    def _window(self):
        return np.array(self.hv, dtype=np.float64)[-N_HIST:][None, :]

    def _warm(self, ts):
        return len(self.hv) >= N_HIST and (ts - self.ht[-N_HIST]).total_seconds() / 3600 <= MAX_SPAN_H

    def _predict(self, ts):
        W = self._window()
        dt = (ts - self.ht[-1]).total_seconds() / 3600
        X = xgb_features(W, np.array([dt]), pd.DatetimeIndex([ts]), self.st["med"])
        return float(W[0, -1] + self.m.predict_delta(X)), W

    # ------------------------------------------------------------------- step
    def step(self, ts, raw, peer_rate=None):
        """Process ONE incoming reading. Returns a dict describing the reading, plus any alerts and
        retroactive relabels (e.g. a suspect reading later confirmed as a spike)."""
        ts = pd.Timestamp(ts)
        cfg = self.cfg
        out = dict(ts=ts, raw=raw, depth=np.nan, expected=np.nan, lower=np.nan, upper=np.nan, z=np.nan,
                   if_score=np.nan, if_flag=False, label="normal", alerts=[], retro=[])
        self.n_seen += 1
        # 1) missing value ------------------------------------------------------------------
        if raw is None or raw != raw:
            out["label"] = "missing"
            if not self.missing_on:
                out["alerts"].append(self._alert("data_gap", ts, None, None, "Rule: missing reading", gap_h=INTERVAL_H, missed=1))
                self.missing_on = True
            return out
        # 2) timestamp gap -------------------------------------------------------------------
        if self.last_ts is not None:
            dt_h = (ts - self.last_ts).total_seconds() / 3600
            if dt_h > cfg.gap_factor * INTERVAL_H:
                if not self.missing_on:
                    out["alerts"].append(self._alert("data_gap", ts, None, None, "Rule: timestamp gap",
                                                     gap_h=dt_h, missed=int(round(dt_h / INTERVAL_H)) - 1))
                out["gap"] = True
                self.pending = []   # cannot judge persistence across a gap
        self.missing_on = False
        self.last_ts = ts
        # 3) validity -------------------------------------------------------------------------
        depth = -float(raw)
        out["depth"] = depth
        sentinel = raw in C.SENTINEL_RAW
        if sentinel or depth < C.VALID_DEPTH_MIN or depth > C.VALID_DEPTH_MAX:
            out["label"] = "sensor_range"
            if not self.range_on:
                why = "a repeating placeholder code" if sentinel else "outside the physically plausible range"
                out["alerts"].append(self._alert("sensor_range", ts, depth, None, "Rule: range / sentinel QC", raw=raw, why=why))
            self.range_on = True
            return out
        self.range_on = False
        # 4) flatline ---------------------------------------------------------------------------
        self.raw_run = self.raw_run + 1 if raw == self.last_raw else 1
        self.last_raw = raw
        if self.raw_run >= cfg.flat_n:
            out["label"] = "sensor_flatline"
            if not self.flat_on:
                out["alerts"].append(self._alert("sensor_flatline", ts, depth, None, "Rule: repeated identical values", raw=raw, n=self.raw_run))
                self.flat_on = True
            if self._warm(ts):
                out["expected"], _ = self._predict(ts)
            return out
        self.flat_on = False
        # 5) cold start (not enough clean, recent history) -----------------------------------------
        if not self._warm(ts):
            if self.hv and (ts - self.ht[-1]).total_seconds() / 3600 > MAX_SPAN_H:
                self.hv.clear(); self.ht.clear(); self.pending = []
            self._accept(ts, depth, out, peer_rate)
            return out
        # 6) model scores ---------------------------------------------------------------------------
        expected, W = self._predict(ts)
        sigma = max(self.st["sigma_res"], 0.03)
        z = (depth - expected) / sigma
        s = self.st
        Xi = if_features(np.array([depth]), W, np.array([s["diff_scale"]]), np.array([s["med"]]), np.array([s["iqr"]]))
        score = self.m.if_score(Xi)
        flag = score < self.m.if_thr
        out.update(expected=expected, lower=expected - cfg.band_z * sigma, upper=expected + cfg.band_z * sigma,
                   z=z, if_score=score, if_flag=bool(flag))
        candidate = abs(z) >= cfg.z_hi or (flag and abs(z) >= cfg.z_lo)
        tol = max(cfg.tol_z * sigma, cfg.tol_abs)
        rec = dict(ts=ts, depth=depth, z=z, if_flag=bool(flag), expected=expected, raw=raw)
        # 7) temporal state machine -----------------------------------------------------------------------
        if not self.pending:
            if candidate:
                self.pending = [rec]
                self.baseline = float(np.median(W))
                out["label"] = "suspect"
            else:
                self._accept(ts, depth, out, peer_rate)
            return out
        if abs(depth - self.baseline) <= tol:                          # returned to normal -> transient fault
            self._resolve_fault(out)
            self._accept(ts, depth, out, peer_rate)
            return out
        self.pending.append(rec)
        out["label"] = "suspect"
        if len(self.pending) >= cfg.confirm_n:
            signs = np.sign([p["depth"] - self.baseline for p in self.pending])
            if (signs == signs[0]).all():                              # stable new level -> genuine change
                for p in self.pending:
                    self.hv.append(p["depth"]); self.ht.append(p["ts"])
                    out["retro"].append((p["ts"], "normal"))
                out["label"] = "normal"
                pend, self.pending = self.pending, []
                out["alerts"].append(self._alert("rapid_change", ts, depth, self.baseline, "XGBoost + Isolation Forest + persistence rule",
                                                 n=len(pend), dir=float(signs[0]), z=pend[0]["z"]))
                for p in pend:                                          # now run groundwater logic on the accepted readings
                    self._groundwater_logic(p["ts"], p["depth"], out, peer_rate)
            else:                                                       # erratic -> sensor burst
                for p in self.pending:
                    out["retro"].append((p["ts"], "sensor_erratic"))
                out["label"] = "sensor_erratic"
                out["alerts"].append(self._alert("sensor_erratic", ts, depth, self.baseline, "XGBoost + Isolation Forest + temporal rule", n=len(self.pending)))
                self.pending = []
        return out

    # ------------------------------------------------------------------ helpers
    def _resolve_fault(self, out):
        p = self.pending
        worst = max(p, key=lambda r: abs(r["depth"] - self.baseline))
        kind = "sensor_spike" if worst["depth"] > self.baseline else "sensor_drop"
        for r in p:
            out["retro"].append((r["ts"], kind))
        who = "XGBoost residual" + (" + Isolation Forest" if any(r["if_flag"] for r in p) else "") + " + return-to-baseline rule"
        out["alerts"].append(self._alert(kind, worst["ts"], worst["depth"], self.baseline, who, z=abs(worst["z"])))
        self.pending = []

    def _accept(self, ts, depth, out, peer_rate):
        self.hv.append(depth); self.ht.append(ts)
        self._groundwater_logic(ts, depth, out, peer_rate)

    def _groundwater_logic(self, ts, depth, out, peer_rate):
        cfg, hv = self.cfg, np.array(self.hv)
        # critical low / high water: persistent threshold crossing on trusted readings
        if self.crit is not None:
            self.crit_run = self.crit_run + 1 if depth >= self.crit else 0
            if self.crit_run >= cfg.persist_k and not self.crit_on:
                self.crit_on = True
                out["alerts"].append(self._alert("critical_low", ts, depth, None, "Threshold + persistence rule (trusted readings only)", thr=self.crit, k=self.crit_run, drift_suspected=self.drift_on))
            if depth < self.crit - cfg.hysteresis_m:
                self.crit_on = False
        if self.high is not None:
            self.high_run = self.high_run + 1 if depth <= self.high else 0
            if self.high_run >= cfg.persist_k and not self.high_on:
                self.high_on = True
                out["alerts"].append(self._alert("high_groundwater", ts, depth, None, "Threshold + persistence rule (trusted readings only)", thr=self.high, k=self.high_run, drift_suspected=self.drift_on))
            if depth > self.high + cfg.hysteresis_m:
                self.high_on = False
        # depletion warning: sustained, mostly-monotonic increase in depth
        trig = None
        for n, rise, share in cfg.depletion_windows:
            if len(hv) > n:
                seg = hv[-(n + 1):]
                net, up = seg[-1] - seg[0], float(np.mean(np.diff(seg) > 0))
                if net >= rise and up >= share:
                    trig = (n, net, up); break
        if trig and not self.depl_on:
            self.depl_on = True
            out["alerts"].append(self._alert("depletion_warning", ts, depth, None, "Persistence rule on XGBoost-validated trusted series", n=trig[0], rise=trig[1], share_up=trig[2], drift_suspected=self.drift_on))
        elif not trig and len(hv) > 6 and hv[-1] - hv[-7] < 0.3 * cfg.depletion_windows[0][1]:
            self.depl_on = False
        if self.depl_on and out["label"] == "normal":
            out["state"] = "depletion"
        # drift: steady, near-perfectly linear ramp that peers do not share
        n = cfg.drift_window
        if len(hv) > n:
            y = hv[-n:]; x = np.arange(n)
            b, a = np.polyfit(x, y, 1)
            fit = a + b * x
            ss = ((y - y.mean()) ** 2).sum()
            r2 = 1 - ((y - fit) ** 2).sum() / ss if ss > 1e-9 else 0.0
            rstd = float(np.std(y - fit))
            slow = abs(b * n) < cfg.depletion_windows[-1][1]       # faster ramps are treated as depletion, not drift
            if peer_rate is not None:
                diverge = abs(b - peer_rate) >= max(cfg.drift_min_rate, 0.75 * abs(b))
                cond = abs(b) >= cfg.drift_min_rate and r2 >= cfg.drift_min_r2 and diverge and slow
                msg = f"differs from the peer-station trend ({peer_rate*4:+.3f} m/day)"
            else:
                cond = abs(b) >= cfg.drift_min_rate and r2 >= cfg.drift_min_r2 and rstd <= cfg.drift_noise_free_std and slow
                msg = "is noise-free (no peer stations available to compare)"
            if cond and not self.drift_on:
                self.drift_on = True
                out["label"] = "sensor_drift" if out["label"] == "normal" else out["label"]
                out["alerts"].append(self._alert("sensor_drift", ts, depth, None, "Linear-ramp rule + peer-station comparison", rate_day=b * 4, r2=r2, n=n, peer_msg=msg))
            elif not cond and r2 < 0.9:
                self.drift_on = False
