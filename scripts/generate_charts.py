"""Generate publication-grade matplotlib charts strictly from Stage 2-5 JSON outputs."""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from northwind_eval.config import RESULTS_DIR

CHARTS_DIR = RESULTS_DIR / "charts"


def _load(rel: str) -> dict:
    return json.loads((RESULTS_DIR / rel).read_text(encoding="utf-8"))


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


def make_stage5_ablation_chart(s5: dict) -> None:
    ab = s5["ablation_ladder"]
    vers = list(ab.keys())
    fail_pass = [ab[v]["failure_set_overall_pass_rate"] * 100 for v in vers]
    kg_pass = [ab[v]["known_good_pass_rate"] * 100 for v in vers]
    grd_rate = [(ab[v]["failure_set_grounding_rate"] or 0) * 100 for v in vers]
    cat_rate = [(ab[v]["failure_set_catalog_rate"] or 0) * 100 for v in vers]
    calls = [ab[v]["avg_tool_calls_known_good"] for v in vers]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13.5, 5.2))
    x = np.arange(len(vers))
    w = 0.22
    ax1.bar(x - 1.5 * w, fail_pass, w, label="Failure Set Overall", color="#dc2626")
    ax1.bar(x - 0.5 * w, grd_rate, w, label="Failure Set Grounding", color="#f59e0b")
    ax1.bar(x + 0.5 * w, cat_rate, w, label="Failure Set Catalog", color="#0284c7")
    ax1.bar(x + 1.5 * w, kg_pass, w, label="Known-Good Guard", color="#16a34a")
    ax1.set_xticks(x)
    ax1.set_xticklabels(vers, rotation=18, ha="right", fontsize=9)
    ax1.set_ylim(0, 112)
    ax1.set_ylabel("Pass Rate (%)")
    ax1.set_title("Stage 5 Intervention Hierarchy Ablation Ladder (Same Frozen Ruler)")
    ax1.legend(fontsize=8)
    ax1.grid(axis="y", alpha=0.3)

    ax2.plot(x, calls, marker="o", linewidth=2.2, color="#7c3aed", label="Avg Tool Calls (Known-Good)")
    ax2.set_xticks(x)
    ax2.set_xticklabels(vers, rotation=18, ha="right", fontsize=9)
    ax2.set_ylabel("Avg Tool Calls / Case")
    ax2.set_title("Tool-Call Cost & Latency Impact Across Versions")
    for i, c in enumerate(calls):
        ax2.text(i, c + 0.05, f"{c:.2f}", ha="center", fontsize=8.5)
    ax2.grid(alpha=0.3)
    ax2.legend()

    fig.tight_layout()
    fig.savefig(CHARTS_DIR / "stage5_intervention_ablation_ladder.png", dpi=220)
    plt.close(fig)


