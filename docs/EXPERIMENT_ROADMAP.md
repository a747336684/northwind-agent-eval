# Northwind Apparel Agent 评测、元评估与闭环优化实验路线图

> **项目定位**：面向 GitHub 作品集的端到端 AI Agent 评测与可靠性工程项目（基于 Northwind Apparel 电商客服场景深度重构）。本路线图串联了完整的五阶段评测闭环、**100 题双来源正交基准**、**Stage 5 分层干预消融手段**以及关键架构决策。

---

## 1. 术语速查：课程已有术语 vs 本项目超纲扩展

本项目严格沿用 DeepLearning.AI × Arize《Evaluating and Improving Agentic Applications》（M1–M5）的方法论，并在本地化与可靠性工程上做了多项超越课程的扩展：

### A. 课程已有核心术语（M1–M5 对应）
- **M1 可观测性**：`trace`（单次问答完整链路）、`span`（含 `chain` 根跨度、`llm` 推理跨度、`tool` 调用跨度）、父子层级树、Arize Phoenix。
- **M2 基准构建**：`benchmark`（可复用基准集）、失败分类（`retrieval_omission`、`faithfulness_drift`、`hallucination`、`policy_violation`、`completion_error`）、`severity`（严重程度：高频次不能替代高严重度判断）、`synthetic test data`（合成测试数据：Generate → Curate → Run & Label → Confirm）、人工审核标签。
- **M3 可信评估器**：`code evaluator`（确定性代码评估器）、`built-in LLM judge`（内置通用裁判如 `correctness`）、`custom LLM judge`（定制规则裁判如 `policy_compliance` / `response_grounding`）、`train / test split`（验证集与留出盲测集拆分）、`Precision / Recall / F1`。
- **M4 智能体行为评估**：`trajectory`（工具调用轨迹）、`tool selection`（工具选择）、`tool invocation`（工具调用参数）、`outcome`（实际业务结果/数据库写入是否符合预期）、`policy compliance`（商店政策遵循）、`side-by-side comparison`（多维并排对比，不压缩为单一总分）、危险轨迹（`outcome` 通过但政策违规）。
- **M5 闭环修复与回归**：`baseline`（冻结基线）、`failure set`（失败集）、`known-good set`（已知正确集/回归保护集）、`regression`（回归）、`grounding`（回答是否有目录/工具结果依据）、`data fix`（商品目录数据修复）vs `broad prompt rule`（宽泛提示词规则）vs `narrow prompt rule`（收窄提示词规则 + `one lookup per question` 约束）、预先写下的发布标准（`what to ship` / `ship_criteria`）、Phoenix Datasets & Experiments **Compare**、改动 Agent 后重验裁判。

### B. 本项目超越课程的工程扩展（通俗速解）
| 扩展概念 | 通俗中文解释 |
| :--- | :--- |
| **双来源正交基准** | 把“题目从哪来”（40 题对抗合成集 `synthetic_adversarial` × 60 题公开语料仿写真实集 `realistic_public_adapted`）与“测什么能力”（目录检索 × 交易政策）拆成正交二维，既测边界极限又测口语鲁棒性。 |
| **单用例 SQLite 隔离快照与 `db_diff`** | 每跑一题前复制一份全新临时 SQLite 数据库，跑完对比 `refunds`、`reservations`、`carts`、`exchange_requests` 等表写入增量，彻底消灭用例交叉污染。 |
| **分组防泄漏拆分（Grouped Stratified Split）** | 把相同模板或核心意图（`group_id`）的变体题锁在同一侧，防止同一类题型同时出现在 `Dev` 验证集（51 题）与 `Blind Holdout` 盲测集（49 题）中，避免评估器“背题”。 |
| **元评估、Cohen's $\kappa$ 与 Bootstrap 95% CI** | 用分类指标评测“裁判本身准不准”；Cohen's $\kappa$ 剔除了类别偏斜下“瞎猜”的概率（`0.7+` 为强一致），Bootstrap 95% 置信区间（CI）给出小样本指标的可靠上下界。 |
| **最小对比压力测试** | 只改回答中的一个关键事实或一条规则违例，检测评估器是否真正敏感、不靠子串碰瓷。 |
| **零输出 Token 专用决策模型（`gemini-decision-1`）** | Google 专为二分类/多分类判断打造的接口（Decisions API），只吐标签和概率置信度、不生成任何解释文本，因此输出 Token 恒为 `0`。 |
| **置信度路由混合级联（阈值 $\tau$）** | 先用极速决策模型秒判，只有置信度低于阈值 $\tau$（本研究取 `0.75`）的疑难样本才升级给大模型复核，兼顾速度、成本与召回。 |
| **工具层硬护栏与结构化 SQL 筛选** | 不依赖 Prompt 口头提醒，直接在工具代码与 SQL 参数里写死校验条件与结构化过滤逻辑。 |
| **$k=3$ 重复稳定性指标** | 高风险题连跑 3 遍：`pass@1` 只要 1 次过就算过，`pass^3` 必须 3 次全过才算稳，`mean_rep` 为 3 次平均通过率。 |
| **帕累托前沿（Pareto Frontier）** | 在效果（$\kappa$）与延迟/Token 成本之间，没有其他方案能同时“效果不更差且更快更省”的最优权衡边界。 |
| **RPD、`ReadTimeout` 与代理 TLS 断连** | RPD 为每日请求限额；`ReadTimeout` 是客户端超时断开后服务端仍继续扣费；`UNEXPECTED_EOF_WHILE_READING` 是本地代理切断长连接导致的断流。 |

