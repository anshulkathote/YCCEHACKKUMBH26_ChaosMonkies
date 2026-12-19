# %% [markdown]
# NeerRakshak — Model Performance & Evaluation
# Run in VS Code (Run Python File ▶ or Run Cell) or in Google Colab (!python evaluate_models.py).
# Computes, displays, and stores evaluation results in `artifacts/`.

# %%
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from jalnetra import config as C
from jalnetra.classifier import Models
from jalnetra.evaluate import run_all
from jalnetra import synthetic as S


def ensure_artifacts():
    """Ensure trained model artifacts exist; if missing, run training."""
    required = [C.ARTIFACT_DIR / "xgb_model.json", C.ARTIFACT_DIR / "iforest.joblib", C.ARTIFACT_DIR / "clean.joblib"]
    if all(p.exists() for p in required):
        return
    print("Trained artifacts not found. Running training pipeline first...")
    import subprocess
    subprocess.check_call([sys.executable, str(ROOT / "scripts" / "train_all.py")])


def generate_charts(tm: dict | None, ev: dict, show: bool = False):
    """Generate high-DPI PNG evaluation charts and save them to artifacts/charts/."""
    if not show:
        matplotlib.use("Agg")
    plt.rcParams.update({"axes.spines.top": False, "axes.spines.right": False, "font.size": 10})

    charts_dir = C.ARTIFACT_DIR / "charts"
    charts_dir.mkdir(parents=True, exist_ok=True)
    saved = []

    def save_fig(fig, filename):
        out = charts_dir / filename
        fig.tight_layout()
        fig.savefig(out, dpi=180, bbox_inches="tight")
        if show:
            plt.show()
        plt.close(fig)
        saved.append(out)

    # 1. XGBoost vs Persistence MAE
    if tm and "xgb" in tm:
        splits = list(tm["xgb"].keys())
        xgb_mae = [tm["xgb"][k]["level_MAE"] for k in splits]
        per_mae = [tm["xgb"][k]["persistence_MAE"] for k in splits]
        x = np.arange(len(splits))
        w = 0.35
        fig, ax = plt.subplots(figsize=(7, 4.2))
        b1 = ax.bar(x - w / 2, xgb_mae, w, label="XGBoost MAE (m)", color="#0b2545")
        b2 = ax.bar(x + w / 2, per_mae, w, label="Persistence MAE (m)", color="#94a3b8")
        ax.bar_label(b1, fmt="%.4f", padding=3, fontsize=8)
        ax.bar_label(b2, fmt="%.4f", padding=3, fontsize=8)
        ax.set_xticks(x, splits)
        ax.set_ylabel("MAE (m)")
        ax.set_title("1. XGBoost vs Persistence Baseline (MAE)")
        ax.legend()
        ax.grid(axis="y", alpha=0.25)
        save_fig(fig, "1_xgb_vs_persistence.png")

    # 2. Residual Distribution
    if tm and "residual_hist" in tm:
        h = tm["residual_hist"]
        edges = np.linspace(-3, 3, 61)
        mid = (edges[:-1] + edges[1:]) / 2
        fig, ax = plt.subplots(figsize=(7.5, 4.2))
        for k, col in zip(["train", "val", "test"], ["#94a3b8", "#06b6d4", "#0b2545"]):
            cnts = np.array(h[k], dtype=float)
            ax.plot(mid, cnts / cnts.sum(), label=k, color=col, linewidth=2)
        ax.set_xlabel("Residual (actual - expected, m; clipped to +/-3 m)")
        ax.set_ylabel("Share")
        ax.set_title("2. Prediction-Residual Distribution")
        ax.legend()
        ax.grid(alpha=0.25)
        save_fig(fig, "2_residual_distribution.png")

    # 3. Point-level False-Positive Rate
    pl = ev["point_level"]
    fp_items = list(pl["false_positive_rate_clean_test_points"].items())
    methods = [k.replace(" (", "\n(") for k, _ in fp_items]
    rates = [v * 100.0 for _, v in fp_items]
    fig, ax = plt.subplots(figsize=(7, 4.2))
    bars = ax.bar(methods, rates, color=["#0b2545", "#06b6d4", "#f59e0b"], width=0.55)
    ax.bar_label(bars, fmt="%.2f%%", padding=3, fontsize=9)
    ax.set_ylabel("False-Positive Rate (%)")
    ax.set_title("3. False-Positive Rate on Clean Held-Out Test Points")
    ax.set_ylim(0, max(rates) * 1.25)
    ax.grid(axis="y", alpha=0.25)
    save_fig(fig, "3_false_positive_rate.png")

    # 4. Recall by Injected Magnitude (Spike vs Drop)
    rec_df = pd.DataFrame(pl["recall_by_magnitude"])
    kinds = ["spike (depth up)", "drop (depth down)"]
    mags = ["1-3", "3-6", "6-10", "10-15"]
    method_order = [
        ("XGBoost residual rule (|z|>=z_hi)", "#0b2545"),
        ("Isolation Forest flag", "#06b6d4"),
        ("Combined candidate rule (engine)", "#f59e0b"),
    ]
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.4), sharey=True)
    x = np.arange(len(mags))
    w = 0.25
    for ax, kind in zip(axes, kinds):
        sub = rec_df[rec_df["kind"] == kind]
        for i, (mname, col) in enumerate(method_order):
            vals = [float(sub[(sub["method"] == mname) & (sub["magnitude_m"] == mg)]["recall"].iloc[0]) for mg in mags]
            ax.bar(x + (i - 1) * w, vals, w, label=mname, color=col)
        ax.set_xticks(x, mags)
        ax.set_xlabel("Injected magnitude (m)")
        ax.set_title(kind.title())
        ax.set_ylim(0, 1.08)
        ax.grid(axis="y", alpha=0.25)
    axes[0].set_ylabel("Recall")
    axes[1].legend(loc="lower right", fontsize=8)
    fig.suptitle("4. Single-Reading Injection Recall by Magnitude", y=1.02, fontweight="bold")
    save_fig(fig, "4_recall_by_magnitude.png")

    # 5. Fault vs Real-Event Discrimination Suite
    es_df = pd.DataFrame(ev["event_suite"]).T.rename_axis("scenario").reset_index()
    x = np.arange(len(es_df))
    w = 0.26
    fig, ax = plt.subplots(figsize=(10, 4.5))
    ax.bar(x - w, es_df["correct"], w, label="Correctly classified", color="#0b2545")
    ax.bar(x, es_df["false_crisis"], w, label="False crisis (NeerRakshak)", color="#06b6d4")
    ax.bar(x + w, es_df["naive_false_crisis"], w, label="False crisis (Naive no-QC)", color="#dc2626")
    ax.set_xticks(x, es_df["scenario"])
    ax.set_ylabel("Rate (0 - 1)")
    ax.set_ylim(0, 1.12)
    ax.set_title("5. Fault vs Real-Event Discrimination Suite")
    ax.legend()
    ax.grid(axis="y", alpha=0.25)
    save_fig(fig, "5_event_suite_discrimination.png")

    # 6. Untouched Real Test Data Alerts per 1,000 Readings
    cr = ev["clean_real_test_run"]["per_1000_readings"]
    cr_df = pd.DataFrame([{"kind": k, "rate": v} for k, v in cr.items()]).sort_values("rate", ascending=True)
    fig, ax = plt.subplots(figsize=(8.5, 4.5))
    bars = ax.barh(cr_df["kind"], cr_df["rate"], color="#0e7490")
    ax.bar_label(bars, fmt="%.2f", padding=3, fontsize=8)
    ax.set_xlabel("Alerts per 1,000 readings")
    ax.set_title("6. Untouched Real Test Data: Alerts per 1,000 Readings")
    ax.set_xlim(0, cr_df["rate"].max() * 1.15)
    ax.grid(axis="x", alpha=0.25)
    save_fig(fig, "6_real_test_alerts.png")

    return saved