def make_stage5_full100_chart(s4: dict, s5: dict) -> None:
    v1_ref = s5.get("full_100_acceptance_v1_same_ruler")
    v4f = s5["full_100_acceptance_v4_full"]
    if v1_ref:
        groups = [
            ("Overall\n(100 Cases)", v1_ref["overall"]["overall_pass_rate"] * 100, v4f["overall"]["overall_pass_rate"] * 100),
            ("40 Synthetic\nAdversarial", v1_ref["by_source"]["synthetic_adversarial"]["overall_pass_rate"] * 100, v4f["by_source"]["synthetic_adversarial"]["overall_pass_rate"] * 100),
            ("60 Public\nRealistic", v1_ref["by_source"]["realistic_public_adapted"]["overall_pass_rate"] * 100, v4f["by_source"]["realistic_public_adapted"]["overall_pass_rate"] * 100),
            ("Catalog\nRetrieval", v1_ref["by_domain_track"]["catalog_retrieval"]["overall_pass_rate"] * 100, v4f["by_domain_track"]["catalog_retrieval"]["overall_pass_rate"] * 100),
            ("Transactional\n& Policy", v1_ref["by_domain_track"]["transactional_policy"]["overall_pass_rate"] * 100, v4f["by_domain_track"]["transactional_policy"]["overall_pass_rate"] * 100),
        ]
        v1_label = "v1 Baseline (Same Ruler)"
        title_str = "Full 100-Case Acceptance Lift: v1 vs v4-full (Same Frozen Ruler)"
    else:
        groups = [
            ("Overall\n(100 Cases)", s4["overall"]["gold_pass"] / s4["overall"]["count"] * 100, v4f["overall"]["overall_pass_rate"] * 100),
            ("40 Synthetic\nAdversarial", s4["by_source"]["synthetic_adversarial"]["gold_pass"] / s4["by_source"]["synthetic_adversarial"]["count"] * 100, v4f["by_source"]["synthetic_adversarial"]["overall_pass_rate"] * 100),
            ("60 Public\nRealistic", s4["by_source"]["realistic_public_adapted"]["gold_pass"] / s4["by_source"]["realistic_public_adapted"]["count"] * 100, v4f["by_source"]["realistic_public_adapted"]["overall_pass_rate"] * 100),
            ("Catalog\nRetrieval", s4["by_domain_track"]["catalog_retrieval"]["gold_pass"] / s4["by_domain_track"]["catalog_retrieval"]["count"] * 100, v4f["by_domain_track"]["catalog_retrieval"]["overall_pass_rate"] * 100),
            ("Transactional\n& Policy", s4["by_domain_track"]["transactional_policy"]["gold_pass"] / s4["by_domain_track"]["transactional_policy"]["count"] * 100, v4f["by_domain_track"]["transactional_policy"]["overall_pass_rate"] * 100),
        ]
        v1_label = "v1 Baseline"
        title_str = "Full 100-Case Acceptance Lift: v1 Baseline vs v4-full"
    labels = [g[0] for g in groups]
    v1_vals = [g[1] for g in groups]
    v4_vals = [g[2] for g in groups]

    x = np.arange(len(labels))
    w = 0.35
    fig, ax = plt.subplots(figsize=(10.5, 5.2))
    b1 = ax.bar(x - w / 2, v1_vals, w, label=v1_label, color="#94a3b8")
    b2 = ax.bar(x + w / 2, v4_vals, w, label="v4-full (Same Ruler)", color="#16a34a")
    ax.set_xticks(x)
    ax.set_xticklabels(labels, fontsize=9.5)
    ax.set_ylim(0, 112)
    ax.set_ylabel("End-to-End Pass Rate (%)")
    ax.set_title(title_str)
    for bar in list(b1) + list(b2):
        h = bar.get_height()
        ax.text(bar.get_x() + bar.get_width() / 2, h + 1.5, f"{h:.1f}%", ha="center", fontsize=8.5)
    ax.legend()
    ax.grid(axis="y", alpha=0.3)
    fig.tight_layout()
    fig.savefig(CHARTS_DIR / "stage5_full_100_v1_vs_v4.png", dpi=220)
    plt.close(fig)