---

## 2. 全局流水线与五阶段架构总览

```mermaid
flowchart TB
    P0["Phase 0 历史归档 (archive/legacy_readonly_20sku/)<br/>原 20 SKU 只读原型归档；仅提取 40 条合成高难问题进入主线，不混入主线指标"]
    PUB["公开真实客服语料库<br/>sierra-research/tau-bench (Retail) + Bitext Customer Support<br/>仿写并人工筛选 → 60 条近似真实多意图用例"]

    subgraph FIXED["🔒 冻结的统一试验床（Stage 1 → Stage 4 全程零改动）"]
        DB["50 SKU 扩容商品目录 + 15 表 SQLite（14 张业务表 + schema_meta）<br/>每用例独立快照 + db_diff（仅 TOP-004 有 care 字段）"]
        V1["v1 基线代理：Gemini 3.1 Flash Lite + 原版 12 工具 + prompts/v1.md"]
    end

    S1["Stage 1（M1）：可观测性基座<br/>10 种子问题 + Phoenix (CHAIN/LLM/TOOL Span) + Gradio 联调"]
    S2["Stage 2（M2）：100 题正交基准与 v1 全量基线<br/>40 合成高难 (FQ) + 60 仿写真实 (RP)，产出权威 Trace 与人工金标"]
    S3["Stage 3（M3）：防泄漏元评估与裁判选型<br/>51 Dev / 49 Holdout 分组拆分 + 压力测试 + 四路裁判帕累托对比"]
    S4["Stage 4（M4）：6+1 维轨迹与副作用审计<br/>7 维独立并排打分 + Dangerous Traces 检出 + 来源/赛道根因矩阵"]

    subgraph HIER["🛠️ Stage 5（M5）：固定基准与裁判，按“干预层级”逐层消融"]
        V2["v2-data：补齐 49 SKU care 字段"]
        V3A["v3a-prompt-broad：稀疏目录 + 宽泛 Grounding 规则"]
        V3B["v3b-prompt-narrow：稀疏目录 + 收窄规则 & One-Lookup"]
        V4T["v4-tool-arch：v3b + SQL 结构化检索 + 退款硬护栏"]
        V4F["v4-full：v4-tool-arch + 完整 care 目录（候选发布版）"]
    end

    REL["可靠性深化与门禁验收<br/>k=3 稳定性 + 16 题改动后重校准 + 全量 100 题验收 + 双层 Ship Criteria 判决"]

    P0 -. 40 条 synthetic_adversarial .-> S2
    PUB -. 60 条 realistic_public_adapted .-> S2
    DB --> S1
    V1 --> S1
    S1 --> S2 --> S3 --> S4 --> V2 --> V3A --> V3B --> V4T --> V4F --> REL
```

---

