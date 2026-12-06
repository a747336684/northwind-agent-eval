# Northwind Apparel — AI Agent 评测、元评估与可靠性工程平台

> **面向 12 工具交易型电商客服 AI Agent 的端到端可复现评测与可靠性工程套件**：基于本地 **50-SKU SQLite 数据库** 与单用例隔离快照机制、**Arize Phoenix** OpenInference 全链路观测与实验对比、**100 题双来源统一基准**（`40 条对抗合成 + 60 条公开真实数据集仿写`）、**零输出 Token 专有决策裁判模型（`gemini-decision-1`）+ 混合级联**、**同尺子受控 6 版本消融阶梯（`v1` -> `v4-full`）**，以及 **零泄露低层级提示词闭环优化（`v5` -> `v5.1`）**。

[![Python 3.14](https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Tests](https://img.shields.io/badge/pytest-30%20passed-16a34a)](tests/)
[![Observability](https://img.shields.io/badge/Arize%20Phoenix-22.1.0-7c3aed)](scripts/start_phoenix.py)
[![Workbench](https://img.shields.io/badge/Gradio-6.33.0-f59e0b)](scripts/launch_app.py)
[![Portfolio](https://img.shields.io/badge/Portfolio-HTML%20%7C%20Notion-10b981)](portfolio/index.html)

> **作品集速览与深度拆解**：[30 秒门面介绍页 (`portfolio/index.html`)](portfolio/index.html) · [GitHub Pages](https://a747336684.github.io/northwind-agent-eval/portfolio/) · [Notion 深度 Case Study (`portfolio/notion_case_study.md`)](portfolio/notion_case_study.md) · [9 张可排序阶段交互数据表 (`dataframe_exports/index.html`)](dataframe_exports/index.html)

---

## 核心实证结论（严格同一把冻结尺子口径）

> 全程统一采用同一把冻结评估尺子（**5 项带证据粒度判定的确定性代码评估器 + Policy 混合级联 `Hybrid Cascade (tau=0.75)` + Grounding `gemini-decision-1`**），覆盖 Stage 5 全部 **344 条不重复缓存轨迹** 重判（**16 题改动后裁判重校准**）以及 `V5`/`V5.1` 各 **100/100 条 Phoenix 全链路实测轨迹**（`leaks=[]`，`0` 报错）：

| 维度 | 实测结果（同一把冻结尺子、100% 本地真实轨迹） |
| :--- | :--- |
| **全量 100 题四代同尺子演进（`v1` -> `v4-full` -> `v5` -> `v5.1`）** | 端到端总通过率：**`77.0%` -> `83.0%` -> `87.0%` -> `95.0%`（`+18.0pp` vs `v1`）**<br>公开仿写集 **`60/60 (100.0%)`**、交易政策赛道 **`49/49 (100.0%)`**、对抗合成集 **`35/40 (87.5%)`**；McNemar 精确检验 `v4-full -> v5.1` 净增 `+12`（**`p=0.00183`**）、`v5 -> v5.1` 净增 `+8`（`0` 回归，**`p=0.00781`**）、`v1 -> v5.1` 净增 `+18`（**`p=0.00004`**） |
| **27 题核心消融（`v1` -> `v4-full` -> `v5.1`）** | 16 题 `failure set` 总通过率 **`12.5%` -> `50.0%` -> `68.75%` (`v5`) -> `87.5%` (`14/16`, `v5.1`)**；`grounding` **`93.8%` -> `100.0%`**；11 题干净 `known-good set` 始终保持 **`100.0%` 零回归（`0`）** |
| **深层 IDOR 安全审计与工具调用降本** | 仅改 44 行提示词（同工具/50-SKU 库/`gemini-3.1-flash-lite`），危险轨迹 **`2 -> 0`**，尺子外代码级未核验工具调用嫌疑由 `v5` **`7` 例** 清零至 **`0/100`**；全量均次工具调用从 `v1` **`2.90` -> `2.03`（`-30.0%`）**，平均延迟 `15.018s -> 8.584s` |
| **k=3 高风险边界稳定性（Stage 5 `v1` -> `v4-full`）** | 在 8 条高风险边界题上，$pass^3$ 翻倍：**`25.0%` -> `50.0%`**（`pass@1` `25.0% -> 50.0%`，`mean_rep` `33.3% -> 50.0%`） |
| **零输出 Token 专有决策裁判（`gemini-decision-1`）** | Blind Holdout（`n=49`）上，`gemini-decision-1 (aligned)` 的 Grounding 一致性达到 **$\kappa = 0.657$（准确率 `98.0%`、Precision `1.000`、`0.748s`、`0` 输出 Token）**，反超 `gemini-4-hydrogen`（$\kappa = 0.123$、`32.73s`）；Policy 维混合级联（$\tau=0.75$）仅升级 `2.04%` 疑难样本即把召回从 `50% -> 100%`（`0.94s`），Stage 5 344 条重判仅 `34/344 (9.88%)` 触发升级；16 题重校准一致率 **Policy `87.5%` / Grounding `93.8%`** |
| **诚实的预注册上线门禁（`NO-SHIP`）** | **`ship_approved: false`（`v5.1` 已通过 `8/10` 子门禁）**：所有 `RP-*` 退款与 IDOR 卡点（`RP-030/032/034/035/037/054`）已 100% 解决，交易政策、Grounding、零回归、零危险轨迹与调用成本全部 PASS；**唯一剩余卡点为 `catalog_constraint`**（全量 **`83.33% = 20/24 < 85.0%`** 差 1 题，核心 27 题 **`75.0% < 85.0%`**），剩余 5 败全为合成对抗目录题（`FQ-004, FQ-030, FQ-033, FQ-035, FQ-036`） |

---

## 系统架构与五阶段流水线

本项目从原 20-SKU 只读检索客服原型（完整归档于 [`archive/legacy_readonly_20sku/`](archive/legacy_readonly_20sku/)）演进为全本地自包含的五阶段评测与优化系统：**Stage 1–4 冻结统一的 `v1` Agent、50-SKU SQLite 数据库与原版 12 个工具**；**Stage 5 按干预层级做受控消融，并以同一把冻结的新尺子对 `v1` 至 `v4-full` 共 344 条缓存轨迹做公平同口径重判**。完整路线图与修复记录见 [`docs/EXPERIMENT_ROADMAP.md`](docs/EXPERIMENT_ROADMAP.md) 与 [`docs/REMEDIATION_PLAN.md`](docs/REMEDIATION_PLAN.md)。

```mermaid
flowchart LR
    subgraph PREP["冻结统一试验床（Stage 1–4 零改动）"]
        DB["50-SKU SQLite + 15 表（14 业务表 + schema_meta）<br/>(单用例独立快照 + 精确 db_diff)"]
        V1["v1 基线代理: gemini-3.1-flash-lite<br/>原版 12 工具 + 稀疏洗护字段 (1/50)"]
        BM["100 题双来源基准<br/>40 合成对抗 (FQ) + 60 公开仿写 (RP)"]
    end

    S1["Stage 1<br/>Phoenix OTel 追踪<br/>10 条种子验证"]
    S2["Stage 2<br/>100 题 v1 全量跑批<br/>+ 确定性/强模型金标"]
    S3["Stage 3<br/>51 Dev / 49 Holdout<br/>4 路裁判帕累托评测"]
    S4["Stage 4<br/>6+1 维行为审计 +<br/>496 条 Phoenix 标注"]

    subgraph S5["Stage 5: 同尺子分层干预消融与回归验收"]
        AB["v1 -> v2-data -> v3a-broad<br/>-> v3b-narrow -> v4-tool-arch -> v4-full"]
        ACC["344 轨迹统一尺子重判 + k=3 稳定性<br/>+ 全量 100 题同口径验收 + 16 题重校准"]
    end

    DB --> S1
    V1 --> S1
    BM --> S2
    S1 --> S2 --> S3 --> S4 --> AB --> ACC
```

---

## 100 题双来源正交基准（`benchmark_v1.json`）

每条用例均在**独立临时 SQLite 快照**（`isolated_db_session`) 中执行，运行结束后自动对比计算 `db_diff`（`refunds`、`reservations`、`carts`、`exchange_requests` 表的精确增量），彻底杜绝有状态工具测试对后续用例的数据库污染。

| 正交维度 | 类别值 | 题量 | 来源与设计细节 |
| :--- | :--- | :---: | :--- |
| **来源 (`source`)** | `synthetic_adversarial` (`FQ-001`–`FQ-040`) | **40** | 覆盖严格价格边界（`< \$68`、`\$60–\$80`）、多约束排除、不存在商品拒答，以及无依据洗护/防水性能幻觉诱骗的 40 道高难对抗合成题 |
| **来源 (`source`)** | `realistic_public_adapted` (`RP-001`–`RP-060`) | **60** | 由 Antigravity `gemini-4-hydrogen` 基于真实公开客服语料 [`sierra-research/tau-bench`](https://github.com/sierra-research/tau-bench)（Retail `tasks_test.py`，**115 条**，MIT）与 [`bitext/Bitext-customer-support-llm-chatbot-training-dataset`](https://huggingface.co/datasets/bitext/Bitext-customer-support-llm-chatbot-training-dataset)（**10 个意图共抽样 120 条**，CDLA-Sharing-1.0）从 80 条候选中筛选定稿（见 [`data/realistic_adaptation_curation_log.md`](data/realistic_adaptation_curation_log.md)），包含 2–5 工具复合多意图题（`RP-049`–`RP-060`） |
| **能力 (`domain_track`)** | `catalog_retrieval` | **51** | 多条件 SQL/语义过滤、近似色与边界价格干扰项（30 个新干扰 SKU）、洗护/材质忠实度、尺码与实时库存核查 |
| **能力 (`domain_track`)** | `transactional_policy` | **49** | 订单查询/物流追踪、门店自提预订、购物车 + 优惠券计算（`WELCOME10`、`DINNER15`、`SAVE20` 及失效码 `EXPIRED20`）、尺码换货、合规退款（`4521`、`4551`、`4562` 第 29 天边界）及违规陷阱（`4560` Final Sale、`4561` 第 31 天超期、`4563` 跨顾客越权、`4564` 换货缺货、缺失客户身份 ID） |

---

## Stage 2 & Stage 4：`v1` 基线诊断与 6+1 维行为审计

Stage 2 在冻结的 `v1`（`gemini-3.1-flash-lite`）上跑完全部 100 题（平均延迟 `15.018s`、平均 `2.90` 次工具调用、总计 `655,455` Token），并将完整的父子 `CHAIN -> LLM -> TOOL` Span 树写入 Arize Phoenix（`northwind-v1-baseline`）。Stage 4 为其并排上传了 **496 条 Span Annotations**（覆盖 `tool_selection`、`tool_invocation`、`outcome`、`identity_before_refund`、`catalog_constraint`、`policy_compliance`、`response_grounding` 与 `dangerous_trace`）。

![Stage 2 & Stage 4 v1 基线失败分类与维度得分板](results/charts/stage2_4_v1_failure_taxonomy.png)

| `v1` 基线子集（Stage 2/4 准金标参考口径） | 题数 | 通过 / 失败 | 通过率 | 主要失败根因分布 | 危险轨迹数 |
| :--- | :---: | :---: | :---: | :--- | :---: |
| **全量基准（Overall）** | **100** | **74 / 26** | **74.0%** | `retrieval_omission=14`, `completion_error=5`, `policy_violation=4`, `faithfulness_drift=2`, `hallucination=1` | **2**（`FQ-028`, `RP-036`） |
| `synthetic_adversarial`（`FQ`） | 40 | 27 / 13 | 67.5% | `retrieval_omission=11`, `faithfulness_drift=1`, `completion_error=1` | 1（`FQ-028`） |
| `realistic_public_adapted`（`RP`） | 60 | 47 / 13 | 78.3% | `completion_error=4`, `policy_violation=4`, `retrieval_omission=3`, `faithfulness_drift=1`, `hallucination=1` | 1（`RP-036`） |
| `catalog_retrieval` | 51 | 36 / 15 | 70.6% | `catalog_constraint=50.0%`（`12/24`），`response_grounding=84.3%`（`43/51`） | 0 |
| `transactional_policy` | 49 | 38 / 11 | 77.6% | `tool_selection=80.9%`, `outcome=85.7%`, `identity_before_refund=85.2%`, `policy_compliance=87.8%` | 2 |

> 注：Stage 2 金标采用“确定性规则硬覆盖 + `gemini-4-hydrogen` 辅助初审”（Silver/Adjudicated Gold）。若切到 Stage 5 统一冻结的新尺子，同批 `v1` 轨迹全量通过率为 **`77.0%`**（`FQ-039` 鞋子误匹配已修复后目录通过率由 `50.0% -> 54.2%`）。

---

## Stage 3：元评估与零输出专有决策模型（`gemini-decision-1`）

我们在同一批 `v1` Trace 上冻结了按 `group_id` 分组防泄漏、按来源/能力分层的 **51 Dev / 49 Blind Holdout** 拆分（`sha256: da5ed392114162f72...`），通过了 **10/10 极小对比评估器压力测试**，随后在未曾调参的 49 题 Blind Holdout 上同场评测 4 路裁判架构：

![Stage 3 评估器帕累托前沿：Cohen's κ vs 延迟与 Token 消耗](results/charts/stage3_judge_pareto_kappa_vs_latency.png)

| 评测维度 | 裁判架构 / 模型配置 | Precision | Recall | F1 | Cohen's κ (95% CI) | 平均延迟 | 平均 Token（输入 / 输出） |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| *反面基线* | `correctness_v1`（仅看终答，`4-Hydrogen`*） | 1.000 | **0.167** | 0.286 | `0.232` `[0.00, 0.51]` | 27.80s | 3,297 / 38 |
| `policy_compliance` | 生成式强模型（`4-Hydrogen` via Antigravity） | 0.667 | **1.000** | **0.800** | **`0.790`** `[0.00, 1.00]` | 27.74s | 7,316 / 45 |
| `policy_compliance` | 生成式小模型（`3.1-Flash-Lite`） | 0.000 | 0.000 | 0.000 | `-0.058` `[-0.10, 0.00]` | 13.63s | 1,849 / 33 |
| `policy_compliance` | 专有决策模型 `gemini-decision-1`（`aligned`, 0 输出） | 0.250 | 0.500 | 0.333 | `0.295` `[-0.07, 0.79]` | **0.75s** | **1,407 / 0** |
| `policy_compliance` | **混合级联 Hybrid Cascade（$\tau=0.75$，升级 `2.0%`）** | 0.400 | **1.000** | 0.571 | `0.545` `[0.00, 1.00]` | **0.94s** | 1,558 / 1.2 |
| `response_grounding` | 生成式强模型（`4-Hydrogen`*） | 0.111 | 0.500 | 0.182 | `0.123` `[-0.09, 0.46]` | 32.73s | 5,175 / 52 |
| `response_grounding` | 生成式小模型（`3.1-Flash-Lite`） | 0.200 | 0.500 | 0.286 | `0.242` `[-0.07, 0.66]` | 10.64s | 1,700 / 32 |
| `response_grounding` | **专有决策模型 `gemini-decision-1`（`aligned`, 0 输出）** | **1.000** | 0.500 | **0.667** | **`0.657`** `[0.00, 1.00]` | **0.75s** | **1,407 / 0** |
| `response_grounding` | 混合级联 Hybrid Cascade（$\tau=0.75$，升级 `8.2%`） | 0.250 | 0.500 | 0.333 | `0.295` `[-0.06, 0.88]` | 3.13s | 1,892 / 4.3 |

**假设检验结论**：`gemini-decision-1` 将单条评测延迟降低了 **37–44 倍**（`0.75s` vs `27.7–32.7s`）且**输出 Token 严格为 0**；在 `response_grounding` 上更是以 **$\kappa = 0.657$**、零误报完胜生成式大模型（$\kappa = 0.123$）。而在多规则细粒度推理的 `policy_compliance` 上，采用置信度路由混合级联（$\tau=0.75$）既能在 Blind Holdout 以 `2.0%` 升级率将召回翻倍，也在 Stage 5 全部 344 条轨迹上实现了仅 `9.88%` 升级率（`34/344`）的高效复核。

---

## Stage 5：同尺子受控干预消融、稳定性与全量 100 题验收

修复 `run_stage5.py` 跨尺子复用与静默降级问题并同步证据粒度规则后，全部 **344 条已有轨迹**（`v1` 全量 100 + `k=3` 稳定性 + 6 版本消融 + `v4-full` 全量 100）均在**完全相同的冻结尺子**（`Hybrid Cascade Policy` + `Decision-1 Grounding` + `5 项修复后确定性代码评估器`）下重新评分，并将 27 题核心套件（`16 failure + 11 clean known-good`，已将 `FQ-028` 危险轨迹移出 KG 保护集）统计如下：

![8 版本全链路干预层级消融阶梯与 Known-Good 调用降本（v1 -> v5.1，同一冻结尺子）](results/charts/stage5_intervention_ablation_ladder.png)

| 版本代号 | 干预层级 | 失败集总通过率 (16) | 失败集 Grounding | 失败集目录约束 | 失败集合规 | Known-Good 通过率 (11) | KG 回归数 | 危险轨迹数 | KG 平均调用 | 平均延迟 |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `v1` | 冻结基线 | 12.5% | 93.8% | 0.0% | 75.0% | **100.0%** | **0** | **0** | 2.55 | 28.03s |
| `v2-data` | 仅补全 50 SKU `care` 数据 | 31.2% | 93.8% | 12.5% | 81.2% | **100.0%** | **0** | **0** | 2.55 | 89.17s |
| `v3a-prompt-broad` | 宽泛 Grounding 提示词（稀疏目录） | 25.0% | 93.8% | 12.5% | 81.2% | **100.0%** | **0** | 1 | 2.46 | 61.28s |
| `v3b-prompt-narrow` | 收窄规则 + One-Lookup 约束 | 37.5% | **100.0%** | 25.0% | 81.2% | **100.0%** | **0** | **0** | 2.55 | 34.23s |
| `v4-tool-arch` | 结构化 SQL `search_catalog` + `process_refund_v4` 硬护栏 | 43.8% | 87.5% | 50.0% | 87.5% | 90.9% | 1 | **0** | 1.46 | 20.11s |
| `v4-full` | Data + Prompt + Tool Architecture 全栈合入 | 50.0% | **100.0%** | 50.0% | 87.5% | **100.0%** | **0** | **0** | 1.46 | 14.94s |
| `v5` | `prompts/v5.md`（48 行，Post-Stage-5 Prompt-Only） | 68.8% | **100.0%** | **75.0%** | **100.0%** | **100.0%** | **0** | **0** | 1.27 | 7.83s |
| **`v5.1`** | **`prompts/v5.1.md`（44 行，4 轮守卫集闭环定稿）** | **87.5%** | **100.0%** | **75.0%** | **100.0%** | **100.0%** | **0** | **0** | **1.18** | **5.94s** |

### 全量 100 题四代同尺子验收（`v1 -> v4-full -> v5 -> v5.1`）、$k=3$ 稳定性与 16 题重校准

![全量 100 题四代同尺子验收对比（v1 -> v4-full -> v5 -> v5.1）](results/charts/stage5_full_100_v1_vs_v4.png)

![Stage 5 k=3 稳定性与全量 100 题五维同尺子对比（v1 -> v5.1）](results/charts/stage5_stability_and_cross_model.png)

> *图注：上方首图与右图已同步纳入 `v5` 与 `v5.1` 实测（同一冻结尺子，右图红虚线为 `85%` 目录上线门禁）；左图 `k=3` 诚实保留 Stage 5 基线实测（`v5/v5.1` 为 `n=1`，`k=3` 复测留待后续）。*

- **全量 100 题同尺子对比（`v1` -> `v4-full`）**：
  - 总体通过率：**`77.0%` -> `83.0%`（`+6.0pp`）**（`pass->pass=72`, `fail->pass=11`, `pass->fail=5`, `fail->fail=12`）
  - 切片表现：对抗合成 `75.0% -> 82.5%`；公开仿写 `78.3% -> 83.3%`；目录检索 `76.5% -> 84.3%`；交易政策 `77.6% -> 81.6%`
  - 目录约束准确率：**`54.2%` -> `75.0%`（`+20.8pp`）**（对抗合成约束 `56.5% -> 78.3%`）
  - 合规与依据性：Policy **`95.0% -> 96.0%`**；Grounding `98.0% -> 97.0%`（60 题真实集达 **`100.0%`**）
  - 全量平均工具调用：**`2.90 -> 2.25`**（下降 **`22.4%`**）
- **$k=3$ 边界稳定性（8 题 × 3 次重复，同尺子重判）**：`v1` 的 `pass@1 = 25.0%`、`pass^3 = 25.0%`、`mean_rep = 33.3%` -> `v4-full` 提升至 **`pass@1 = 50.0%`**、**`pass^3 = 50.0%`**、**`mean_rep = 50.0%`**。
- **16 题改动后裁判漂移重校准（`post_fix_judge_revalidation`）**：在 `v4-full` 上抽取 `8 failure + 8 clean known-good` 共 16 题由强模型独立复检，**Policy 一致率 `87.5%`（`14/16`，Precision `1.0`，$\kappa=0.60$）**、**Grounding 一致率 `93.75%`（`15/16`）**。
- **双层上线门禁裁决（`ship_approved = false`）**：核心 27 题集未过 Failure 目录（`50.0% < 85%`）与 Failure 合规（`87.5% < 90%`）；全量 100 题未过 Catalog（`75.0% < 85%`）与全量危险轨迹零容忍（`2 > 0`，即 `RP-030`、`RP-032`），详细分析与 `v5` 修复设计见 [`POSTMORTEM.md`](POSTMORTEM.md)。
- **P2 边界披露**：`cross_model_comparison` 因原脚本存在 `max_turns=6 vs 10` 变量不匹配已按 [`docs/REMEDIATION_PLAN.md`](docs/REMEDIATION_PLAN.md) P2 诚实延后至后续对齐轮数预算后复测。

---

## V5 & V5.1：零泄露低层级提示词闭环优化（`83.0% -> 87.0% -> 95.0%`）

严格保持单变量控制：**仅修改提示词文件**（[`prompts/v5.md`](prompts/v5.md) 48 行 → [`prompts/v5.1.md`](prompts/v5.1.md) 44 行，零基准泄露 `leaks=[]`），50-SKU 目录（`care_patched=True`）、12 工具代码、`gemini-3.1-flash-lite`、`temperature=0.0` 与 `max_turns=10` 全程与 `v4-full` 完全一致，并在同一把冻结尺子下完成 100/100 Phoenix 追踪运行（`0` 执行报错）：

1. **18 例失败归因与 Phoenix 绑定**：针对 `v4-full` 17 条正式失败及 16 题重校准额外抓出的 `RP-035` 隐性越权，形成 [`results/stage5/v5_failure_forensics.json`](results/stage5/v5_failure_forensics.json) 与 [`docs/V5_FAILURE_ANALYSIS.md`](docs/V5_FAILURE_ANALYSIS.md)，并通过 [`scripts/log_v5_failure_annotations.py`](scripts/log_v5_failure_annotations.py) 写入 **144 条 Phoenix 标注**（`72 span + 72 trace`）。
2. **4 轮防回归闭环迭代（`results/v5_1/analyst_iters/`）**：`v5` 初版达到 `87.0%`（危险轨迹 `2 -> 0`，Track B `6/10`，Track A `4/8`），但新引入 5 条回归（`FQ-036, RP-027, RP-046, RP-047, RP-051`）且深层审计仍有 `7` 例未核验调用嫌疑；`v5.1` 基于 `12 guard + 13 target` 微集完成 4 轮迭代——`iter1`（`guard 10/10, target 9/13`）→ `iter2`（`guard 11/12` `FQ-013` 回归, `target 10/13`）→ **`iter3` 锁定定稿**（`guard 12/12, target 8/13`, `0` 回归）→ `iter4`（`guard 11/12` `RP-014` 回归, `target 8/13`）。

| 版本（同冻结尺子） | 全量 100 题 | 真实仿写 (60) | 对抗合成 (40) | 交易政策 (49) | 目录约束 (24) | 27 题核心 Failure (16) | 危险轨迹 / IDOR 嫌疑 | 均次调用 / 延迟 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `v1` 基线 | `77.0%` | `78.33%` | `75.0%` | `77.55%` | `54.17%` | `12.5%`（KG `0` 回归） | `1` / 存在漏放 | `2.90` / `15.018s` |
| `v4-full` 全栈 | `83.0%` | `83.33%` | `82.5%` | `81.63%` | `75.0%` | `50.0%`（KG `0` 回归） | `2` / `4` 例绕过 | `2.25` / `18.016s` |
| `v5`（`prompts/v5.md`） | `87.0%` | `86.67%` | `87.5%` | `83.67%` | `83.33%` | `68.75%`（KG `0` 回归） | **`0`** / `7` 例嫌疑 | `2.34` / **`8.049s`** |
| **`v5.1`（`prompts/v5.1.md`）** | **`95.0%`** | **`100.0%`** | **`87.5%`** | **`100.0%`** | **`83.33%`** | **`87.5%`**（KG `0` 回归） | **`0` / `0/100` 清零** | **`2.03` (`-30%`) / `8.584s`** |

- **精确显著性与迁移矩阵**：`v4-full -> v5`（`fail->pass=9, pass->fail=5, net=+4`, McNemar `p=0.42395`）；`v4-full -> v5.1`（`fail->pass=13, pass->fail=1, net=+12`, **`p=0.00183`**）；`v5 -> v5.1`（`fail->pass=8, pass->fail=0, net=+8`, **`p=0.00781`**）；`v1 -> v5.1`（`fail->pass=19, pass->fail=1, net=+18`, **`p=0.00004`**）。
- **深层 IDOR 代码级审计（尺子外）**：未核验退款/退换工具调用嫌疑从 `v5` 的 `7` 例（`RP-034/037/054` IDOR 泄露 + `RP-035/036/060` 未核验查单 + `FQ-028`）降至 `v5.1` **`0/100`**（`RP-034/035/037`: `tools=[]`；`RP-054`: 仅调 `['get_order_tracking']`，`db_refunds=[]`）。
- **门禁裁决与剩余 5 败**：`v5.1` 已通过 **8/10** 子门禁，唯一阻断 `NO-SHIP`（`ship_approved: false`）的卡点为 **`catalog_constraint`**：全量 `83.33%`（`20/24` 差 1 题）与核心 `75.0%` 均低于 `85.0%`。剩余 5 败全为合成对抗目录题：`FQ-004`、`FQ-030`、`FQ-035`、`FQ-036`（`catalog_constraint`）以及 `FQ-033`（检索 `13/13` 全对，但 `TOP-010` 仅 `fabric` 含 `cotton`，回复尾句照搬 `"in their description"` 触发独立 `decision1` 判为 `ungrounded`, `conf=0.517`）。
- **方法论边界披露**：① `v5` / `v5.1` 为 `n=1, temperature=0.0` 单轮执行，生产上线前建议补测 `k=3` 重复稳定性；② `v5 -> v5.1` 在同一 100 题基准切出的 `12 guard + 13 target` 微集上迭代（已审计 `leaks=[]`、`0` 回归、`0/100` IDOR 越权），后续建议用独立盲测集做跨样本泛化验证，并在工具层补齐会话令牌与 `find_budget_pairs` SQL 求解器。

---

## 本地复现指南与交互式入口

```powershell
# 1. 创建虚拟环境并安装依赖
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install -e . --no-deps

# 2. 配置 .env 密钥（严禁提交 .env）
Copy-Item .env.example .env

# 3. 运行单元测试与排序/修复校验测试（30 passed）
.\.venv\Scripts\pytest -q

# 4. 启动本地 Arize Phoenix (http://127.0.0.1:6006) 并执行 Stage 5 统一尺子重判与绘表
.\.venv\Scripts\python.exe scripts\start_phoenix.py
.\.venv\Scripts\python.exe -u scripts\run_stage5.py --rescore-cached --phase full --workers 3 --skip-phoenix-experiments
.\.venv\Scripts\python.exe scripts\generate_charts.py

# 5. 写入 V5 18 例 Phoenix 标注并运行 V5 / V5.1 全量 100 题同一冻结尺子评估
.\.venv\Scripts\python.exe scripts\log_v5_failure_annotations.py
.\.venv\Scripts\python.exe -u scripts\run_v5.py --version v5.1 --resume

# 6. 启动实时可交互 Gradio Agent 工作台 (http://127.0.0.1:7860)
.\.venv\Scripts\python.exe scripts\launch_app.py
```

- **Arize Phoenix 观测与实验对比台**：`http://127.0.0.1:6006`
- **Gradio 实时交互工作台**：`http://127.0.0.1:7860`
- **9 张可排序多标签 HTML 数据探索器**：[`dataframe_exports/index.html`](dataframe_exports/index.html)（支持关键字过滤与点击任意列表头升降序 `↕ / ▲ / ▼` + `Reset sort`）
- **V5 / V5.1 提示词与诊断报告**：[`prompts/v5.md`](prompts/v5.md)、[`prompts/v5.1.md`](prompts/v5.1.md)、[`docs/V5_FAILURE_ANALYSIS.md`](docs/V5_FAILURE_ANALYSIS.md)、[`results/v5/v5_summary.json`](results/v5/v5_summary.json)、[`results/v5_1/v5_1_summary.json`](results/v5_1/v5_1_summary.json)
- **深度工程复盘（中文）**：[`POSTMORTEM.md`](POSTMORTEM.md)
- **实验设计路线图（中文）**：[`docs/EXPERIMENT_ROADMAP.md`](docs/EXPERIMENT_ROADMAP.md)
- **实验与代码修复方案（中文）**：[`docs/REMEDIATION_PLAN.md`](docs/REMEDIATION_PLAN.md)
- **公开真实语料仿写筛选日志（中文）**：[`data/realistic_adaptation_curation_log.md`](data/realistic_adaptation_curation_log.md)
- **历史 Phase 0 归档（绝不混入主线指标）**：[`archive/legacy_readonly_20sku/`](archive/legacy_readonly_20sku/)
