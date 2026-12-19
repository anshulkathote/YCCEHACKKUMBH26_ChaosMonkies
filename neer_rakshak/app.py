"""NeerRakshak – DWLR groundwater control room (Streamlit).  Run:  streamlit run app.py"""
import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np, pandas as pd, joblib
import plotly.graph_objects as go
import plotly.express as px
import streamlit as st

from jalnetra import config as C
from jalnetra.advisory import answer_situation_question, assess_situation
from jalnetra.alerts import AlertManager
from jalnetra.classifier import Models
from jalnetra.config import EngineConfig
from jalnetra.data_ingestion import load_raw, parse_manual
from jalnetra.preprocessing import preprocess, station_thresholds
from jalnetra.simulation import Simulator, peer_rates

st.set_page_config(page_title="NeerRakshak · DWLR Monitoring", layout="wide")
ss = st.session_state

# ------------------------------------------------------------------ minimal monitoring CSS
st.markdown("""
<style>
.block-container{padding-top:3.2rem;max-width:1440px}
header[data-testid="stHeader"]{background:transparent}
.topbar{display:flex;align-items:center;justify-content:space-between;padding:8px 0 14px;border-bottom:1px solid #e2e8f0;margin-bottom:16px}
.topbar-brand{font-size:1.15rem;font-weight:700;color:#0f172a;letter-spacing:-0.2px}
.topbar-sub{font-size:.8rem;color:#64748b;margin-left:10px;font-weight:400}
.status-chip{font-size:.75rem;font-weight:600;padding:4px 10px;border-radius:999px;background:#f1f5f9;color:#334155}
.status-running{background:#dcfce7;color:#166534}
.status-paused{background:#fef9c3;color:#854d0e}
.page-hdr{margin:0 0 14px}
.page-hdr h2{margin:0;font-size:1.35rem;font-weight:600;color:#0f172a;letter-spacing:-0.2px}
.page-hdr p{margin:2px 0 0;font-size:.86rem;color:#64748b}
.metric-tile{background:#f8fafc;border-radius:8px;padding:12px 14px;margin-bottom:8px}
.metric-tile .l{font-size:.7rem;text-transform:uppercase;letter-spacing:.5px;color:#64748b;font-weight:600}
.metric-tile .v{font-size:1.35rem;font-weight:600;color:#0f172a;line-height:1.3;margin-top:2px}
.metric-tile .s{font-size:.74rem;color:#64748b;margin-top:2px}
.alert-row{border-radius:8px;padding:10px 14px;margin-bottom:8px;background:#f8fafc}
.alert-row .t{font-weight:600;color:#0f172a;font-size:.9rem}
.alert-row .m{font-size:.78rem;color:#64748b;margin-top:2px}
.alert-row .r{margin:4px 0;color:#1e293b;font-size:.86rem}
.sev-Critical{background:#fef2f2}.sev-High{background:#fff7ed}
.sev-Medium{background:#fefce8}.sev-Low{background:#f8fafc}
.pill{display:inline-block;padding:1px 8px;border-radius:999px;font-size:.68rem;font-weight:600;color:#fff;background:#334155;margin-left:8px;vertical-align:middle}
</style>""", unsafe_allow_html=True)

# ------------------------------------------------------------------ cached resources
@st.cache_resource(show_spinner="Loading trained models…")
def get_models():
    return Models()

@st.cache_data(show_spinner="Loading cleaned DWLR data…")
def get_builtin():
    clean = joblib.load(C.ARTIFACT_DIR / "clean.joblib")
    peer = peer_rates(clean[clean["valid"]])
    return clean, peer

def need_artifacts():
    return not (C.ARTIFACT_DIR / "xgb_model.json").exists()

if need_artifacts():
    st.error("Trained models not found. Run `python scripts/train_all.py` once, then restart the app."); st.stop()
M = get_models()

def stats_from_series(depth: pd.Series):
    d = depth.dropna()
    if len(d) < 20:
        return dict(M.default)
    dd = d.diff().dropna()
    mad = 1.4826 * np.median(np.abs(dd - np.median(dd)))
    q1, med, q3 = np.percentile(d, [25, 50, 75])
    ds = float(max(mad, 0.02))
    return dict(med=float(med), iqr=float(max(q3 - q1, .5)), diff_scale=ds,
                sigma_res=float(max(M.default["sigma_res"], 0.5 * ds)), thresholds=station_thresholds(d))