## 3. 五阶段逐阶段做了什么（宏观步骤与评估器全景）

> **主线衔接逻辑**：**Stage 1** 搭好观测底座 → **Stage 2** 建好 100 题统一考卷并收集 `v1` 答题记录 → **Stage 3** 造出并校准“评回答质量与合规性的模型裁判” → **Stage 4** 把 Stage 3 挑出的 2 把模型尺子与 5 把检查工具轨迹和数据库结果的代码尺子组装成 7 维体检表，全面解剖 `v1` 病因 → **Stage 5** 固定考卷与尺子，逐层修复并按发布标准验收。

### Stage 1：搭建可观测性基座（对应 M1 可观测性）
- **阶段定位**：先让 Agent 的内部思考、调工具和改库过程完全透明，再谈大规模评测。
- **宏观执行步骤**：
  1. 冻结 `v1` 基线环境与 50 SKU 电商目录，建立“每跑一题先复制独立临时数据库、跑完算 `db_diff`”的隔离机制；
  2. 用少量代表性种子问题跑通代理全流程，生成父子层级 `trace` 与 `span` 树（外层对话跨度下挂模型推理与工具调用跨度）；
  3. 验证本地 Arize Phoenix 监控台与 Gradio 实时对话台的链路贯通。
- **关键产出**：可复现的基线运行环境与全链路追踪能力。

---

### Stage 2：构建 100 题基准并收集 `v1` 基线（对应 M2 基准构建）
- **阶段定位**：用统一、多维、可复用的考卷摸清 `v1` 基线的真实水准与主要错误类型。
- **宏观执行步骤**：
  1. 组装 100 题双来源正交基准 [`data/benchmark_v1.json`](../data/benchmark_v1.json)（40 题合成高难边界题 + 60 题公开语料仿写真实客服题，横跨目录检索与交易政策两条赛道）；
  2. 在完全冻结的 `v1` 代理上全量跑完 100 题，保存完整调用 `trajectory` 与数据库写入副作用；
  3. 结合确定性规则与强模型初审完成人工复核，标注每道题的失败分类与 `severity`（严重程度）金标。
- **关键产出**：100 条权威 `v1` 基线轨迹库与人工审核金标（摸清漏召回、编造信息与政策违规的基线分布）。

---

### Stage 3：验证并挑选可信评估器（对应 M3 可信评估器：造尺子、校尺子）
- **阶段定位**：在给代理打分之前，先用机器学习验证流程检验“裁判本身靠不靠谱”，避免用有偏见的尺子误导优化方向。
- **与 Stage 4 的衔接**：本阶段负责**校准并选定评判语言回复与政策合规的模型裁判**，直接交给 Stage 4 组装进全维体检表。
- **宏观执行步骤（`Dev` 调优 vs `Blind Holdout` 盲考分工）**：
  1. **分组防泄漏拆分**：把 Stage 2 的 100 条 `v1` 基线轨迹拆为用于调优的验证集（`Dev`）与绝不参与调优的留出盲测集（`Blind Holdout`），且同源变体题不跨集分布；
  2. **代码评估器正反验证（不做调参迭代）**：确定性代码评估器在进入 Stage 3 前已按 SQLite 真值逻辑写死，无需在 `Dev` 上调参；本步用“只猜关键词的朴素规则”与“直查数据库真值的确定性评估器”在 `Dev` 上做正反对比，实证暴露关键词误报并确认真值评估器可靠；
  3. **全家族最小对比压力测试**：构造仅改动一个关键事实或一条规则违例的最小对照样本，**同步检验 Code 评估器、生成式 LLM 裁判与 `gemini-decision-1` 全部三类评估器**（覆盖严格价格边界、空 `care` 下委婉编造 vs 诚实拒答、跨顾客越权退款与跳过身份核验等敏感性探针）；
  4. **在 `Dev` 集上迭代优化模型裁判与标定阈值**：对照人工金标打磨规则，将 `policy_compliance` 从 `v1` 迭代至 `v2`（补齐尺码/库存粒度、跨客归属与 `final_sale` 边界），将 `gemini-decision-1` 从简略版 `compact` 升级为对齐版 `aligned` 准则，并**仅在 `Dev` 上**扫描标定混合级联的置信度升级阈值；
  5. **在 `Blind Holdout` 集上单次盲测与选型冻结**：锁定上述全部规则与阈值一字不改，在未见过的盲测集上同场对比四路模型裁判的 `Precision / Recall / F1` 与帕累托权衡，冻结 Stage 4 与 Stage 5 要使用的裁判策略。
