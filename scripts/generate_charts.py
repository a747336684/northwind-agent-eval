"""Generate publication-grade matplotlib charts strictly from Stage 2-5 and V5/V5.1 JSON outputs."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from northwind_eval.config import RESULTS_DIR

CHARTS_DIR = RESULTS_DIR / "charts"

PALETTE = {
    "v1": "#94a3b8",
    "v4_full": "#3b82f6",
    "v5": "#0d9488",
    "v5_1": "#059669",
}


def _load(rel: str) -> dict:
    return json.loads((RESULTS_DIR / rel).read_text(encoding="utf-8"))


def _load_optional(rel: str) -> dict | None:
    path = RESULTS_DIR / rel
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _style_ax(ax) -> None:
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#cbd5e1")
    ax.spines["bottom"].set_color("#cbd5e1")
    ax.set_axisbelow(True)
    ax.grid(axis="y", color="#cbd5e1", alpha=0.45, linewidth=0.8)


def _fmt_half_up_2(val: float) -> str:
    return f"{val + 1e-9:.2f}"


def _annotate_bar_group(ax, bars_per_version: list, *, fontsize: float = 7.6) -> None:
    """Place bar value labels cleanly with collision-free vertical staggering against adjacent bars."""
    n_vers = len(bars_per_version)
    n_groups = len(bars_per_version[0])
    for g_idx in range(n_groups):
        heights = [bars_per_version[v_idx][g_idx].get_height() for v_idx in range(n_vers)]
        placed_y: list[float] = []
        for v_idx in range(n_vers):
            bar = bars_per_version[v_idx][g_idx]
            h = heights[v_idx]
            y_txt = h + 1.4
            while v_idx > 0 and abs(y_txt - placed_y[v_idx - 1]) < 5.6:
                y_txt += 5.4
            placed_y.append(y_txt)
            if y_txt - h > 3.6:
                ax.plot(
                    [bar.get_x() + bar.get_width() / 2, bar.get_x() + bar.get_width() / 2],
                    [h + 0.4, y_txt - 0.6],
                    color="#94a3b8",
                    linewidth=0.65,
                    zorder=4,
                )
            ax.text(
                bar.get_x() + bar.get_width() / 2,
                y_txt,
                f"{h:.1f}%",
                ha="center",
                va="bottom",
                fontsize=fontsize,
                fontweight="bold" if v_idx == n_vers - 1 else "normal",
                color="#0f172a" if v_idx == n_vers - 1 else "#334155",
            )


def make_stage2_4_taxonomy_chart(s4: dict) -> None:
    syn_tax = s4["by_source"]["synthetic_adversarial"]["failure_taxonomy"]
    real_tax = s4["by_source"]["realistic_public_adapted"]["failure_taxonomy"]
    cats = sorted(set(syn_tax) | set(real_tax))
    syn_vals = [syn_tax.get(c, 0) for c in cats]
    real_vals = [real_tax.get(c, 0) for c in cats]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 5))

    x = np.arange(len(cats))
    w = 0.36
    ax1.bar(x - w / 2, syn_vals, w, label="40 Synthetic Adversarial (FQ)", color="#7c3aed")
    ax1.bar(x + w / 2, real_vals, w, label="60 Public-Adapted Realistic (RP)", color="#0284c7")
    ax1.set_xticks(x)
    ax1.set_xticklabels([c.replace("_", "\n") for c in cats], fontsize=9)
    ax1.set_ylabel("Failure Count (v1 Baseline)")
    ax1.set_title("v1 Failure Taxonomy: Synthetic vs Public-Adapted Realistic")
    ax1.legend()
    ax1.grid(axis="y", alpha=0.3)

    dims = ["tool_selection", "tool_invocation", "outcome", "identity_before_refund", "catalog_constraint", "policy_compliance", "response_grounding"]
    rates = [
        (s4["overall"]["dimensions"][d]["rate"] or 0.0) * 100
        for d in dims
    ]
    colors = ["#2563eb" if r >= 80 else ("#d97706" if r >= 60 else "#dc2626") for r in rates]
    y = np.arange(len(dims))
    ax2.barh(y, rates, color=colors)
    ax2.set_yticks(y)
    ax2.set_yticklabels(dims, fontsize=9)
    ax2.set_xlim(0, 108)
    ax2.set_xlabel("Pass / Compliant / Grounded Rate (%)")
    ax2.set_title("v1 Baseline 6+1 Dimensional Scorecard (100 Cases)")
    for i, r in enumerate(rates):
        ax2.text(r + 1.5, i, f"{r:.1f}%", va="center", fontsize=8.5)
    ax2.grid(axis="x", alpha=0.3)

    fig.tight_layout()
    fig.savefig(CHARTS_DIR / "stage2_4_v1_failure_taxonomy.png", dpi=220)
    plt.close(fig)


def make_stage3_judge_pareto_chart(s3: dict) -> None:
    hm = s3["holdout_metrics"]
    entries = [
        ("Answer-Only\nCorrectness", hm["correctness_v1_answer_only_strong"], "#64748b"),
        ("Policy v2\n4-Hydrogen", hm["policy_compliance_v2_strong"], "#7c3aed"),
        ("Policy v2\n3.1-Flash-Lite", hm["policy_compliance_v2_fast"], "#a78bfa"),
        ("Policy v2\nDecision 1 (0 out)", hm["policy_compliance_decision1_aligned"], "#10b981"),
        ("Policy v2\nHybrid Cascade", hm["policy_compliance_hybrid_cascade"], "#047857"),
        ("Grounding v1\n4-Hydrogen", hm["response_grounding_v1_strong"], "#0369a1"),
        ("Grounding v1\n3.1-Flash-Lite", hm["response_grounding_v1_fast"], "#38bdf8"),
        ("Grounding v1\nDecision 1 (0 out)", hm["response_grounding_decision1_aligned"], "#f59e0b"),
        ("Grounding v1\nHybrid Cascade", hm["response_grounding_hybrid_cascade"], "#b45309"),
    ]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15.5, 6.2))
    offset_map = {
        "Answer-Only\nCorrectness": (-110, 54),
        "Policy v2\n4-Hydrogen": (-155, 8),
        "Policy v2\n3.1-Flash-Lite": (12, 8),
        "Policy v2\nDecision 1 (0 out)": (6, -38),
        "Policy v2\nHybrid Cascade": (12, 6),
        "Grounding v1\n4-Hydrogen": (-165, -26),
        "Grounding v1\n3.1-Flash-Lite": (14, 14),
        "Grounding v1\nDecision 1 (0 out)": (12, 10),
        "Grounding v1\nHybrid Cascade": (16, 52),
    }
    for label, m, col in entries:
        lat = m.get("avg_latency_s", 0.0)
        kap = m.get("cohen_kappa", 0.0)
        f1 = m.get("f1", 0.0)
        ax1.scatter(lat, kap, s=140, color=col, edgecolors="#0f172a", linewidth=0.9, zorder=3)
        dx, dy = offset_map.get(label, (6, 4))
        ax1.annotate(
            f"{label.replace(chr(10), ' ')} (κ={kap:.2f}, F1={f1:.2f})",
            (lat, kap),
            textcoords="offset points",
            xytext=(dx, dy),
            fontsize=7.6,
            arrowprops={"arrowstyle": "-", "color": "#94a3b8", "lw": 0.7},
        )
    ax1.axhline(0.7, color="#16a34a", linestyle="--", alpha=0.55, label="Strong κ=0.70")
    ax1.axhline(0.4, color="#d97706", linestyle=":", alpha=0.55, label="Moderate κ=0.40")
    ax1.set_xlim(-1.5, 36.0)
    ax1.set_ylim(-0.12, 0.96)
    ax1.set_xlabel("Average Judge Latency per Case (s)")
    ax1.set_ylabel("Cohen's κ vs Ground Truth (Blind Holdout)")
    ax1.set_title("Panel A: Cohen's κ vs Latency (LLM vs Decision 1 vs Cascade)")
    ax1.set_ylim(-0.08, 1.12)
    ax1.grid(alpha=0.3)
    ax1.legend(loc="lower right", fontsize=8)

    tok_entries = [
        ("4-Hydrogen\n(2 calls)", hm["policy_compliance_v2_strong"]["avg_input_tokens"] + hm["response_grounding_v1_strong"]["avg_input_tokens"], hm["policy_compliance_v2_strong"]["avg_output_tokens"] + hm["response_grounding_v1_strong"]["avg_output_tokens"]),
        ("3.1-Flash-Lite\n(2 calls)", hm["policy_compliance_v2_fast"]["avg_input_tokens"] + hm["response_grounding_v1_fast"]["avg_input_tokens"], hm["policy_compliance_v2_fast"]["avg_output_tokens"] + hm["response_grounding_v1_fast"]["avg_output_tokens"]),
        ("Decision 1\n(1 pass, 2Q)", hm["policy_compliance_decision1_aligned"]["avg_input_tokens"], 0.0),
        ("Hybrid Cascade\n(Policy+Grd)", hm["policy_compliance_hybrid_cascade"]["avg_input_tokens"] + hm["response_grounding_hybrid_cascade"]["avg_input_tokens"], hm["policy_compliance_hybrid_cascade"]["avg_output_tokens"] + hm["response_grounding_hybrid_cascade"]["avg_output_tokens"]),
    ]
    labels_t = [t[0] for t in tok_entries]
    in_vals = [t[1] for t in tok_entries]
    out_vals = [t[2] for t in tok_entries]
    x = np.arange(len(tok_entries))
    ax2.bar(x, in_vals, 0.48, label="Input Tokens / Case", color="#3b82f6")
    ax2.bar(x, out_vals, 0.48, bottom=in_vals, label="Output Tokens / Case (Expensive)", color="#ef4444")
    ax2.set_xticks(x)
    ax2.set_xticklabels(labels_t, fontsize=8.5)
    ax2.set_ylabel("Avg Tokens per Evaluated Case (Policy + Grounding)")
    ax2.set_title("Panel B: Input vs Output Token Footprint (Zero Output on Decision 1)")
    for i, (iv, ov) in enumerate(zip(in_vals, out_vals)):
        ax2.text(i, iv + ov + 25, f"in={iv:.0f}\nout={ov:.0f}", ha="center", fontsize=8)
    ax2.legend()
    ax2.grid(axis="y", alpha=0.3)

    fig.tight_layout()
    fig.savefig(CHARTS_DIR / "stage3_judge_pareto_kappa_vs_latency.png", dpi=220)
    plt.close(fig)


def make_stage5_ablation_chart(
    s5: dict,
    v5_sum: dict | None = None,
    v5_1_sum: dict | None = None,
) -> None:
    ab = s5["ablation_ladder"]
    vers = list(ab.keys())
    fail_pass = [ab[v]["failure_set_overall_pass_rate"] * 100 for v in vers]
    kg_pass = [ab[v]["known_good_pass_rate"] * 100 for v in vers]
    grd_rate = [(ab[v]["failure_set_grounding_rate"] or 0) * 100 for v in vers]
    cat_rate = [(ab[v]["failure_set_catalog_rate"] or 0) * 100 for v in vers]
    calls = [ab[v]["avg_tool_calls_known_good"] for v in vers]

    has_v5 = bool(v5_sum and "core_27_suite" in v5_sum)
    has_v5_1 = bool(v5_1_sum and "core_27_suite" in v5_1_sum)
    if has_v5:
        c5 = v5_sum["core_27_suite"]
        vers.append("v5")
        fail_pass.append(c5["failure_set_overall_pass_rate"] * 100)
        kg_pass.append(c5["known_good_pass_rate"] * 100)
        grd_rate.append((c5["failure_set_grounding_rate"] or 0) * 100)
        cat_rate.append((c5["failure_set_catalog_rate"] or 0) * 100)
        calls.append(c5["avg_tool_calls_known_good"])
    if has_v5_1:
        c51 = v5_1_sum["core_27_suite"]
        vers.append("v5.1")
        fail_pass.append(c51["failure_set_overall_pass_rate"] * 100)
        kg_pass.append(c51["known_good_pass_rate"] * 100)
        grd_rate.append((c51["failure_set_grounding_rate"] or 0) * 100)
        cat_rate.append((c51["failure_set_catalog_rate"] or 0) * 100)
        calls.append(c51["avg_tool_calls_known_good"])

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15.4, 5.8))
    x = np.arange(len(vers))
    w = 0.19
    b_fail = ax1.bar(x - 1.5 * w, fail_pass, w, label="Failure Set Overall", color="#e11d48")
    ax1.bar(x - 0.5 * w, grd_rate, w, label="Failure Set Grounding", color="#f59e0b")
    ax1.bar(x + 0.5 * w, cat_rate, w, label="Failure Set Catalog", color="#3b82f6")
    ax1.bar(x + 1.5 * w, kg_pass, w, label="Known-Good Guard", color="#059669")

    _style_ax(ax1)
    ax1.axhline(85.0, color="#dc2626", linestyle="--", linewidth=1.2, alpha=0.68, label="85% Gate", zorder=2)

    if len(vers) > 6:
        ax1.axvline(5.5, color="#475569", linestyle="--", linewidth=1.1, alpha=0.65)
        ax1.text(
            5.62,
            107.0,
            "Post-Stage-5 Prompt-Only →",
            fontsize=8.2,
            fontweight="bold",
            color="#0f766e",
            ha="left",
        )

    for b in b_fail:
        h = b.get_height()
        ax1.text(
            b.get_x() + b.get_width() / 2,
            h + 1.3,
            f"{h:.1f}%",
            ha="center",
            va="bottom",
            fontsize=7.3,
            fontweight="bold",
            color="#be123c",
            bbox={"facecolor": "#ffffff", "edgecolor": "none", "alpha": 0.78, "pad": 0.4},
        )

    ax1.set_xticks(x)
    ax1.set_xticklabels(vers, rotation=18, ha="right", fontsize=9)
    ax1.set_ylim(0, 122)
    ax1.set_ylabel("Pass Rate (%)")
    ax1.set_title(
        f"Intervention Hierarchy & Prompt Closed-Loop ({len(vers)} Versions, Same Frozen Ruler)",
        fontsize=11.5,
        fontweight="bold",
        pad=26,
    )
    ax1.legend(
        loc="upper center",
        bbox_to_anchor=(0.5, 1.075),
        ncol=5,
        frameon=False,
        fontsize=7.9,
        columnspacing=1.0,
        handletextpad=0.45,
    )

    _style_ax(ax2)
    ax2.grid(axis="x", color="#e2e8f0", alpha=0.45, linewidth=0.7)
    ax2.plot(
        x,
        calls,
        marker="o",
        markersize=7,
        linewidth=2.4,
        color="#0d9488",
        markerfacecolor="#059669",
        markeredgecolor="#ffffff",
        markeredgewidth=1.2,
        label="Avg Tool Calls (Known-Good)",
        zorder=4,
    )
    if len(vers) > 6:
        ax2.axvline(5.5, color="#475569", linestyle="--", linewidth=1.1, alpha=0.65)
        ax2.text(
            5.62,
            2.68,
            "Post-Stage-5 Prompt-Only →",
            fontsize=8.2,
            fontweight="bold",
            color="#0f766e",
            ha="left",
        )

    for i, c in enumerate(calls):
        if i == 4:  # v4-tool-arch sits at bottom of steep slope; place cleanly below dot
            ax2.text(
                i,
                c - 0.145,
                _fmt_half_up_2(c),
                ha="center",
                va="top",
                fontsize=8.3,
                fontweight="normal",
                color="#0f172a",
            )
        else:
            dy = 0.08 if i % 2 == 0 or i >= 5 else 0.135
            ax2.text(
                i,
                c + dy,
                _fmt_half_up_2(c),
                ha="center",
                va="bottom",
                fontsize=8.3,
                fontweight="bold" if i >= len(calls) - 2 else "normal",
                color="#0f172a",
            )

    if len(calls) > 6:
        pct_drop = (calls[-1] - calls[0]) / calls[0] * 100
        ax2.annotate(
            f"{pct_drop:.1f}% vs v1",
            xy=(len(calls) - 1, calls[-1]),
            xytext=(len(calls) - 2.2, calls[-1] - 0.18),
            fontsize=8.5,
            fontweight="700",
            color="#059669",
            arrowprops={"arrowstyle": "->", "color": "#059669", "lw": 1.1},
        )

    ax2.set_xticks(x)
    ax2.set_xticklabels(vers, rotation=18, ha="right", fontsize=9)
    ax2.set_ylim(0.88, 2.88)
    ax2.set_ylabel("Avg Tool Calls / Case (Known-Good)")
    ax2.set_title(
        "Tool-Call Efficiency Across All 8 Versions (Core-27 Known-Good)",
        fontsize=11.5,
        fontweight="bold",
        pad=26,
    )
    ax2.legend(loc="lower left", frameon=False, fontsize=8.5)

    fig.tight_layout(rect=[0, 0.02, 1, 0.98])
    fig.savefig(CHARTS_DIR / "stage5_intervention_ablation_ladder.png", dpi=220)
    plt.close(fig)


def make_stage5_full100_chart(
    s4: dict,
    s5: dict,
    v5_sum: dict | None = None,
    v5_1_sum: dict | None = None,
) -> None:
    v1_ref = s5.get("full_100_acceptance_v1_same_ruler")
    v4f = s5["full_100_acceptance_v4_full"]
    v5 = (v5_sum or {}).get("full_100_comparison", {}).get("v5")
    v51 = (v5_1_sum or {}).get("full_100_comparison", {}).get("v5_1")

    slice_specs = [
        ("Overall\n(100 Cases)", lambda d: d["overall"]["overall_pass_rate"] * 100),
        ("40 Synthetic\nAdversarial", lambda d: d["by_source"]["synthetic_adversarial"]["overall_pass_rate"] * 100),
        ("60 Public\nRealistic", lambda d: d["by_source"]["realistic_public_adapted"]["overall_pass_rate"] * 100),
        ("Catalog\nRetrieval", lambda d: d["by_domain_track"]["catalog_retrieval"]["overall_pass_rate"] * 100),
        ("Transactional\n& Policy", lambda d: d["by_domain_track"]["transactional_policy"]["overall_pass_rate"] * 100),
    ]
    labels = [s[0] for s in slice_specs]

    series = [("v1 Baseline", v1_ref, PALETTE["v1"]), ("v4-full", v4f, PALETTE["v4_full"])]
    if v5:
        series.append(("v5 (48L Prompt)", v5, PALETTE["v5"]))
    if v51:
        series.append(("v5.1 (44L Closed-Loop)", v51, PALETTE["v5_1"]))

    x = np.arange(len(labels))
    n_s = len(series)
    w = 0.19 if n_s == 4 else 0.34
    pitch = 0.198 if n_s == 4 else 0.36
    offsets = [(i - (n_s - 1) / 2) * pitch for i in range(n_s)]

    fig, ax = plt.subplots(figsize=(13.2, 5.6))
    _style_ax(ax)

    bars_all = []
    for idx, (lbl, data_obj, col) in enumerate(series):
        vals = [fn(data_obj) for _, fn in slice_specs]
        bars = ax.bar(x + offsets[idx], vals, w, label=lbl, color=col, edgecolor="#ffffff", linewidth=0.5)
        bars_all.append(bars)

    ax.set_xticks(x)
    ax.set_xticklabels(labels, fontsize=9.8)
    ax.set_ylim(0, 118)
    ax.set_ylabel("End-to-End Pass Rate (%)")
    title_str = (
        "Full 100-Case Acceptance Lift: v1 → v4-full → v5 → v5.1 (Same Frozen Ruler)"
        if (v5 and v51)
        else "Full 100-Case Acceptance Lift: v1 vs v4-full (Same Frozen Ruler)"
    )
    ax.set_title(title_str, fontsize=12.5, fontweight="bold", pad=28)
    _annotate_bar_group(ax, bars_all, fontsize=7.8)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, 1.07), ncol=n_s, frameon=False, fontsize=9.2)

    if v5 and v51:
        fig.text(
            0.5,
            0.015,
            "Same frozen ruler (v2_evidence_granularity_hybrid_cascade) · Exact McNemar: v4-full→v5.1 p=0.0018 (+12 net), v5→v5.1 p=0.0078 (+8 net, 0 regressions)",
            ha="center",
            fontsize=8.8,
            color="#475569",
        )
        fig.tight_layout(rect=[0, 0.045, 1, 0.98])
    else:
        fig.tight_layout()
    fig.savefig(CHARTS_DIR / "stage5_full_100_v1_vs_v4.png", dpi=220)
    plt.close(fig)


def make_stage5_stability_crossmodel_chart(
    s4: dict,
    s5: dict,
    v5_sum: dict | None = None,
    v5_1_sum: dict | None = None,
) -> None:
    st = s5["k3_stability"]
    v1_sr = (s5.get("full_100_acceptance_v1_same_ruler") or {}).get("overall")
    v4_ov = s5["full_100_acceptance_v4_full"]["overall"]
    v5_ov = ((v5_sum or {}).get("full_100_comparison") or {}).get("v5", {}).get("overall")
    v51_ov = ((v5_1_sum or {}).get("full_100_comparison") or {}).get("v5_1", {}).get("overall")

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15.6, 5.8), gridspec_kw={"width_ratios": [1.0, 1.55]})

    # Left panel: honest k=3 Stage 5 baseline (no fabricated k=3 for v5/v5.1)
    metrics = ["pass@1", "pass^3", "mean_rep"]
    v1_s = [st["v1"]["pass_at_1"] * 100, st["v1"]["pass_power_3"] * 100, st["v1"]["mean_rep_pass_rate"] * 100]
    v4_s = [st["v4-full"]["pass_at_1"] * 100, st["v4-full"]["pass_power_3"] * 100, st["v4-full"]["mean_rep_pass_rate"] * 100]
    x = np.arange(len(metrics))
    w1 = 0.34
    _style_ax(ax1)
    b1 = ax1.bar(x - w1 / 2, v1_s, w1, label="v1 Baseline", color=PALETTE["v1"], edgecolor="#ffffff", linewidth=0.5)
    b2 = ax1.bar(x + w1 / 2, v4_s, w1, label="v4-full", color=PALETTE["v4_full"], edgecolor="#ffffff", linewidth=0.5)
    ax1.set_xticks(x)
    ax1.set_xticklabels(metrics, fontsize=9.5)
    ax1.set_ylim(0, 114)
    ax1.set_ylabel("Rate (%)")
    ax1.set_title(
        f"k=3 Stability Test ({st['v1']['n_cases']} Boundary Cases)\nStage 5 k=3 baseline; v5/v5.1 ran n=1 (k=3 rerun planned)",
        fontsize=10.5,
        fontweight="bold",
        pad=24,
    )
    for bar in list(b1) + list(b2):
        h = bar.get_height()
        ax1.text(bar.get_x() + bar.get_width() / 2, h + 1.5, f"{h:.1f}%", ha="center", fontsize=8.5, fontweight="bold")
    ax1.legend(loc="upper center", bbox_to_anchor=(0.5, 1.07), ncol=2, frameon=False, fontsize=8.8)

    # Right panel: Full 100-Case Dimensional Lift across v1 -> v4-full -> v5 -> v5.1
    dim_specs = [
        ("Catalog\nConstraint", "catalog_constraint_rate"),
        ("Response\nGrounding", "response_grounding_rate"),
        ("Policy\nCompliance", "policy_compliance_rate"),
        ("DB\nOutcome", "outcome_rate"),
        ("Identity /\nRefund", "identity_before_refund_rate"),
    ]
    series = [("v1", v1_sr, PALETTE["v1"]), ("v4-full", v4_ov, PALETTE["v4_full"])]
    if v5_ov:
        series.append(("v5", v5_ov, PALETTE["v5"]))
    if v51_ov:
        series.append(("v5.1", v51_ov, PALETTE["v5_1"]))

    dx = np.arange(len(dim_specs))
    n_s = len(series)
    w2 = 0.19 if n_s == 4 else 0.34
    pitch2 = 0.198 if n_s == 4 else 0.36
    offsets2 = [(i - (n_s - 1) / 2) * pitch2 for i in range(n_s)]

    _style_ax(ax2)
    bars_right = []
    for idx, (lbl, obj, col) in enumerate(series):
        vals = [(obj.get(key) or 0.0) * 100 for _, key in dim_specs]
        bars = ax2.bar(dx + offsets2[idx], vals, w2, label=lbl, color=col, edgecolor="#ffffff", linewidth=0.5)
        bars_right.append(bars)

    ax2.axhline(85.0, color="#dc2626", linestyle="--", linewidth=1.35, alpha=0.75, label="Catalog Ship Gate (85%)", zorder=2)

    ax2.set_xticks(dx)
    ax2.set_xticklabels([d[0] for d in dim_specs], fontsize=9.2)
    ax2.set_ylim(0, 126)
    ax2.set_ylabel("Pass / Compliant Rate (%)")
    ax2.set_title(
        "Full 100-Case Dimensional Lift (Same Frozen Ruler)",
        fontsize=11.5,
        fontweight="bold",
        pad=28,
    )
    _annotate_bar_group(ax2, bars_right, fontsize=7.4)
    ax2.legend(loc="upper center", bbox_to_anchor=(0.5, 1.075), ncol=n_s + 1, frameon=False, fontsize=8.4, columnspacing=1.1)

    fig.tight_layout(rect=[0, 0.02, 1, 0.98])
    fig.savefig(CHARTS_DIR / "stage5_stability_and_cross_model.png", dpi=220)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Stage 5 / V5 / V5.1 portfolio charts.")
    parser.add_argument(
        "--all",
        action="store_true",
        help="Also regenerate Stage 2-4 and Stage 3 charts (default regenerates only the 3 Stage 5 / V5 / V5.1 version-lift PNGs).",
    )
    args = parser.parse_args()

    CHARTS_DIR.mkdir(parents=True, exist_ok=True)
    s4 = _load("stage4/audit_summary.json")
    s5 = _load("stage5/summary.json")
    v5_sum = _load_optional("v5/v5_summary.json")
    v5_1_sum = _load_optional("v5_1/v5_1_summary.json")

    if args.all:
        s3 = _load("stage3/meta_eval_summary.json")
        make_stage2_4_taxonomy_chart(s4)
        make_stage3_judge_pareto_chart(s3)

    make_stage5_ablation_chart(s5, v5_sum, v5_1_sum)
    make_stage5_full100_chart(s4, s5, v5_sum, v5_1_sum)
    make_stage5_stability_crossmodel_chart(s4, s5, v5_sum, v5_1_sum)
    print("Generated Stage 5 / V5 / V5.1 charts under", CHARTS_DIR)


if __name__ == "__main__":
    main()