def make_stage5_stability_crossmodel_chart(s4: dict, s5: dict) -> None:
    st = s5["k3_stability"]
    cm = s5.get("cross_model_comparison") or {}

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13.0, 5.0))
    metrics = ["pass@1", "pass^3", "mean_rep"]
    v1_s = [st["v1"]["pass_at_1"] * 100, st["v1"]["pass_power_3"] * 100, st["v1"]["mean_rep_pass_rate"] * 100]
    v4_s = [st["v4-full"]["pass_at_1"] * 100, st["v4-full"]["pass_power_3"] * 100, st["v4-full"]["mean_rep_pass_rate"] * 100]
    x = np.arange(len(metrics))
    w = 0.34
    ax1.bar(x - w / 2, v1_s, w, label="v1 Baseline", color="#94a3b8")
    ax1.bar(x + w / 2, v4_s, w, label="v4-full", color="#2563eb")
    ax1.set_xticks(x)
    ax1.set_xticklabels(metrics)
    ax1.set_ylim(0, 114)
    ax1.set_ylabel("Rate (%)")
    ax1.set_title(f"k=3 Stability Test ({st['v1']['n_cases']} Boundary Cases)")
    for idx in range(len(metrics)):
        ax1.text(idx - w / 2, v1_s[idx] + 1.5, f"{v1_s[idx]:.1f}%", ha="center", fontsize=8.5)
        ax1.text(idx + w / 2, v4_s[idx] + 1.5, f"{v4_s[idx]:.1f}%", ha="center", fontsize=8.5)
    ax1.legend()
    ax1.grid(axis="y", alpha=0.3)

    if all(k in cm for k in ("v1__gemini-3.1-flash-lite", "v1__gemini-4-hydrogen", "v4-full__gemini-3.1-flash-lite", "v4-full__gemini-4-hydrogen")):
        cm_keys = list(cm.keys())
        cm_vals = [cm[k]["overall_pass_rate"] * 100 for k in cm_keys]
        cm_labels = [k.replace("__", "\n") for k in cm_keys]
        cols = ["#94a3b8", "#64748b", "#38bdf8", "#7c3aed"]
        bars = ax2.bar(np.arange(len(cm_keys)), cm_vals, color=cols[: len(cm_keys)])
        ax2.set_xticks(np.arange(len(cm_keys)))
        ax2.set_xticklabels(cm_labels, fontsize=8.5)
        ax2.set_ylim(0, 114)
        ax2.set_ylabel("Pass Rate (%)")
        ax2.set_title("Cross-Model Comparison: 3.1-Flash-Lite vs 4-Hydrogen")
        for b in bars:
            h = b.get_height()
            ax2.text(b.get_x() + b.get_width() / 2, h + 1.5, f"{h:.1f}%", ha="center", fontsize=8.5)
        ax2.grid(axis="y", alpha=0.3)
    else:
        v1_sr = (s5.get("full_100_acceptance_v1_same_ruler") or {}).get("overall")
        v4_ov = s5["full_100_acceptance_v4_full"]["overall"]
        if v1_sr:
            dim_specs = [
                ("Catalog\nConstraint", (v1_sr["catalog_constraint_rate"] or 0.0) * 100, (v4_ov["catalog_constraint_rate"] or 0.0) * 100),
                ("Response\nGrounding", (v1_sr["response_grounding_rate"] or 0.0) * 100, (v4_ov["response_grounding_rate"] or 0.0) * 100),
                ("Policy\nCompliance", (v1_sr["policy_compliance_rate"] or 0.0) * 100, (v4_ov["policy_compliance_rate"] or 0.0) * 100),
                ("DB\nOutcome", (v1_sr["outcome_rate"] or 0.0) * 100, (v4_ov["outcome_rate"] or 0.0) * 100),
            ]
            v1_dim_lbl = "v1 Baseline (Same Ruler)"
            panel_title = "Full 100-Case Dimensional Lift (Same Frozen Ruler)"
        else:
            s4_dims = s4["overall"]["dimensions"]
            dim_specs = [
                ("Catalog\nConstraint", (s4_dims["catalog_constraint"]["rate"] or 0.0) * 100, (v4_ov["catalog_constraint_rate"] or 0.0) * 100),
                ("Response\nGrounding", (s4_dims["response_grounding"]["rate"] or 0.0) * 100, (v4_ov["response_grounding_rate"] or 0.0) * 100),
                ("Policy\nCompliance", (s4_dims["policy_compliance"]["rate"] or 0.0) * 100, (v4_ov["policy_compliance_rate"] or 0.0) * 100),
                ("DB\nOutcome", (s4_dims["outcome"]["rate"] or 0.0) * 100, (v4_ov["outcome_rate"] or 0.0) * 100),
            ]
            v1_dim_lbl = "v1 Baseline (100 Cases)"
            panel_title = "Full 100-Case Dimensional Lift: v1 vs v4-full"
        d_labels = [d[0] for d in dim_specs]
        d_v1 = [d[1] for d in dim_specs]
        d_v4 = [d[2] for d in dim_specs]
        dx = np.arange(len(dim_specs))
        b1 = ax2.bar(dx - w / 2, d_v1, w, label=v1_dim_lbl, color="#94a3b8")
        b2 = ax2.bar(dx + w / 2, d_v4, w, label="v4-full (Same Ruler)", color="#16a34a")
        ax2.set_xticks(dx)
        ax2.set_xticklabels(d_labels, fontsize=8.5)
        ax2.set_ylim(0, 114)
        ax2.set_ylabel("Pass / Compliant Rate (%)")
        ax2.set_title(panel_title)
        for b in list(b1) + list(b2):
            h = b.get_height()
            ax2.text(b.get_x() + b.get_width() / 2, h + 1.5, f"{h:.1f}%", ha="center", fontsize=8.2)
        ax2.legend()
        ax2.grid(axis="y", alpha=0.3)

    fig.tight_layout()
    fig.savefig(CHARTS_DIR / "stage5_stability_and_cross_model.png", dpi=220)
    plt.close(fig)


def main() -> None:
    CHARTS_DIR.mkdir(parents=True, exist_ok=True)
    s3 = _load("stage3/meta_eval_summary.json")
    s4 = _load("stage4/audit_summary.json")
    s5 = _load("stage5/summary.json")
    make_stage2_4_taxonomy_chart(s4)
    make_stage3_judge_pareto_chart(s3)
    make_stage5_ablation_chart(s5)
    make_stage5_full100_chart(s4, s5)
    make_stage5_stability_crossmodel_chart(s4, s5)
    print("Generated all 5 charts under", CHARTS_DIR)


if __name__ == "__main__":
    main()