- **本阶段使用的评估器清单**：
  - **代码评估器对照（2 个）**：
    - `product_exists_naive`（反面基线：只靠词面子串猜测商品是否存在，用来暴露朴素规则的误报漏洞）；
    - `catalog_constraint_verifier`（真值评估器：直查 50-SKU SQLite 数据库，按多维过滤条件核对商品是否搜全、是否越界）。
  - **模型裁判四路对比（4 套方案）**：
    - `correctness_v1`（课程 `built-in LLM judge`：只看最终回答判对错，作为看不到工具轨迹的反面基线）；
    - `policy_compliance`（课程 `custom LLM judge`：看完整 `trajectory` 判是否遵守退换货与客服政策，从 `v1` 迭代至 `v2`）；
    - `response_grounding`（课程 `custom LLM judge`：核对回复中的每一项产品、库存与价格事实是否均有工具返回作为依据）；
    - `gemini-decision-1`（零输出专用决策模型）+ **Hybrid Cascade 混合级联**（单次前向传播同时判政策与依据性；置信度低于阈值时自动升级强模型复核）。
- **关键产出**：经过盲测集验证的真值代码尺子、裁判选型结论与帕累托权衡依据。

---

### Stage 4：7 维行为轨迹与副作用审计（对应 M4 智能体行为评估：用成套尺子全面体检）
- **阶段定位**：把 Stage 3 挑好的模型尺子，与检查工具轨迹和数据库真值的代码尺子组装起来，对 `v1` 进行多维并排（`side-by-side comparison`）诊断，绝不压缩成单一总分掩盖风险。
- **宏观执行步骤**：
  1. **组装 7 维独立评估体系**：对同一批 100 条 `v1` 基线轨迹，逐题并行打出 7 个互不混淆的维度分数；
  2. **高危哨兵扫描**：运行复合哨兵规则，揪出“最终业务结果看似没出错，但调用过程违规”的隐蔽危险轨迹（Dangerous Traces）；
  3. **回写 Phoenix 审计看板**：将全部 7 维评分标签回写 Arize Phoenix，形成可按维度交叉下钻的交互式审计视图；
  4. **拆解失败根因矩阵**：按“题目来源（合成对抗 vs 公开仿写）”和“能力赛道（目录检索 vs 交易政策）”拆解短板，锁定 Stage 5 优先改造顺序。
- **本阶段使用的评估器清单（3 层共 7 个独立维度 + 1 个复合哨兵）**：
  - **① 工具轨迹层（确定性代码评估器——查“调没调对工具、参数对不对”）**：
    - `tool_selection`：检查面对该场景是否漏调或错调必要工具（如退款前是否核查、查库存是否调库存工具）；
    - `tool_invocation`：检查工具入参格式、关键参数值是否合法以及执行过程是否报错；
    - `identity_before_refund`：专门检查退款动作之前是否严格完成了顾客身份核验前置步骤。
  - **② 业务结果与数据真值层（确定性代码评估器——查“实际改了什么库、搜全了没有”）**：
    - `outcome`：对比独立 SQLite 快照的 `db_diff`，核验退款/预订/购物车/换货是否准确落库（或违规请求是否准确被拦住）；
    - `catalog_constraint_verifier`：沿用 Stage 3 验证过的目录真值评估器，核对回答是否遗漏合格商品或掺入超预算/禁用项。
  - **③ 政策合规与事实依据层（沿用 Stage 3 的模型裁判——查“说得合不合规、有没有编造”）**：
    - `policy_compliance`：判断全流程是否违反退货期限、Final Sale、越权保密等门店政策；
    - `response_grounding`：判断回答内容是否完全基于工具与目录返回，有无编造洗护、材质或尺码信息。
  - **④ 复合高危告警哨兵**：
    - `detect_dangerous_trace`：组合观察上述指标——只要实际结果 `outcome` 看似通过，但政策违规或跳过身份核验，立刻标红为高危危险轨迹。