def get_dataset():
    src = ss.get("source", "Built-in Nagpur DWLR dataset")
    if src == "Upload CSV" and ss.get("upload") is not None:
        key = (ss.upload.name, ss.upload.size)
        if ss.get("_up_key") != key:
            clean, rep = preprocess(load_raw(ss.upload))
            ss._up_key, ss._up_clean = key, clean
        return ss._up_clean, None, "uploaded file"
    if src == "Manual entry":
        txt = ss.get("manual_text", "")
        try:
            raw = parse_manual(txt, start=str(ss.get("start_date", pd.Timestamp("2025-01-01"))) + " 00:00")
        except Exception:
            raw = parse_manual("12 12.1 12.2")
        clean, _ = preprocess(raw)
        return clean, None, "manual entry"
    clean, peer = get_builtin()
    return clean, peer, "built-in"

# ------------------------------------------------------------------ simulation control callbacks
def build_sim():
    clean, peer, _ = get_dataset()
    station = ss.get("station") or clean["station"].iloc[0]
    if ss.get("source") == "Manual entry": station = "MANUAL"
    if station not in set(clean["station"]):
        station = clean["station"].iloc[0]
    g = clean[(clean.station == station) & (clean.ts >= pd.Timestamp(ss.get("start_date", pd.Timestamp("2025-01-01"))))]
    g = g.head(int(ss.get("max_readings", 1500)))
    stats = M.station_stats(station) if station in M.stats else stats_from_series(clean[clean.station == station]["depth_bgl"].where(clean.valid))
    thr = dict(C.GLOBAL_THRESHOLDS)
    readings = g[["ts", "raw"]].copy()
    cfg = EngineConfig()
    ss.sim = Simulator(M, readings, station, cfg, thr, stats, peer, None)
    ss.sim_meta = dict(station=station, thr=thr)

def cb_start(): build_sim(); ss.sim_state = "running"
def cb_pause(): ss.sim_state = "paused" if ss.get("sim_state") == "running" else ss.get("sim_state", "idle")
def cb_resume(): ss.sim_state = "running" if ss.get("sim") is not None and ss.get("sim_state") == "paused" else ss.get("sim_state", "idle")
def cb_stop(): ss.sim_state = "stopped" if ss.get("sim") is not None else "idle"
def cb_reset():
    if ss.get("sim") is not None: ss.sim.reset()
    ss.sim = None; ss.sim_state = "idle"

ss.setdefault("sim_state", "idle"); ss.setdefault("sim", None)

# ------------------------------------------------------------------ sidebar (controls only)
with st.sidebar:
    st.markdown("#### Stream Controls")
    st.radio("Data source", ["Built-in Nagpur DWLR dataset", "Upload CSV", "Manual entry"], key="source")
    clean_all, _peer, _lbl = get_dataset()
    if ss.source == "Upload CSV":
        st.file_uploader("CSV (station, timestamp, value)", type="csv", key="upload")
    if ss.source == "Manual entry":
        st.text_area("Depths (m bgl), comma / space separated", key="manual_text", value="12.0 12.1 12.2 12.1 12.3 12.2 12.1 12.2 12.0 12.1 12.2 12.1 12.3 12.2 25.0 12.2 12.1 12.3 12.2 12.1")
    stations = sorted(clean_all["station"].unique())
    if ss.source != "Manual entry":
        st.selectbox("Station", stations, key="station", index=stations.index("Kadholi") if "Kadholi" in stations else 0)
    st.date_input("Start date", value=pd.Timestamp("2025-01-01"), key="start_date",
                  min_value=pd.Timestamp("2022-12-19"), max_value=pd.Timestamp("2026-12-31"))
    st.markdown("#### Playback")
    st.selectbox("Tick interval (s)", [1, 2, 5, 10], key="interval")
    st.select_slider("Speed (readings / tick)", [1, 2, 4, 8, 16, 32], value=1, key="speed")
    st.number_input("Max readings to play", min_value=20, max_value=20000, value=1500, step=10, key="max_readings")
    b = st.columns(2)
    b[0].button("Start", on_click=cb_start, width="stretch", type="primary")
    b[1].button("Pause", on_click=cb_pause, width="stretch")
    b = st.columns(2)
    b[0].button("Resume", on_click=cb_resume, width="stretch")
    b[1].button("Stop", on_click=cb_stop, width="stretch")
    st.button("Reset", on_click=cb_reset, width="stretch")

