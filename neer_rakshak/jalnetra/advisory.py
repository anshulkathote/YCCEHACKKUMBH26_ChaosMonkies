"""Concise situational groundwater advisory, farmer guidance, and scoped Q&A bot."""
from __future__ import annotations

import re
from typing import Any

import pandas as pd

_DOMAIN_KEYWORDS = {
    "dwlr", "water", "groundwater", "level", "depth", "bgl", "reading", "readings",
    "station", "nagpur", "trend", "falling", "rising", "deplete", "depletion",
    "scarce", "scarcity", "critical", "threshold", "alert", "alerts", "anomaly",
    "fault", "spike", "drop", "drift", "flatline", "gap", "sensor", "xgboost",
    "isolation", "predict", "prediction", "expected", "prevent", "preventive",
    "conserve", "conservation", "save", "measure", "measures", "action", "actions",
    "farmer", "farmers", "farm", "farming", "crop", "crops", "plant", "planting",
    "sow", "sowing", "avoid", "irrigate", "irrigation", "drip", "sprinkler",
    "recharge", "rainwater", "borewell", "well", "pump", "pumping", "soil",
    "mulch", "mulching", "situation", "status", "summary", "recommend",
    "recommendation", "advice", "care", "rice", "paddy", "sugarcane", "millet",
    "pulses", "soybean", "wheat", "cotton", "ban", "limit",
}

_REFUSAL = (
    "I can only answer questions about the current DWLR groundwater situation, "
    "recent readings, alerts, conservation measures, and farmer crop guidance. "
    "Please ask a question related to the groundwater status."
)


def assess_situation(
    df: pd.DataFrame | None,
    alerts: list[dict[str, Any]] | None,
    thr: dict[str, float] | None,
    station: str,
) -> dict[str, Any]:
    """Summarize recent DWLR readings into concise preventive and farmer guidance."""
    thr = thr or {}
    alerts = alerts or []
    crit_thr = thr.get("critical")
    high_thr = thr.get("high")

    valid = pd.DataFrame()
    if df is not None and len(df):
        col = "depth" if "depth" in df.columns else "depth_bgl"
        if col in df.columns:
            valid = df.dropna(subset=[col]).copy()
            if col != "depth":
                valid["depth"] = valid[col]
        if "label" in valid.columns:
            trusted = valid[~valid["label"].isin(
                {"sensor_spike", "sensor_drop", "sensor_erratic", "sensor_flatline", "sensor_range"}
            )]
            if len(trusted) >= 3:
                valid = trusted

    if len(valid) < 2:
        return {
            "station": station,
            "status": "insufficient_data",
            "headline": f"{station}: Waiting for enough valid readings to assess trend.",
            "latest_depth": None if not len(valid) else float(valid["depth"].iloc[-1]),
            "delta_recent": 0.0,
            "trend_label": "Insufficient data",
            "recent_alerts": [a["type"] for a in alerts[-3:]],
            "preventive": [
                "Keep telemetry running to establish a baseline before adjusting extraction.",
                "Verify sensor health if readings are missing or flagged as faults.",
            ],
            "farmer_avoid": "No crop restrictions yet — awaiting baseline readings.",
            "farmer_care": [
                "Use standard soil-moisture checks before scheduling irrigation.",
                "Maintain bunds and field channels to capture any rainfall.",
            ],
        }

    recent = valid.tail(16)
    latest = float(recent["depth"].iloc[-1])
    baseline = float(recent["depth"].iloc[0])
    delta = latest - baseline  # positive = deeper = water table falling

    recent_gw_kinds = {a.get("kind") for a in alerts[-10:] if a.get("category") == "groundwater"}
    is_critical = (crit_thr is not None and latest >= crit_thr) or ("critical_low" in recent_gw_kinds)
    is_high = (high_thr is not None and latest <= high_thr) or ("high_groundwater" in recent_gw_kinds)
    is_falling = delta >= 0.35 or ("depletion_warning" in recent_gw_kinds)
    is_rising = delta <= -0.35

    if is_critical:
        status = "critical_low"
        headline = f"{station}: Critical low groundwater ({latest:.2f} m bgl, {delta:+.2f} m recent change) — urgent conservation needed."
        trend_label = "Critical depletion"
        preventive = [
            "Halt non-essential borewell pumping and enforce community extraction schedules.",
            "Prioritize drinking-water reserves and divert runoff into recharge pits/check dams.",
            "Audit nearby pumps for leaks or over-drawal immediately.",
        ]
        farmer_avoid = "Avoid water-intensive crops: **paddy/rice, sugarcane, banana, summer maize**."
        farmer_care = [
            "Switch to **drip or micro-sprinkler** irrigation; irrigate only at dawn/dusk.",
            "Apply **organic mulching** to cut evaporation loss by 25–30%.",
            "Prefer drought-tolerant, short-duration crops (**millets, pulses, sorghum, chickpea**).",
        ]
    elif is_falling:
        status = "falling"
        headline = f"{station}: Groundwater declining ({latest:.2f} m bgl, {delta:+.2f} m deeper recently) — water scarcity risk."
        trend_label = "Falling / Depleting"
        preventive = [
            "Cut groundwater pumping hours by 20–30% and stagger borewell schedules.",
            "Clear silt from recharge shafts, percolation tanks, and farm ponds.",
            "Monitor daily DWLR readings for continued decline toward the critical limit.",
        ]
        farmer_avoid = "Avoid high-water crops: **flooded paddy, sugarcane, water-heavy vegetables**."
        farmer_care = [
            "Adopt **drip/furrow** irrigation instead of flood irrigation.",
            "Irrigate during cool hours (early morning/evening) and use crop-residue mulch.",
            "Choose low-water varieties (**moong, urad, bajra, jowar, soybean**).",
        ]
    elif is_high:
        status = "high_water"
        headline = f"{station}: High water table ({latest:.2f} m bgl, {delta:+.2f} m recent change) — waterlogging risk."
        trend_label = "High water table"
        preventive = [
            "Pause artificial recharge inflows and keep surface drains clear.",
            "Inspect low-lying basements, wells, and embankments for seepage.",
        ]
        farmer_avoid = "Avoid waterlogging-sensitive crops in low plots: **pulses, groundnut, young orchards without drainage**."
        farmer_care = [
            "Open field drainage channels and use **raised-bed** planting.",
            "Reduce or skip scheduled irrigation until depth recedes.",
        ]
    else:
        status = "stable"
        trend_label = "Recovering" if is_rising else "Stable"
        headline = f"{station}: Groundwater {trend_label.lower()} ({latest:.2f} m bgl, {delta:+.2f} m recent change)."
        preventive = [
            "Maintain balanced pumping and keep rainwater harvesting structures clean.",
            "Continue routine DWLR monitoring to catch early seasonal drops.",
        ]
        farmer_avoid = "No strict crop bans, but avoid wasteful flood irrigation."
        farmer_care = [
            "Use scheduled irrigation based on soil moisture rather than fixed timers.",
            "Practice mulching and bunding to retain soil moisture.",
        ]

    return {
        "station": station,
        "status": status,
        "headline": headline,
        "latest_depth": latest,
        "delta_recent": delta,
        "trend_label": trend_label,
        "recent_alerts": [a["type"] for a in alerts[-3:]],
        "preventive": preventive,
        "farmer_avoid": farmer_avoid,
        "farmer_care": farmer_care,
    }


