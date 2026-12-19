"""Alert construction (messages are generated from observed numbers) and the alert store."""
import itertools
import pandas as pd
from . import config as C

_ids = itertools.count(1)


def _fmt(x, nd=2):
    return "n/a" if x is None or x != x else f"{x:.{nd}f}"


def make_alert(kind, ts, station, actual=None, expected=None, model="", detail=None, actions=None):
    d = detail or {}
    A, E = _fmt(actual), _fmt(expected)
    msg = {
        "sensor_spike": f"Reading of {A} m bgl is far above the expected {E} m and returned to its normal range on the next reading(s) "
                        f"(|z|={_fmt(d.get('z'),1)}). Classified as a probable sensor spike. Groundwater crisis alert suppressed.",
        "sensor_drop": f"Reading of {A} m bgl is far below the expected {E} m and returned to its normal range on the next reading(s) "
                       f"(|z|={_fmt(d.get('z'),1)}). Classified as a probable sensor drop. Groundwater alert suppressed.",
        "sensor_erratic": f"{d.get('n','Several')} consecutive readings deviated from the baseline {E} m in opposite directions "
                          f"without a stable new level. Treated as an erratic sensor burst, not a groundwater change.",
        "sensor_range": f"Raw value {_fmt(d.get('raw'))} is {d.get('why','invalid')}. Reading excluded from modelling.",
        "sensor_flatline": f"The same raw value ({_fmt(d.get('raw'))}) has repeated for {d.get('n')} consecutive readings "
                           f"({d.get('n',0)*6} h). A real aquifer rarely stays identical to 0.01 m for this long.",
        "sensor_drift": f"Readings follow a steady ramp of {_fmt(d.get('rate_day'),3)} m/day (R²={_fmt(d.get('r2'),3)}) over {d.get('n')} readings "
                        f"that {d.get('peer_msg','is noise-free and unlike natural variability')}. Probable sensor drift.",
        "data_gap": f"No valid reading for {_fmt(d.get('gap_h'),0)} h ({d.get('missed','?')} expected reading(s) missing). Possible telemetry or power issue.",
        "rapid_change": f"Depth moved from a baseline of {E} m to {A} m and stayed there for {d.get('n')} readings "
                        f"({'deeper, i.e. water table falling' if d.get('dir',1)>0 else 'shallower, i.e. water table rising'}). "
                        f"Not a transient fault; treated as a genuine but unusually rapid change.",
        "depletion_warning": f"Groundwater depth increased persistently: +{_fmt(d.get('rise'))} m over {d.get('n')} readings "
                             f"({_fmt(d.get('share_up')*100 if d.get('share_up') is not None else None,0)}% of steps rising), now {A} m bgl. "
                             f"This indicates a falling groundwater table.",
        "critical_low": f"Depth {A} m bgl has been at or beyond the critical threshold of {_fmt(d.get('thr'))} m bgl for {d.get('k')} consecutive trusted readings. "
                        f"The deterioration is persistent.",
        "high_groundwater": f"Depth {A} m bgl has been at or shallower than the high-water threshold of {_fmt(d.get('thr'))} m bgl for {d.get('k')} consecutive "
                            f"trusted readings, indicating an unusually shallow groundwater table.",
    }[kind]
    if d.get("drift_suspected"):
        msg += " Caution: sensor drift is suspected at this station, so verify with a manual measurement before intervening."
    return dict(id=next(_ids), ts=pd.Timestamp(ts), station=station, kind=kind, type=C.TITLES[kind], severity=C.SEVERITY[kind],
                category=C.CATEGORY[kind], drift_suspected=bool(d.get("drift_suspected")), actual=actual, expected=expected, reason=msg, model=model,
                action=(actions or C.ACTIONS)[kind], note="General operational suggestion (configurable); not official policy.")


class AlertManager:
    def __init__(self):
        self.items = []

    def add(self, alerts):
        self.items.extend(alerts)

    def reset(self):
        self.items = []

    def df(self):
        cols = ["id", "ts", "station", "type", "severity", "category", "actual", "expected", "reason", "model", "action", "kind"]
        return pd.DataFrame(self.items, columns=cols) if self.items else pd.DataFrame(columns=cols)

    def count(self, category=None):
        return sum(1 for a in self.items if category is None or a["category"] == category)