SIM = ss.get("sim")

# ------------------------------------------------------------------ top bar & navigation
state_cls = "status-running" if ss.sim_state == "running" else "status-paused" if ss.sim_state == "paused" else ""
st.markdown(
    f'<div class="topbar">'
    f'<div><span class="topbar-brand">NeerRakshak</span><span class="topbar-sub">DWLR Groundwater Monitoring System</span></div>'
    f'<span class="status-chip {state_cls}">Stream: {ss.sim_state.upper()}</span>'
    f'</div>',
    unsafe_allow_html=True,
)
page = st.radio(
    "Navigation",
    ["Home", "Live Monitoring", "Anomaly Detection", "Alert History", "Dataset Explorer"],
    horizontal=True,
    label_visibility="collapsed",
)

# ------------------------------------------------------------------ helpers
SYMS = {"sensor_spike": ("Sensor spike", "triangle-up", "#dc2626"), "sensor_drop": ("Sensor drop", "triangle-down", "#dc2626"),
        "sensor_erratic": ("Erratic sensor", "diamond", "#be123c"), "sensor_drift": ("Sensor drift", "hexagon", "#ea580c"),
        "sensor_flatline": ("Flatline", "square", "#7c3aed"), "sensor_range": ("Invalid / out of range", "x", "#64748b"),
        "suspect": ("Suspect (confirming)", "circle-open", "#ca8a04"), "missing": ("Missing data / gap", "x", "#f59e0b")}
GW = {"depletion_warning": ("Genuine depletion", "star", "#f59e0b"), "critical_low": ("Critical low groundwater", "star-square", "#7f1d1d"),
      "high_groundwater": ("High groundwater", "star-diamond", "#06b6d4"), "rapid_change": ("Rapid persistent change", "pentagon", "#2563eb")}

def kpi(col, label, value, sub=""):
    col.markdown(f'<div class="metric-tile"><div class="l">{label}</div><div class="v">{value}</div><div class="s">{sub}</div></div>', unsafe_allow_html=True)

def alert_html(a):
    act = "n/a" if a["actual"] is None or a["actual"] != a["actual"] else f'{a["actual"]:.2f} m bgl'
    exp = "n/a" if a["expected"] is None or a["expected"] != a["expected"] else f'{a["expected"]:.2f} m bgl'
    return (f'<div class="alert-row sev-{a["severity"]}"><div class="t">{a["type"]}<span class="pill">{a["severity"]}</span></div>'
            f'<div class="m">{a["ts"]:%d %b %Y %H:%M} · {a["station"]} · actual {act} · expected {exp}</div>'
            f'<div class="r">{a["reason"]}</div><div class="m"><b>Model:</b> {a["model"]} · <b>Action:</b> {a["action"]}</div></div>')