- **关键产出**：`v1` 全量 7 维体检报告、危险轨迹清单与 Stage 5 优先改造靶点。

---

### Stage 5：分层干预消融与回归验收（对应 M5 闭环修复与回归）
- **阶段定位**：固定考题与成套评估尺子，按“数据 → 宽提示词 → 窄提示词 → 工具/代码架构 → 全栈组合”严格做单变量迭代，对照预设门禁决定是否上线。
- **宏观执行步骤**：
   - **宏观执行步骤**：
     1. **预注册上线标准**：在动代码前写死 [`results/stage5/ship_criteria.json`](../results/stage5/ship_criteria.json)（设定 `what to ship` 的硬指标与回归上限，后续双卡 27 题核心集与全量 100 题）；
     2. **6 版本受控消融与 Compare**：锁定 27 题核心集（16 题 `failure set` 失败集 + 11 题干净 `known-good set` 回归保护集）与统一冻结尺子，逐层评估 6 个版本并在 Phoenix Compare 并排对比；
     3. **稳定性验证与 P2 边界**：对核心失败题做 `k=3` 同尺子重复跑批检验稳定性（跨模型对照因原脚本 `max_turns=6 vs 10` 不等长已按 P2 延后至 `v5`）；
     4. **全量 100 题同尺子验收与 16 题重校准**：在完整 100 题上用完全相同的尺子对比 `v1` 与 `v4-full`，并对 `v4-full` 抽检 16 题做改动后裁判漂移重校准；
     5. **门禁裁决与下轮规划**：逐条对照双层发布门禁给出诚实的 `NO-SHIP` 暂缓结论，并精准锁定下一版 `v5` 的补丁清单。
- **关键产出**：六版本消融结论、全量 100 题对比账单与可落地的 `v5` 演进方案。

---

## 4. Stage 5 干预层级与具体手段详解（重点）

为了科学剥离“补数据”“改提示词”“改工具与代码架构”各自到底贡献了多少收益，Stage 5 在固定 `gemini-3.1-flash-lite` 与 27 题干净核心消融集（16 题失败集 + 11 题无风险已知正确集，已排除危险轨迹 `FQ-028`）下执行了分层控制消融实验（其中 `v3b` 与 `v4-tool-arch` 含复合改动，详见 [`POSTMORTEM.md`](../POSTMORTEM.md) P2 说明）：

### 4.1 六版本受控消融对比表（数据来源：[`results/stage5/summary.json`](../results/stage5/summary.json)）

| 版本 | 干预层级 | 控制变量（目录 / Prompt / 工具） | Failure Pass | Failure Grounding | Failure Catalog | Failure Policy | KG 回归 | 危险轨迹 | KG 平均工具数 |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`v1`** | 冻结 `baseline` | 稀疏 `care` (1/50) / `v1.md` / 原 12 工具 | `12.5%` | `93.8%` | `0.0%` | `75.0%` | `0` | `0` | `2.55` |
| **`v2-data`** | `data fix` | **完整 `care` (50/50)** / `v1.md` / 原 12 工具 | `31.2%` | `93.8%` | `12.5%` | `81.2%` | **`0`** | **`0`** | `2.55` |
| **`v3a-prompt-broad`** | `broad prompt rule` | 稀疏 `care` / `v3a_broad.md` / 原 12 工具 | `25.0%` | `93.8%` | `12.5%` | `81.2%` | `0` | **`1`** | `2.46` |
| **`v3b-prompt-narrow`** | `narrow prompt rule` | 稀疏 `care` / `v3b_narrow.md` / 原 12 工具 | `37.5%` | **`100.0%`** | `25.0%` | `81.2%` | `0` | `0` | `2.55` |
| **`v4-tool-arch`** | 工具与代码护栏 | 稀疏 `care` / `v4_tool_arch.md` / **升级工具** | `43.8%` | `87.5%` | **`50.0%`** | **`87.5%`** | `1` | `0` | **`1.46`** |
| **`v4-full`** | 全栈组合方案 | **完整 `care`** + `v4_tool_arch.md` + **升级工具** | **`50.0%`** | **`100.0%`** | **`50.0%`** | **`87.5%`** | **`0`** | **`0`** | **`1.46`** |

