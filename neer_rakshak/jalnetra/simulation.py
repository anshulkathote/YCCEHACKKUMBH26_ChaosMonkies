"""Sequential, one-reading-at-a-time simulation of a live DWLR stream."""
import numpy as np
import pandas as pd
from . import config as C
from .classifier import StationEngine, Models
from .alerts import AlertManager


def peer_rates(valid: pd.DataFrame, window=28):
    """Causal peer trend: for every timestamp, the median across ALL stations of (depth_t - depth_{t-window}) / window
    on the 6-hourly grid (m / reading). Used only to tell sensor drift (peers don't share it) from regional trends."""
    wide = valid.assign(g=valid["ts"].dt.floor("6h")).pivot_table(index="g", columns="station", values="depth_bgl", aggfunc="first")
    wide = wide.asfreq("6h")
    rate = (wide - wide.shift(window)).median(axis=1, skipna=True) / window
    return rate


class Simulator:
    def __init__(self, models: Models, readings: pd.DataFrame, station, cfg=None, thresholds=None, stats=None,
                 peer=None, actions=None):
        """readings: columns ts, raw (chronological, one station). raw may contain NaN (missing)."""
        self.m, self.station, self.peer = models, station, peer
        self.df = readings.sort_values("ts").reset_index(drop=True)
        self.engine = StationEngine(station, models, cfg, thresholds, stats, actions)
        self.alerts = AlertManager()
        self.reset()

    def reset(self):
        self.i = 0
        self.rows = []
        self.engine.reset()
        self.alerts.reset()
        self.state = "idle"

    @property
    def done(self):
        return self.i >= len(self.df)

    def _peer(self, ts):
        if self.peer is None:
            return None
        v = self.peer.get(pd.Timestamp(ts).floor("6h"), np.nan)
        return None if v != v else float(v)

    def tick(self, n=1):
        new = []
        for _ in range(n):
            if self.done:
                break
            r = self.df.iloc[self.i]; self.i += 1
            res = self.engine.step(r["ts"], r["raw"], self._peer(r["ts"]))
            for ts, lab in res.pop("retro"):
                for row in reversed(self.rows):
                    if row["ts"] == ts:
                        row["label"] = lab; break
            self.alerts.add(res["alerts"])
            res["state"] = res.get("state") or ("critical_low" if self.engine.crit_on else "high_gw" if self.engine.high_on
                                               else "depletion" if self.engine.depl_on else "normal")
            res["n_alerts"] = len(res["alerts"])
            res["synthetic"] = bool(r["synthetic"]) if "synthetic" in self.df.columns else False
            self.rows.append(res); new.append(res)
        return new

    def frame(self, last=None):
        rows = self.rows[-last:] if last else self.rows
        return pd.DataFrame([{k: v for k, v in r.items() if k != "alerts"} for r in rows])

    def status(self):
        if not self.rows:
            return "Waiting for data"
        e = self.engine
        if e.pending: return "Suspected anomaly – confirming"
        if e.crit_on: return "CRITICAL LOW GROUNDWATER"
        if e.high_on: return "HIGH GROUNDWATER"
        if e.depl_on: return "Depletion warning"
        last = self.rows[-1]["label"]
        if last.startswith("sensor") or last == "missing": return "Sensor fault – crisis alerts suppressed"
        return "Normal"