def make_figure(df, alerts, thr, window):
    d = df.tail(window)
    fig = go.Figure()
    ok = d.dropna(subset=["expected"])
    if len(ok):
        fig.add_trace(go.Scatter(x=ok.ts, y=ok.upper, line=dict(width=0), hoverinfo="skip", showlegend=False))
        fig.add_trace(go.Scatter(x=ok.ts, y=ok.lower, fill="tonexty", fillcolor="rgba(6,182,212,.15)", line=dict(width=0), name="Expected range (±3σ, calibrated)", hoverinfo="skip"))
        fig.add_trace(go.Scatter(x=ok.ts, y=ok.expected, name="XGBoost expected", line=dict(color="#0e7490", width=1.6, dash="dot"),
                                 hovertemplate="%{x|%d %b %H:%M}<br>expected %{y:.2f} m<extra></extra>"))
    v = d.dropna(subset=["depth"])
    fig.add_trace(go.Scatter(x=v.ts, y=v.depth, name="Actual (m bgl)", mode="lines+markers", line=dict(color="#0b2545", width=2.4), marker=dict(size=8, color="#0b2545"),
                             customdata=np.c_[v["z"].fillna(0), v["if_score"].fillna(0), v["label"], v["synthetic"]],
                             hovertemplate="%{x|%d %b %Y %H:%M}<br>depth %{y:.2f} m bgl<br>z=%{customdata[0]:.1f} · IF=%{customdata[1]:.3f}<br>%{customdata[2]}<extra></extra>"))
    if len(v):
        cur = v.iloc[-1]
        fig.add_trace(go.Scatter(x=[cur.ts], y=[cur.depth], name="Current reading", mode="markers",
                                 marker=dict(size=15, color="#06b6d4", line=dict(width=2.5, color="#0b2545")),
                                 hovertemplate="Current: %{y:.2f} m bgl<br>%{x|%d %b %Y %H:%M}<extra></extra>"))
    for lab, (nm, sym, col) in SYMS.items():
        m = d[d["label"] == lab]
        if lab == "missing":
            m = d[(d["label"] == "missing") | (d["gap"].eq(True) if "gap" in d else False)]
            y = m["depth"]
        else:
            y = m["depth"]
        if len(m):
            fig.add_trace(go.Scatter(x=m.ts, y=y.fillna(v["depth"].median() if len(v) else 0), mode="markers", name=nm,
                                     marker=dict(symbol=sym, size=13, color=col, line=dict(width=2, color=col)),
                                     hovertemplate=nm + "<br>%{x|%d %b %H:%M}<br>%{y:.2f} m<extra></extra>"))
    t0 = d.ts.min() if len(d) else None
    for kind, (nm, sym, col) in GW.items():
        pts = [a for a in alerts if a["kind"] == kind and t0 is not None and a["ts"] >= t0 and a["actual"] == a["actual"] and a["actual"] is not None]
        if pts:
            fig.add_trace(go.Scatter(x=[a["ts"] for a in pts], y=[a["actual"] for a in pts], mode="markers", name=nm,
                                     marker=dict(symbol=sym, size=16, color=col, line=dict(width=1.5, color="#0b2545")),
                                     hovertemplate=nm + "<br>%{x|%d %b %H:%M}<br>%{y:.2f} m<extra></extra>"))
    gaps = [a for a in alerts if a["kind"] == "data_gap" and t0 is not None and a["ts"] >= t0]
    if thr.get("critical") is not None:
        fig.add_hline(y=thr["critical"], line=dict(color="#b91c1c", dash="dash"), annotation_text=f"Critical low ≥ {thr['critical']:.1f} m", annotation_position="bottom right")
    if thr.get("high") is not None:
        fig.add_hline(y=thr["high"], line=dict(color="#0891b2", dash="dash"), annotation_text=f"High water ≤ {thr['high']:.1f} m", annotation_position="top right")
    for g in gaps:
        fig.add_vline(x=g["ts"], line=dict(color="#f59e0b", width=1, dash="dot"))

    # Focus y-axis tightly on the visible readings so thresholds far away don't squash the curve
    y_vals = pd.concat([v["depth"], ok["lower"], ok["upper"]]).dropna() if len(ok) else v["depth"].dropna()
    if len(y_vals):
        y_min, y_max = float(y_vals.min()), float(y_vals.max())
        pad = max(0.4, (y_max - y_min) * 0.25)
        fig.update_yaxes(range=[y_max + pad, y_min - pad], title="Depth to water (m below ground) – deeper ↓ means water table falling")
    else:
        fig.update_yaxes(autorange="reversed", title="Depth to water (m below ground) – deeper ↓ means water table falling")
    x_kw = {"title": "Timestamp", "rangeslider": dict(visible=False)}
    if len(d) >= 2:
        x_pad = (d.ts.max() - d.ts.min()) * 0.04
        x_kw["range"] = [d.ts.min(), d.ts.max() + x_pad]
    fig.update_layout(height=600, margin=dict(l=10, r=10, t=30, b=10), template="plotly_white", hovermode="x unified",
                      legend=dict(orientation="h", y=-0.18), xaxis=x_kw)
    return fig