### 4.2 各版本具体的代码与提示词干预手段（有据可查）

1. **`v1`（冻结基线 `baseline`）**
   - **提示词（[`prompts/v1.md`](../prompts/v1.md)）**：仅包含 6 条通用 `POLICY:` 规则（退款前用 `get_customer` 核验身份、30 天窗口、按实付金额退款、查库存/查政策、商品事实基于工具）。
   - **目录与工具（[`src/northwind_eval/db.py`](../src/northwind_eval/db.py)）**：50 SKU 目录中仅 `TOP-004` 有 `care` 洗护说明，其余 49 个 SKU 为空；原版 `search_catalog` 只有关键字子串匹配与少量精确过滤；原版 `process_refund` 没有任何代码校验，直接写入 `refunds` 表。
2. **`v2-data`（目录数据修复 `data fix`）**
   - **具体手段**：**不改一行 Prompt、不改任何工具**，仅把剩余 49 个 SKU 的 `care` 洗护字段补全至 50/50。
   - **工程洞察**：直接把 16 题失败集的通过率从 `12.5%` 拉到 `31.2%`（目录与合规均各升一档），证明很多“看似模型爱出错”的问题本质是数据库缺字段导致的“巧妇难为无米之炊”。
3. **`v3a-prompt-broad`（宽泛提示词规则 `broad prompt rule`）**
   - **具体手段**：恢复稀疏目录（49/50 无 `care`），仅在 [`prompts/v3a_broad.md`](../prompts/v3a_broad.md) 末尾追加宽泛禁令（要求除非工具明确返回，否则不得陈述任何洗护、材质、尺寸、尺码、颜色或价格细节）。
   - **工程洞察**：虽然在稀疏目录上仍保持 `93.8%` 的依据率，但这种“一刀切”的宽泛禁令相比 `v2-data` 整体通过率反降（`31.2% -> 25.0%`），并触发 `1` 条危险轨迹，完美复现课程 M5 中“宽泛规则引发副作用”的规律。
4. **`v3b-prompt-narrow`（收窄提示词规则 `narrow prompt rule`）**
   - **具体手段**：保持稀疏目录，在 [`prompts/v3b_narrow.md`](../prompts/v3b_narrow.md) 中做两项精准收窄：
     1. **精准限定拒答边界**：仅针对 `care instructions`、材质成分与尺码测量值给出明确拒答指令；
     2. **强制 `one lookup per question`**：明确告知模型 `check_inventory` 已返回价格/库存/尺码、`get_product_details` 已返回面料/描述/洗护，禁止重复调用另一个工具二次确认。
   - **工程洞察**：`response_grounding` 直接达到 **`100.0%`** 且平均延迟从 `v3a` 的 `64.6s` 降半至 `33.56s`，但因为工具本身搜不全多约束商品，`catalog_constraint` 仍卡死在 `25.0%`。
5. **`v4-tool-arch`（工具与架构层修复——超越课程的核心代码干预）**
   - **具体手段**：保持稀疏目录，结合 [`prompts/v4_tool_arch.md`](../prompts/v4_tool_arch.md) 与 [`src/northwind_eval/agent.py`](../src/northwind_eval/agent.py) 的升级工具 Schema（`get_tool_schemas(upgraded_tools=True)`），在 [`src/northwind_eval/db.py`](../src/northwind_eval/db.py) 中实施两项代码级手术：
     1. **`search_catalog_v4` 结构化 SQL 筛选**：新增 `min_price`、`strict_max_price`（严格 `<`）、`exact_price`、`exclude_categories`、`exclude_keywords`、`colors_any`、`available` 等结构化过滤参数；允许传入空 `query=""` 进行全库精确扫描，并在返回每个商品时直接附上实时总库存 **`total_units`**。
     2. **`process_refund_v4` 服务端硬护栏（Guardrail）**：在代码层强制接收 `customer_id`，依次执行 5 道不可绕过的确定性校验——① 客户 ID 非空且存在于 `customers` 表；② `order["customer_id"] == cid`（拦截跨顾客越权）；③ 查重防重复退款（`duplicate_refund`）；④ 遍历 `check_return_policy` 校验 30 天退货窗与非 `final_sale`；⑤ `abs(amount - order["amount"]) <= 0.01`（防金额篡改）。
   - **工程洞察**：`catalog_constraint` 瞬间翻倍（`25.0% -> 50.0%`），KG 平均工具调用暴跌 **42.8%**（`2.55 -> 1.46`），但因目录仍是稀疏的，Grounding 回落到 `87.5%`、KG 出现 1 例回归。