def _is_domain_question(question: str) -> bool:
    q = question.lower().strip()
    if not q:
        return False
    tokens = set(re.findall(r"[a-z0-9_]+", q))
    if tokens & _DOMAIN_KEYWORDS:
        return True
    # Allow short follow-ups that clearly refer to the current state
    if any(p in q for p in ("what should we do", "what to do", "what happens", "is it safe", "is water")):
        return True
    return False


def answer_situation_question(question: str, ctx: dict[str, Any]) -> str:
    """Answer only questions grounded in the current DWLR situation; refuse off-topic queries."""
    if not _is_domain_question(question):
        return _REFUSAL

    q = question.lower()
    station = ctx.get("station", "Unknown")
    latest = ctx.get("latest_depth")
    delta = ctx.get("delta_recent", 0.0)
    trend = ctx.get("trend_label", "Unknown")
    depth_str = "n/a" if latest is None else f"{latest:.2f} m bgl"

    if any(w in q for w in ("crop", "crops", "plant", "sow", "avoid", "farmer", "farm", "irrigat", "care", "mulch")):
        care_txt = " ".join(f"• {c}" for c in ctx.get("farmer_care", []))
        return (
            f"**Farmer Guidance ({station} · {trend}, {depth_str}):**\n"
            f"- **Crops to avoid:** {ctx.get('farmer_avoid', 'N/A')}\n"
            f"- **Care to take:** {care_txt}"
        )

    if any(w in q for w in ("prevent", "preventive", "conserve", "conservation", "save", "measure", "action", "what should")):
        prev_txt = " ".join(f"• {p}" for p in ctx.get("preventive", []))
        return f"**Preventive & Conservation Measures ({station} · {trend}):**\n{prev_txt}"

    if any(w in q for w in ("alert", "anomaly", "fault", "spike", "drop", "drift", "flatline", "sensor")):
        rec = ctx.get("recent_alerts") or []
        al_str = ", ".join(rec) if rec else "No recent alerts"
        return (
            f"**Alerts & Anomaly Status ({station}):** Latest reading is **{depth_str}** "
            f"({trend}, recent change {delta:+.2f} m). Recent alerts: **{al_str}**. "
            "Sensor faults (spikes/drops/flatlines) are filtered before raising groundwater crisis alerts."
        )

    # Default situational summary answer
    prev_first = (ctx.get("preventive") or ["Continue routine monitoring."])[0]
    return (
        f"**Current Situation ({station}):** Depth is **{depth_str}** ({trend}, "
        f"recent change **{delta:+.2f} m**). {ctx.get('farmer_avoid', '')} "
        f"**Key action:** {prev_first}"
    )