def hero(title, sub):
    st.markdown(f'<div class="page-hdr"><h2>{title}</h2><p>{sub}</p></div>', unsafe_allow_html=True)

def load_json(name):
    p = C.ARTIFACT_DIR / name
    return json.load(open(p)) if p.exists() else None


def render_advisory_and_qa(ctx, key_prefix):
    st.markdown("#### Situational Advisory & Farmer Guidance")
    status = ctx.get("status", "stable")
    if status == "critical_low":
        st.error(ctx["headline"])
    elif status in ("falling", "high_water"):
        st.warning(ctx["headline"])
    else:
        st.info(ctx["headline"])

    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**Preventive & Conservation Measures**")
        for item in ctx.get("preventive", []):
            st.markdown(f"- {item}")
    with c2:
        st.markdown("**Farmer Crop & Care Guidance**")
        st.markdown(f"- {ctx.get('farmer_avoid', '')}")
        for item in ctx.get("farmer_care", []):
            st.markdown(f"- {item}")

    st.markdown("#### Situation Q&A Assistant")
    st.caption("Ask questions about current DWLR levels, alerts, conservation, or farmer crop guidance.")
    hist_key = f"qa_history_{key_prefix}"
    ss.setdefault(hist_key, [])
    with st.form(f"qa_form_{key_prefix}", clear_on_submit=True):
        q_col, b_col = st.columns([5, 1])
        q = q_col.text_input("Question", placeholder="e.g., What crops should farmers avoid right now?", label_visibility="collapsed")
        asked = b_col.form_submit_button("Ask", width="stretch")
    if asked and q.strip():
        ans = answer_situation_question(q.strip(), ctx)
        ss[hist_key].append((q.strip(), ans))
        ss[hist_key] = ss[hist_key][-5:]
    for user_q, bot_a in reversed(ss[hist_key]):
        st.markdown(f"**You:** {user_q}")
        st.markdown(bot_a)
        st.divider()

# ------------------------------------------------------------------ pages
def render_live():
    sim = ss.get("sim")
    if sim is None:
        st.info("Select a station in the sidebar and click Start to begin live telemetry.")
        return
    if ss.sim_state == "running":
        sim.tick(int(ss.speed))
        if sim.done:
            ss.sim_state = "finished"; st.rerun()
    df = sim.frame()
    alerts = sim.alerts.items
    last = df.iloc[-1] if len(df) else None
    meta = ss.sim_meta
    r1 = st.columns(4)
    kpi(r1[0], "Latest Reading", "–" if last is None or last.depth != last.depth else f"{last.depth:.2f} m", "depth below ground")
    kpi(r1[1], "Expected (XGBoost)", "–" if last is None or last.expected != last.expected else f"{last.expected:.2f} m", "one-step prediction")
    kpi(r1[2], "System Status", sim.status().split(" – ")[0].replace("Suspected anomaly", "Suspect"), sim.status() if " – " in sim.status() else "nominal")
    kpi(r1[3], "Last Timestamp", "–" if last is None else f"{last.ts:%d %b %H:%M}", "–" if last is None else f"{last.ts:%Y} · 6h cadence")
    r2 = st.columns(4)
    kpi(r2[0], "Readings Processed", f"{len(df):,}", f"of {len(sim.df):,} queued")
    kpi(r2[1], "Sensor Faults", sum(1 for a in alerts if a["category"] != "groundwater"), "spike · drop · flatline · gap")
    kpi(r2[2], "Groundwater Alerts", sum(1 for a in alerts if a["kind"] in ("depletion_warning", "critical_low", "high_groundwater")), "depletion · critical · high")
    kpi(r2[3], "Isolation Score", "–" if last is None or last.if_score != last.if_score else f"{last.if_score:+.3f}", f"threshold {M.if_thr:.3f} · z={0 if last is None or last.z != last.z else last.z:.1f}")
    if len(df):
        st.plotly_chart(make_figure(df, alerts, meta["thr"], int(ss.get("window", 80))), width="stretch", key="live_chart")
    st.markdown("#### Recent Alerts")
    if not alerts:
        st.caption("No alerts recorded.")
    for a in reversed(alerts[-6:]):
        st.markdown(alert_html(a), unsafe_allow_html=True)
    ctx = assess_situation(df, alerts, meta["thr"], meta["station"])
    render_advisory_and_qa(ctx, "live")