def main(n_trials: int = 15, charts_only: bool = False, show_charts: bool = False):
    ensure_artifacts()
    C.ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)

    print("=" * 78)
    print("NeerRakshak Model Performance & Evaluation")
    print(f"Timestamp : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"Artifacts : {C.ARTIFACT_DIR}")
    print("=" * 78)

    ev_path = C.ARTIFACT_DIR / "eval_metrics.json"
    if charts_only and ev_path.exists():
        print("\nLoading existing eval_metrics.json (--charts-only)...")
        ev = json.loads(ev_path.read_text(encoding="utf-8"))
    else:
        # 1. Run held-out test evaluation (also saves eval_metrics.json & event_suite_trials.csv)
        print(f"\nRunning held-out test evaluation (n_trials={n_trials})...")
        ev = run_all(n_trials=n_trials)

    tm_path = C.ARTIFACT_DIR / "train_metrics.json"
    tm = json.loads(tm_path.read_text(encoding="utf-8")) if tm_path.exists() else None

    report_lines = [
        "NeerRakshak Model Performance & Evaluation Report",
        f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"Test period: {ev['test_period']} | Seed: {ev['seed']}",
        "",
    ]

    # 2. Model 1: XGBoost expected-reading regressor
    if tm and "xgb" in tm:
        xgb_rows = [
            {
                "split": k,
                "n": v["n"],
                "MAE (m)": round(v["level_MAE"], 4),
                "RMSE (m)": round(v["level_RMSE"], 4),
                "R2 (level)": round(v["level_R2"], 4),
                "R2 (1-step change)": round(v["delta_R2"], 4),
                "Persistence MAE (m)": round(v["persistence_MAE"], 4),
                "Median |err| (m)": round(v["median_AE"], 4),
            }
            for k, v in tm["xgb"].items()
        ]
        xgb_df = pd.DataFrame(xgb_rows)
        xgb_df.to_csv(C.ARTIFACT_DIR / "xgb_metrics_summary.csv", index=False)

        section = "\n--- Model 1: XGBoost Expected-Reading Regressor ---\n" + xgb_df.to_string(index=False)
        print(section)
        report_lines.append(section)

    # 3. Point-level comparison
    pl = ev["point_level"]
    fp_df = pd.DataFrame(
        [{"method": k, "false_positive_rate": f"{v:.2%}"} for k, v in pl["false_positive_rate_clean_test_points"].items()]
    )
    rt = pl["runtime_us_per_row_batch"]
    rt_df = pd.DataFrame(
        [
            {"metric": "XGBoost - batch (us/row)", "value": round(rt["xgboost"], 1)},
            {"metric": "Isolation Forest - batch (us/row)", "value": round(rt["isolation_forest"], 1)},
            {"metric": "XGBoost - single live reading (us)", "value": round(pl["runtime_us_per_row_single_xgb"], 1)},
            {"metric": "Isolation Forest - single live reading (us)", "value": round(pl["runtime_us_per_row_single_if"], 1)},
        ]
    )
    rec_df = pd.DataFrame(pl["recall_by_magnitude"])
    rec_df.to_csv(C.ARTIFACT_DIR / "recall_by_magnitude.csv", index=False)

    sec_fp = "\n--- Point-Level False-Positive Rate (Clean Test Points) ---\n" + fp_df.to_string(index=False)
    sec_rt = "\n--- Runtime Latency ---\n" + rt_df.to_string(index=False)
    sec_rec = "\n--- Recall by Injected Magnitude (m) ---\n" + rec_df.to_string(index=False)
    for sec in (sec_fp, sec_rt, sec_rec):
        print(sec)
        report_lines.append(sec)

    # 4. Fault vs real-event discrimination suite
    es_df = pd.DataFrame(ev["event_suite"]).T.rename_axis("scenario").reset_index()
    es_df = es_df.rename(
        columns={
            "correct": "correctly_classified",
            "false_crisis": "false_crisis_this_system",
            "naive_false_crisis": "false_crisis_naive_no_qc",
        }
    )
    es_df.to_csv(C.ARTIFACT_DIR / "event_suite_summary.csv", index=False)

    sec_es = "\n--- Fault vs Real-Event Discrimination Suite ---\n" + es_df.to_string(index=False)
    print(sec_es)
    report_lines.append(sec_es)

    # 5. Untouched real test data run
    cr = ev["clean_real_test_run"]
    sec_cr = (
        f"\n--- Untouched Real Test Data ({cr['stations']} stations, {cr['readings']:,} readings) ---\n"
        + "Alerts per 1,000 readings: "
        + ", ".join(f"{k}: {v}" for k, v in cr["per_1000_readings"].items())
    )
    print(sec_cr)
    report_lines.append(sec_cr)

    # 6. Canonical scenarios
    models = Models()
    canon_df = S.canonical_scenarios(models)
    sec_canon = "\n--- Canonical Scenarios ---\n" + canon_df.to_string(index=False)
    print(sec_canon)
    report_lines.append(sec_canon)

    # 7. Save human-readable text report
    report_path = C.ARTIFACT_DIR / "evaluation_report.txt"
    report_path.write_text("\n".join(report_lines) + "\n", encoding="utf-8")

    # 8. Generate PNG evaluation graphs
    chart_files = generate_charts(tm, ev, show=show_charts)

    print("\n" + "=" * 78)
    print("Stored evaluation outputs:")
    for fname in [
        "eval_metrics.json",
        "event_suite_trials.csv",
        "xgb_metrics_summary.csv",
        "recall_by_magnitude.csv",
        "event_suite_summary.csv",
        "evaluation_report.txt",
    ]:
        print(f"  - {C.ARTIFACT_DIR / fname}")
    print(f"  - PNG charts ({len(chart_files)}):")
    for cf in chart_files:
        print(f"      * {cf}")
    print("=" * 78)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="NeerRakshak Model Performance & Evaluation")
    parser.add_argument("--trials", type=int, default=15, help="Trials per scenario in the event suite")
    parser.add_argument("--charts-only", action="store_true", help="Regenerate charts from existing eval_metrics.json")
    parser.add_argument("--show", action="store_true", help="Display interactive Plotly charts (for notebooks/Colab)")
    args = parser.parse_args()
    main(n_trials=args.trials, charts_only=args.charts_only, show_charts=args.show)
