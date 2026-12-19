"""Central configuration. Every threshold is configurable here or from the dashboard sidebar."""
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
ARTIFACT_DIR = ROOT / "artifacts"
DEFAULT_CSV = DATA_DIR / "dwlr_nagpur.csv"

SEED = 42
INTERVAL_H = 6.0                 # nominal DWLR cadence (4 readings/day)
N_HIST = 8                       # readings of causal history used by both models
MAX_SPAN_H = 120.0               # window (oldest lag -> target) must span <= 5 days, else "cold start"

# ---- chronological split (no random splitting) -----------------------------------------
TRAIN_END = "2024-07-01"         # train: ts <  2024-07-01
VAL_END = "2025-01-01"           # val:   2024-07-01 <= ts < 2025-01-01 ; test: ts >= 2025-01-01

# ---- measurement convention --------------------------------------------------------------
# The CSV column "Groundwater Level Telemetry 6 Hourly (meter)" stores the water level
# RELATIVE TO GROUND as a negative number (-13.21 == 13.21 m below ground level).
# depth_bgl = -raw ; larger depth_bgl  => water table FALLING (depletion)
#                    smaller depth_bgl => water table RISING  (high groundwater)
VALID_DEPTH_MIN = -0.5           # up to 0.5 m above ground tolerated (sensor resolution / artesian)
VALID_DEPTH_MAX = 100.0
SENTINEL_RAW = (1.0,)            # raw value exactly +1.000 repeats thousands of times: placeholder/default code

# ---- global alert thresholds (m bgl) -----------------------------------------------------
# Accepted global thresholds used across stations when station-specific limits are not set:
# critical >= 20.0 m bgl (deep/depleted water table), high <= 2.0 m bgl (shallow/waterlogging risk)
GLOBAL_THRESHOLDS = {
    "critical": 20.0,
    "high": 2.0,
}

# ---- alert actions (general operational suggestions, NOT official policy) ----------------
ACTIONS = {
    "sensor_spike": "Flag the reading, verify the sensor and continue monitoring.",
    "sensor_drop": "Flag the reading, verify the sensor and continue monitoring.",
    "sensor_erratic": "Flag the burst of readings, inspect the sensor and its cabling.",
    "sensor_range": "Reading is outside the physically plausible range or is a placeholder code. Check sensor configuration.",
    "sensor_flatline": "Check whether the transducer is stuck or the logger is repeating its last value; schedule a field visit.",
    "sensor_drift": "Request sensor calibration against a manual dip-meter measurement.",
    "data_gap": "Check sensor connectivity, power and telemetry link.",
    "rapid_change": "Verify with the nearest neighbouring stations and a manual measurement before acting.",
    "depletion_warning": "Increase monitoring frequency and assess local groundwater extraction.",
    "critical_low": "Notify the water manager and recommend a conservation / intervention assessment.",
    "high_groundwater": "Assess waterlogging and local drainage conditions.",
}


@dataclass
class EngineConfig:
    # candidate detection (a reading becomes "suspect" if either model objects)
    z_hi: float = 10.0           # |XGBoost residual| / station sigma  -> suspect on its own
    z_lo: float = 5.0            # ... suspect if Isolation Forest also flags
    tol_z: float = 4.0           # "returned to normal" if within tol of pre-event baseline
    tol_abs: float = 0.30        # metres, lower bound of that tolerance
    confirm_n: int = 3           # suspect readings that fail to return => persistent (genuine) change
    # flatline
    flat_n: int = 12             # identical raw readings in a row (3 days at 6-hourly)
    # persistence / thresholds
    persist_k: int = 3           # consecutive trusted readings beyond a threshold
    hysteresis_m: float = 0.25
    # depletion warning windows: (n_readings, min_net_rise_m, min_share_of_rising_steps)
    depletion_windows: tuple = ((6, 1.0, 0.8), (28, 1.5, 0.6))
    # drift
    drift_window: int = 28
    drift_min_rate: float = 0.01   # m / reading
    drift_min_r2: float = 0.98
    drift_noise_free_std: float = 0.01   # used only when no peer stations are available
    # gaps
    gap_factor: float = 1.5      # gap if dt > 1.5 * 6h
    band_z: float = 3.0          # expected-range band half width in sigmas


SEVERITY = {
    "sensor_spike": "Low", "sensor_drop": "Low", "sensor_erratic": "Medium", "sensor_range": "Low",
    "sensor_flatline": "Medium", "sensor_drift": "Medium", "data_gap": "Low", "rapid_change": "Medium",
    "depletion_warning": "High", "critical_low": "Critical", "high_groundwater": "High",
}
CATEGORY = {k: ("groundwater" if k in ("depletion_warning", "critical_low", "high_groundwater", "rapid_change")
                else "sensor") for k in SEVERITY}
CATEGORY["data_gap"] = "data"
TITLES = {
    "sensor_spike": "Sensor Spike Fault", "sensor_drop": "Sensor Drop Fault", "sensor_erratic": "Erratic Sensor Fault",
    "sensor_range": "Invalid / Out-of-range Reading", "sensor_flatline": "Sensor Flatline",
    "sensor_drift": "Sensor Drift Warning", "data_gap": "Data Gap / Communication Issue",
    "rapid_change": "Rapid Persistent Level Change", "depletion_warning": "Groundwater Depletion Warning",
    "critical_low": "Critical Low Groundwater Alert", "high_groundwater": "High Groundwater Alert",
}