if page == "Home":
    hero("Monitoring Console", "Real-time DWLR groundwater telemetry, sensor fault filtering, and alert management")
    clean, _p = get_builtin()
    c = st.columns(4)
    kpi(c[0], "Total Records", f"{len(clean):,}", "Nagpur DWLR telemetry")
    kpi(c[1], "Monitored Stations", clean.station.nunique(), "6-hourly cadence")
    kpi(c[2], "Critical Threshold", f"{C.GLOBAL_THRESHOLDS['critical']:.1f} m", "global bgl limit")
    kpi(c[3], "High-Water Threshold", f"{C.GLOBAL_THRESHOLDS['high']:.1f} m", "global bgl limit")
    st.markdown("#### Active Stream")
    if SIM is None:
        st.caption("No active stream. Use the left sidebar to choose a station and click Start, then switch to Live Monitoring.")
        stn = ss.get("station") or clean["station"].iloc[0]
        hist_df = clean[(clean["station"] == stn) & clean["valid"]].tail(24)
        ctx = assess_situation(hist_df, [], C.GLOBAL_THRESHOLDS, stn)
    else:
        st.write(f"Station **{ss.sim_meta['station']}** · Status: **{SIM.status()}** · {len(SIM.rows):,} readings processed · {len(SIM.alerts.items)} alerts")
        ctx = assess_situation(SIM.frame(), SIM.alerts.items, ss.sim_meta["thr"], ss.sim_meta["station"])
    render_advisory_and_qa(ctx, "home")

elif page == "Live Monitoring":
    hero("Live Monitoring", "Sequential 6-hourly telemetry stream with real-time fault filtering")
    st.slider("Chart window (readings)", 20, 500, 80, 10, key="window")
    st.fragment(render_live, run_every=(float(ss.interval) if ss.sim_state == "running" else None))()

elif page == "Anomaly Detection":
    hero("Anomaly Detection", "How the two models and the temporal rules classified every reading")
    if SIM is None or not SIM.rows:
        st.info("Run a simulation first (Live Monitoring ▶ Start).")
    else:
        df = SIM.frame(); d2 = df.dropna(subset=["z"])
        a, b = st.columns(2)
        cnt = df["label"].value_counts().rename_axis("label").reset_index(name="readings")
        a.plotly_chart(px.bar(cnt, x="label", y="readings", color="label", template="plotly_white", title="Reading classes"), width="stretch")
        b.plotly_chart(px.scatter(d2, x="z", y="if_score", color="label", hover_data=["ts", "depth"], template="plotly_white",
                                  title="XGBoost residual z vs Isolation-Forest score", labels={"z": "residual z (XGBoost)", "if_score": "IF decision score (lower = more isolated)"}), width="stretch")
        st.markdown("##### Reading log (newest first)")
        st.dataframe(df[["ts", "depth", "expected", "z", "if_score", "if_flag", "label", "state", "synthetic"]].iloc[::-1].head(500), width="stretch", height=320)
    st.markdown("##### Classification rules")
    st.table(pd.DataFrame([
        ("Isolated spike / drop", "Suspect → returns within ±tol of the pre-event baseline in < 3 readings", "Sensor spike / drop fault (crisis suppressed)"),
        ("Gradual persistent deterioration", "Net depth rise ≥ 1.0 m in 6 readings (80 % rising) or ≥ 1.5 m in 28 readings", "Groundwater depletion warning"),
        ("Persistent critical condition", "≥ k trusted readings with depth ≥ critical threshold", "Critical low-groundwater alert"),
        ("Persistent high groundwater", "≥ k trusted readings with depth ≤ high threshold", "High-groundwater alert"),
        ("Repeated identical readings", "≥ N identical raw values", "Sensor flatline"),
        ("Missing readings / timestamp gap", "No value, or Δt > 9 h", "Data gap / communication issue"),
        ("Gradual sensor drift", "Near-perfect linear ramp (R² ≥ 0.98) that peer stations do not share", "Sensor drift warning (crisis alerts flagged 'verify')"),
        ("Stable new level after suspect readings", "≥ 3 suspect readings on the same side of the baseline", "Rapid persistent change (genuine, verify)"),
    ], columns=["Event", "Rule", "Classification"]))