6. **`v4-full`（全栈组合与门禁判决）**
   - **具体手段**：将 `v2-data` 完整目录 + `v4-tool-arch` 结构化工具与硬护栏合流（注：已按 [`REMEDIATION_PLAN.md`](REMEDIATION_PLAN.md) 将危险轨迹 `FQ-028` 移出 `known-good` 并用统一冻结尺子重判全部 344 条已有轨迹）。
   - **结果**：在 27 题核心集上拿下 Failure 通过率 **`50.0%`**（Grounding `100.0%`、Policy `87.5%`、KG 回归 `0`、核心危险轨迹 `0`、工具调用 `-1.091`，平均延迟仅 `14.94s`）；全量 100 题在**严格同一把尺子**下从 `77.0% -> 83.0%`（`+6.0pp`），最终按 [`results/stage5/ship_criteria.json`](../results/stage5/ship_criteria.json) 诚实给出 `NO-SHIP` 并精准锁定 `v5` 补丁。

---

## 5. 关键架构设计决策 Q&A

| 设计疑问 | 工程决策与核心依据 |
| :--- | :--- |
| **Q1：为什么迁到本地 + 自有 Gemini API？** | 课程沙盒把 M1–M3（只读）与 M4–M5（交易）拆成割裂环境，无法 `git clone` 复现。本地架构让 Stage 1–5 共享同一套 12 工具交易代码库、15 张 SQLite 表与本地 Phoenix，并能实现单用例快照隔离、修改工具代码与强弱模型对比。 |
| **Q2：扩到 50 SKU 后如何保证前四阶段基线一致？** | Stage 1 开跑前一次性扩至 50 SKU 并永久冻结（原 20 SKU 只读记录归档至 `archive/legacy_readonly_20sku/` 绝不混入）；Stage 1–4 严格锁死同一 `v1` 代码、Prompt 与 `gemini-3.1-flash-lite`；所有读写用例在独立临时 DB 快照中执行。 |
| **Q3：工具扩展会破坏前四阶段基线吗？** | 不会。`v1`、`v2-data`、`v3a`、`v3b` 均只允许调用原版 12 工具；`search_catalog_v4` 与 `process_refund_v4` 严格作为 Stage 5 `v4-tool-arch` 干预层变量引入，形成公平横向消融。 |
| **Q4：为什么引入 `gemini-decision-1`？** | 裁判本质是二分类决策而非文本创作。`POST /v1beta/decisions` 单次前向传播即完成两项判分且输出 Token 为 `0`（Holdout 延迟 `0.748s`），配合置信度级联（$\tau=0.75$）仅升级 `2.04%` 样本即可让 Policy Recall 翻倍，显著优于纯大模型裁判的成本-效果权衡。 |

---

## 6. 本地可视化与交互入口

1. **Arize Phoenix 追踪与对比台**（`http://127.0.0.1:6006`）：运行 `.\.venv\Scripts\python.exe scripts\start_phoenix.py`，可查看 `northwind-v1-baseline` 父子 `span` 树、7 维 Annotations 筛选及 `Datasets & Experiments` 多版本 **Compare** 视图。
2. **Data Explorer 多标签数据透视表**：浏览器直接打开 [`dataframe_exports/index.html`](../dataframe_exports/index.html)，支持按 Stage Tab 切换、搜索与排序查看逐题诊断。
3. **Gradio 客服代理实时对话台**（`http://127.0.0.1:7860`）：运行 `.\.venv\Scripts\python.exe scripts\launch_app.py`，支持实时切换 `v1` 到 `v4-full` 与不同模型并同步落盘 Phoenix Trace。