elif page == "Alert History":
    hero("Alert History", "Every alert from the current simulation, filterable and exportable")
    if SIM is None or not SIM.alerts.items:
        st.info("No alerts yet – start a simulation.")
    else:
        df = SIM.alerts.df()
        f1, f2 = st.columns(2)
        sev = f1.multiselect("Severity", ["Critical", "High", "Medium", "Low"], default=["Critical", "High", "Medium", "Low"])
        cat = f2.multiselect("Category", ["sensor", "groundwater", "data"], default=["sensor", "groundwater", "data"])
        df = df[df.severity.isin(sev) & df.category.isin(cat)].sort_values("ts", ascending=False)
        st.dataframe(df.drop(columns=["kind"]), width="stretch", height=480, hide_index=True)
        st.download_button("Export CSV", df.to_csv(index=False).encode(), "neerrakshak_alerts.csv", "text/csv")

elif page == "Dataset Explorer":
    hero("Dataset Explorer", "Inspection report for the loaded DWLR dataset (raw values are preserved)")
    clean, peer, lbl = get_dataset()
    tm = load_json("train_metrics.json")
    c = st.columns(5)
    kpi(c[0], "Rows", f"{len(clean):,}"); kpi(c[1], "Stations", clean.station.nunique()); kpi(c[2], "Valid readings", f"{int(clean.valid.sum()):,}")
    kpi(c[3], "Sentinel (+1.000)", int((clean.qc_reason == "sentinel").sum())); kpi(c[4], "Out of range", int((clean.qc_reason == "out_of_range").sum()))
    stn = st.selectbox("Station", sorted(clean.station.unique()), key="explore_station")
    g = clean[clean.station == stn]
    fig = go.Figure(go.Scatter(x=g.ts, y=g.depth_bgl.where(g.valid), mode="lines", line=dict(color="#0e7490"), name="valid depth"))
    bad = g[~g.valid & g.raw.notna()]
    fig.add_trace(go.Scatter(x=bad.ts, y=bad.depth_bgl.clip(-5, 60), mode="markers", marker=dict(color="#dc2626", symbol="x"), name="QC-rejected (clipped for display)"))
    fig.update_yaxes(autorange="reversed", title="Depth (m bgl)"); fig.update_layout(template="plotly_white", height=380, title=f"{stn} – full history")
    st.plotly_chart(fig, width="stretch")
    summ = clean[clean.valid].groupby("station").agg(readings=("depth_bgl", "size"), first=("ts", "min"), last=("ts", "max"), median_m=("depth_bgl", "median"),
                                                      p05=("depth_bgl", lambda x: x.quantile(.05)), p95=("depth_bgl", lambda x: x.quantile(.95)), max_m=("depth_bgl", "max"))
    summ = summ.round({"median_m": 2, "p05": 2, "p95": 2, "max_m": 2})
    st.markdown("##### Station summary (valid readings, m bgl)"); st.dataframe(summ, width="stretch", height=320)
    if "lat" in clean.columns:
        loc = clean.groupby("station").agg(lat=("lat", "first"), lon=("lon", "first"), median_depth=("depth_bgl", "median")).reset_index()
        st.plotly_chart(px.scatter(loc, x="lon", y="lat", color="median_depth", hover_name="station", color_continuous_scale="Blues", template="plotly_white", height=420,
                                   title="Station locations coloured by median depth (m bgl)"), width="stretch")
    if tm:
        st.markdown("##### Preprocessing report"); st.json(tm["preprocess"])
    st.markdown("##### Raw sample"); st.dataframe(g.head(200), width="stretch", height=240)
