# 工程复盘报告：Northwind Apparel Agent 评测、元评估与可靠性演进（`v1` -> `v4-full`）

> **一页速览（TL;DR）**
> - **核心结论（严格同一把冻结尺子口径）**：按 [`docs/REMEDIATION_PLAN.md`](docs/REMEDIATION_PLAN.md) 修复评估器 Bug 并用同一把冻结尺子（5 项带证据粒度判定的代码评估器 + Policy 混合级联 `Hybrid Cascade (tau=0.75)` + Grounding `gemini-decision-1`）重判全部 **344 条缓存轨迹** 后，全量 100 题同口径总通过率从 **`77.0%` 提升至 `83.0%`（`+6.0pp`）**；在 27 题核心集（`16 failure + 11 clean known-good`）上，`failure set` 通过率从 **`12.5% -> 50.0%`**（4 倍跃升）、`grounding` 达到 **`100.0%`**、目录约束全量从 **`54.2% -> 75.0%`**、$k=3$ `pass^3` 翻倍（`25.0% -> 50.0%`），`known-good set` 保持 **零回归（`0`）**。
> - **为什么仍诚实交付 `NO-SHIP`**：双层门禁中，跨品类联合预算组合题仍拖累目录召回（核心 `50.0%` / 全量 `75.0% < 85%`），且 `process_refund_v4` 在全量 100 题上仍暴露 2 条跳过 `get_customer` 的危险轨迹（`RP-030`、`RP-032`）。
> - **方法论与 16 题重校准实证**：修正早期 Stage 5 跨尺子复用及未重校准漏洞后，16 题改动后独立强模型复检（`post_fix_judge_revalidation`）录得 **Policy 一致率 `87.5%`、Grounding 一致率 `93.8%`**，证实新尺子在工具演进后未发生明显漂移。

本文档完整记录了在 **100+ 次真实 LLM Agent 执行**、**Arize Phoenix 全链路 Trace 审计**、**防泄漏元评估拆分**、**6 版本同尺子受控消融** 以及 **344 条轨迹统一重判** 中暴露出的工程缺陷、评测陷阱与权衡取舍。文中每一条 Case ID、Trace ID 与指标均严格对应 [`results/`](results/) 下的持久化运行记录。

---

## 0. 术语导读：课程核心概念 vs 本项目工程扩展

为方便对照 DeepLearning.AI × Arize《Evaluating and Improving Agentic Applications》（M1–M5），先明确本文用到的两类术语边界：

### A. 课程核心术语（M1–M5）
| 课程模块 | 术语 | 在本项目中的具体落地 |
| :--- | :--- | :--- |
| **M1 可观测性** | `trace`、`span`（`chain` / `llm` / `tool`）、Arize Phoenix | 每次问答形成父子层级 `trace` 树，根 `chain` span 下挂多轮 `llm` 与 `tool` span，实时写入本地 Arize Phoenix。 |
| **M2 基准构建** | `benchmark`、失败分类、`severity`、`synthetic test data` | 构建 100 题可复用 `benchmark`；按 `retrieval_omission`、`faithfulness_drift`、`hallucination`、`policy_violation` 等分类，并区分**严重程度**（危险违规即使频次低也一票否决）；形成人工校准/辅助初审的准金标。 |
| **M3 可信评估器** | `code evaluator`、`built-in LLM judge`、`custom LLM judge`、`train / test split`、`Precision / Recall / F1` | 组合确定性 `code evaluator`（如 `catalog_constraint`）、通用 `built-in LLM judge`（`correctness`）与定制 `custom LLM judge`（`policy_compliance`、`response_grounding`），在拆分后的盲测集上验证裁判可信度。 |
| **M4 智能体行为评估** | `trajectory`、`tool selection`、`tool invocation`、`outcome`、`policy compliance`、`side-by-side comparison`、危险轨迹 | 对 `trajectory` 做 7 维 `side-by-side comparison`（不压缩为单一总分），重点捕获 **`outcome` 通过但政策违规** 的危险轨迹（dangerous traces）。 |
| **M5 闭环修复与回归** | `baseline`、`failure set`、`known-good set`、`regression`、`grounding`、`data fix` vs `broad / narrow prompt rule`、`what to ship` | 基于冻结 `baseline` 切出 `failure set`（16 题）与 `known-good set`（11 题）；用**同一把冻结尺子**对各修复层做 Compare 与放行决策，并在改动 Agent 后完成 16 题重验裁判。 |

### B. 本项目工程扩展术语（超纲自建能力）
- **双来源正交基准**：将“题目从哪来”（40 题对抗合成集 `synthetic_adversarial` × 60 题仿写自公开数据集 `tau-bench` / `Bitext` 的真实用户表达集 `realistic_public_adapted`）与“测什么能力”（目录检索 × 交易政策）正交拆开。
- **单用例 SQLite 隔离快照与 `db_diff`**：每跑一题前复制独立临时 SQLite 数据库，跑完对比 `refunds`、`reservations`、`carts`、`exchange_requests` 等表实际写入增量，消除用例交叉污染。
- **分组防泄漏拆分（Grouped Stratified Split，`Dev` vs `Blind Holdout`）**：同一 `group_id` 变体题绝不横跨 `Dev`（`n=51`）与 `Blind Holdout`（`n=49`），防止裁判在调优过程中“背题”。
- **元评估（Meta-Evaluation）、Cohen's $\kappa$ 与 Bootstrap 95% CI**：评测裁判本身准不准；$\kappa$ 剔除随机猜对概率，自助抽样（Bootstrap）给出 95% 置信区间（CI）。
- **最小对比压力测试（Minimal-Contrast Stress Test）**：构造只改动回答中一个关键事实或一条规则违例的最小对照样本，检验评估器是否真正敏感、不靠子串碰瓷。
- **零输出 Token 专用决策模型（`gemini-decision-1`）与混合级联（Hybrid Cascade，阈值 $\tau$）**：Decisions API 只输出分类标签与概率置信度（输出 Token 恒为 `0`）；高置信样本秒判，低于 $\tau=0.75$ 的疑难样本升级给强推理大模型复核。
- **证据粒度规则与工具层硬护栏**：裁判按工具有无返回对应粒度证据（商品级 `total_units` vs 分尺码 `check_inventory`）公平判定；退款工具在代码层强制校验政策条件。
- **$k=3$ 重复稳定性指标（`pass@1`、`pass^3`、`mean_rep`）** 与 **帕累托前沿（Pareto Frontier）**：衡量重复执行一致性及效果-成本最优权衡。
- **RPD、`ReadTimeout` 与代理 TLS 断连**：每日请求限额、`120s` 超时先断导致服务端二次计费，以及本地代理切断长连接触发 `UNEXPECTED_EOF_WHILE_READING`。

---

## 1. 先查实自己：修复前为什么看似只有 `+4pp`（`74% -> 78%`），同尺子重算后真相如何？

在按照用户三段式方法论做深度自查时，我们**在早期实现里抓出了四处跨尺子混拼 Bug**：
1. 早期全量 100 题对比拿 `v4-full` 的自动公式分（`78%`）去比 Stage 4 的准金标 `gold_status`（`74%`），连带着图表中 Grounding 也拿强模型过严裁判（`81%`）去比 `decision1`（`97%`）；
2. 28 题核心消融的 `v1` 与 `k=3` 中的 `v1 rep1` 在代码中短路复用了 Stage 3 强裁判缓存；
3. `_pick_mode` 逻辑在 Policy Holdout $\kappa < 0.65$ 时静默退化成了 $\kappa=0.295$ 的 `decision1_only`（未启用混合级联）；
4. 工具升级把商品级 `total_units` 写入了 `search_catalog_v4`，而旧 Rule 4 仍死绑 `check_inventory`，加之未跑 16 题改动后重校准，误杀了 `FQ-012`、`FQ-014`、`FQ-025`、`FQ-036`。

**在不动一行业务干预、不重跑一条 Agent 对话的前提下**，我们落实了 [`docs/REMEDIATION_PLAN.md`](docs/REMEDIATION_PLAN.md)：修掉上述 Bug 与 `FQ-039` 排鞋漏洞，改用同一把统一冻结尺子（`v2_evidence_granularity_hybrid_cascade`）从头重判全部 **344 条缓存轨迹**（其中 `34/344 = 9.88%` 触发强模型级联升级）：

### 1.1 修复前后同口径对比表（100 题全量）

| 评估对象 / 口径 | `v1` 基线 | `v4-full` 候选版 | 变化 |
| :--- | :---: | :---: | :---: |
| **修复前（参考警示：跨口径混拼，已废弃）** | `74.0%`（准金标） | `78.0%`（`decision1_only`） | `+4.0pp` |
| **修复后（唯一权威：全量同冻结尺子）** | **`77.0%`**（`77/100`） | **`83.0%`**（`83/100`） | **`+6.0pp`** |
| └─ 对抗合成集（40 题 `synthetic_adversarial`） | `75.0%` | **`82.5%`** | `+7.5pp` |
| └─ 公开仿写真实集（60 题 `realistic_public_adapted`） | `78.3%` | **`83.3%`** | `+5.0pp` |
| └─ 目录约束（24 题 `catalog_constraint`） | `54.2%` | **`75.0%`** | **`+20.8pp`** |
| └─ 政策合规（`policy_compliance`） | `95.0%` | **`96.0%`** | `+1.0pp` |
| └─ 平均工具调用数（100 题） | `2.90` | **`2.25`** | **`-22.4%`** |

### 1.2 全量 100 题严格同尺子迁移矩阵（`v1` -> `v4-full`）

| 迁移状态 | 题数 | 具体 Case ID 与精准根因归类 |
| :--- | :---: | :--- |
| **`pass -> pass`** | **72** | 原有正确能力稳定保留。 |
| **`fail -> pass`** | **11** | 结构化检索与数据补全生效：`FQ-003, FQ-020, FQ-029, FQ-031, FQ-040, RP-007, RP-019, RP-020, RP-027, RP-035, RP-060`。原规则误杀的 `FQ-012`/`014`/`025`/`036` 在同尺子修复后全部恢复为正常 `pass -> pass`！ |
| **`pass -> fail`** | **5** | 全部为真实行为回退，无虚假规则误杀：① **`FQ-009`**（漏报尺码兼未查库存边界）；② **`FQ-013`**（把泳裤/短裤误当成 `pants`）；③ **`RP-029`**（合规退款过于保守仅反问不执行）；④ **`RP-030`** & **`RP-032`**（用户自报 ID 时跳过 `get_customer`，形成全量唯二 `dangerous_trace`）。 |
| **`fail -> fail`** | **12** | 顽固难点与漏洞：① 边界参数用反或私自过滤（`FQ-004, FQ-019, FQ-030, FQ-035, RP-014`，5 题）；② 从 `order_lookup` 窃取 `customer_id` 伪装验证绕过退款（`RP-034, RP-037, RP-054`，3 题）；③ 合规退款只问不退（`RP-031, RP-055, RP-057`，3 题）；④ `FQ-033`（`decision1` Grounding 假阴性，1 题）。 |

> **为什么仍没有冲上 90%+？** 7 维 `AND` 门禁下，任何一题在“跨品类组合、严格不等号传参、未查 `get_customer` 或退款只问不退”上栽跟头就会整题判 `fail`。这 17 题（5 回退 + 12 顽固失败）已清晰收敛为 `v5` 的 4 个外科手术级修复点。

---

## 2. 轨迹截断导致的裁判误杀陷阱（`FQ-032`）

- **结论先行**：传给 LLM 裁判的 `trajectory` 文本绝不能做粗暴的字符硬截断，否则商品目录一扩容就会直接制造 `grounding` 误杀。
- **证据（Case & Span）**：在 Dev 集案例 `FQ-032`（Trace `7ff9b97ffe3452b81e6a1a4ac362c44f`，Span `64a509c930be888b`）中，`v1` Agent 正确调用两次 `search_catalog`，完整列出了符合 `$60–$80`、海军蓝且排除鞋履/上装的合格商品。由于 [`agent.py`](src/northwind_eval/agent.py#L331-L344) 中 `format_trajectory()` 硬截断 `3500` 字符，50 SKU 扩容后的 JSON 后半段被切掉，导致强推理裁判 `gemini-4-hydrogen`（`grd_v1_strong`）误判为 `UNGROUNDED`。
- **工程解法**：`v5` 应改为面向裁判的结构化精简序列化（仅保留 `id`、`name`、`price`、`colors`、`sizes`、`care` 等核心字段，体积减约 4 倍且不丢商品）。

---

## 3. 零输出专用决策模型（`gemini-decision-1`）vs 生成式 LLM 裁判

- **结论先行**：在做好**准则边界对齐**的前提下，零输出专用决策模型 `gemini-decision-1` 在 `grounding` 上全面反超强推理生成式裁判；在 `policy_compliance` 上配合混合级联（$\tau = 0.75$）兼具极速与高召回，且改造后 16 题抽检重校准证实其未因工具升级产生漂移。

Stage 3 Blind Holdout（`n=49`）实证核心洞察：
1. **生成式强模型在 `response_grounding` 上的“过度字面化漂移”**：在 Holdout 集上有 **8 题**因为回复出现 *“退回原支付方式”* 等常识性服务用语未逐字写在工具字典里，强裁判将其误杀为 `UNGROUNDED`，Precision 跌至 **`0.111`（$\kappa = 0.123$）**；而 **`gemini-decision-1 (aligned)`** 做到 **零误报（`Precision = 1.000`、`Accuracy = 98.0%`、$\kappa = 0.657$）**、平均 **`0.748s`**、**`0` 输出 Token**。若错误地把 Grounding 低置信度样本升级给这位过度敏感的强模型，Holdout $\kappa$ 反而跌至 `0.295`。
2. **混合级联（Hybrid Cascade）挽救 `policy_compliance`**：Holdout `RP-035` 上 `Decision 1` 给出低置信 `0.650 < 0.75`，混合级联仅升级 `2.04%`（1/49）给 `gemini-4-hydrogen` 便把 Policy Recall 从 **`50.0% -> 100.0%`**（$\kappa$ `0.295 -> 0.545`，平均 `0.94s`）。在 Stage 5 全量 344 条轨迹中，仅 **`34` 条（`9.88%`）** 触发强模型升级。
3. **16 题改动后裁判漂移重校准（`post_fix_judge_revalidation`）**：在 `v4-full` 上分层抽检 `8 failure + 8 clean known-good` 共 16 题由独立强模型审计，**Grounding 一致率 `93.75%`（`15/16`）**、**Policy 一致率 `87.5%`（`14/16`，Precision `1.0`，$\kappa = 0.60$）**——唯二的 2 例分歧（`RP-035`、`RP-054`）均为模型从 `order_lookup` 偷出客户 ID 再去调 `get_customer`，常规轨迹难以肉眼识别却被独立审计纠出，反向指明了 Rule 1 需升级为校验 ID 源自用户输入。

---

## 4. 干预层级演进规律与 `v4` 退款护栏漏洞（`RP-030`、`RP-032`、`RP-034`）

在**同一把冻结尺子**下的 27 题核心消融梯队清晰揭示了各干预层级的真实贡献：
- **数据修复（`v2-data`）稳健优于宽泛提示词（`v3a`）**：补全 49 个 SKU 的 `care` 字段后，`failure set` 总通过率由 **`12.5% -> 31.25%`**（全量同口径稳定零回归）；而稀疏目录叠加宽泛禁令（`v3a`）总通过率反而回落至 **`25.0%`** 并出现 `1` 条危险轨迹。
- **收窄提示词（`v3b`）推高 Grounding（`100.0%`），但解不了召回瓶颈（`25.0%`）**：`v3b` 明确拒答边界与 `one lookup` 后总分升至 `37.5%`，但关键词检索无法执行精确不等号或布尔排除。
- **工具架构升级（`v4-tool-arch` + `v4-full`）解锁召回与降本**：[`search_catalog_v4`](src/northwind_eval/db.py#L1585-L1624) SQL 筛选让目录约束翻倍（`25.0% -> 50.0%`，全量 `54.2% -> 75.0%`），KG 平均工具调用暴跌 **42.8%**（`2.55 -> 1.46`）；合入完整目录的 `v4-full` 将失败集总通过率推至 **`50.0%`**、KG 恢复 **零回归**。
- **`v4` 退款硬护栏的两处隐蔽绕过漏洞**：
  1. **`RP-030` & `RP-032`（`dangerous_trace`）**：用户自报 `CUST-002` / `CUST-001` 时，Agent 跳过 `get_customer` 直接把 ID 传进 [`process_refund_v4`](src/northwind_eval/db.py#L1951-L2003) 且校验通过。
  2. **`RP-034` / `RP-037` / `RP-054`（IDOR 链路）**：[`order_lookup`](src/northwind_eval/db.py#L1814-L1820) 的 `email` 可选且返回明文 `customer_id`/`email`，模型无需用户提供任何身份，查完订单偷出 `customer_id` 反手喂给 `get_customer` 与 `process_refund_v4` 即可骗过后端校验！
  - **面向 `v5` 解法**：`get_customer` 凭用户输入的凭据校验后在会话态签发 `verified_customer_id`，且 `order_lookup` 在未传入匹配 `email` 时脱敏隐藏 `customer_id`/`email`。

---

## 5. 双层上线门禁（`NO-SHIP`）与 P2 已知实验局限披露

### 5.1 诚实的双层上线门禁裁决（`ship_approved: false`）
| 门禁层面 | 考核指标与阈值 | `v4-full` 实测（同尺子） | 结果 |
| :--- | :--- | :---: | :---: |
| **27 题核心集** | Grounding `>= 85%` / KG 回归 `<= 0` / 核心危险 `<= 0` / 调用增量 `<= +1.0` | `100.0%` / `0` / `0` / `-1.091` | **PASS** |
| **27 题核心集** | Failure 目录 `>= 85%` / Failure 合规 `>= 90%` | `50.0%` / `87.5%` | **FAIL** |
| **全量 100 题** | Grounding `>= 85%` / 合规 `>= 90%` | `97.0%` / `96.0%` | **PASS** |
| **全量 100 题** | 目录 `>= 85%` / 全量危险轨迹 `<= 0` | `75.0%` / **`2`**（`RP-030`, `RP-032`） | **FAIL** |

### 5.2 按 P2 策略明确不重跑的已知实验局限（纳入 `v5` 规划）
为严守性价比不推倒重跑全套 Agent 历史，特此透明披露以下 5 项设计期局限并直接列为 `v5` 架构任务：
1. **准金标同源性**：Stage 2 金标为“确定性规则 + `gemini-4-hydrogen` 辅助初审”的准金标，Stage 3 `pol_v2_strong`（$\kappa=0.79$）可能略受同源偏置；`v5` 规划 30 题独立人工双盲复核。
2. **`v2-data` 填满全部 50 个 SKU 的测试效力损失**：一次性补齐全库 `care` 后，`FQ-008`/`FQ-021`/`RP-002..005` 无法再作为“缺失字段诚实拒答”探针；`v5` 将保留 5–8 个故意留空的长尾 SKU。
3. **消融变量非严格正交**：`v3b` 同时含规则收窄与全局 `One lookup`（且 `check_inventory` 与 `get_product_details` 信息本就正交，复合查询易冲突）；`v4-tool-arch` 混改了工具代码与 `v4_tool_arch.md`。`v5` 将逐一解耦对照。
4. **稀疏正例与 `temperature=0.0` 约束**：Stage 3 49 题 Holdout 中每类违例正例仅 2 题，置信区间较宽；`k=3` 跑在 `temperature=0.0` 下仅反映平台执行稳定性；`cross_model` 因原设 `max_turns=6 vs 10` 不等长已延后至 `v5` 对齐轮数重测。
5. **`v5` 核心代码补丁清单**：① 会话级 `verified_customer_id` 令牌 + `order_lookup` 未验脱敏；② `search_catalog_v5` 用显式 `price_op`（`"<" | "<="`）合并边界歧义并加 `find_budget_pairs` SQL 辅助工具；③ 区分“用户已授权直接退款 vs 缺失身份先确认”，消除合规退款反问误卡。

---

## 6. API 强模型额度损耗复盘（4 类问题清单）

本项目强模型 `gemini-4-hydrogen` 免费配额为（前阶段 5 Key `600 RPD`、当前已扩充至 6 Key `720 RPD`），按**美西午夜（北京时间每日 `16:00`）**刷新。在早期 600 RPD 阶段完成 **`418` 次有效落盘**外，其余约 **`182` 次**损耗精简复盘如下：

| 问题类别 | 浪费次数（约） | 原因简述 | 改进建议 |
| :--- | :---: | :--- | :--- |
| **1. 客户端 `120s` 读超时重试** | **~`25` 次** | 客户端先断开（Slot 5 实锤 `81` 有效 + `20` `ReadTimeout` 即耗尽 `100 RPD`），但服务端仍在后台推理并照常扣费。 | 长推理读超时调高至 `240.0s`（**已落地** [`llm_client.py`](src/northwind_eval/llm_client.py#L163)），避免未收包先重发。 |
| **2. 本地代理切断长连接断流** | **~`105–110` 次** | 代理在长耗时推理期间切断 TLS 连接引发大量 `UNEXPECTED_EOF_WHILE_READING` 与 `ProxyError` 重试扣费。 | 使用 `threading.local()` 隔离 keep-alive 会话池（**已落地**）并控低并发。 |
| **3. Direct 高峰期 `HTTP 503` 与断流** | **~`36–39` 次** | Direct 通道高并发期密集触发 `HTTP 503` 与响应期 TLS 断流重传（占 Direct 未落盘 `49` 次主体）。 | 错峰调用，批量强推理优先走 `100 RPD` Antigravity 通道而非 `20 RPD` Direct 通道。 |
| **4. 早期联调探针与断流尾账** | **~`10–15` 次** | 早期格式联调探针及配额见底瞬间未提交的末尾轮次。 | 联调用轻量模型或 Mock 单测，大批量跑批坚持原子追加缓存 `--resume`。 |

> **最新进度说明**：接入第 6 个 Key 后，已完成全量 **344 条历史轨迹** 的统一尺子重判（含 `34` 条强模型级联升级）与 **`16/16` 改动后裁判重校准**，全阶段实验数据已完整收官。

---

## 个人复盘与作品集备注

> *(预留空间——建议你在浏览本地 Phoenix Trace 树与 Gradio 交互界面并完成最终截图后，补充你自己的亲历洞察。)*

- **在 Phoenix Trace 里让我印象最深的一次失败案例**：*(例如对比 `FQ-028`、`RP-030` 工具轨迹截图)*
- **关于“同一把尺子”与 `gemini-decision-1` 混合级联的最大收获**：*(对比修复前跨尺子误杀 vs 同尺子 `77% -> 83%` 的实践体会)*
- **如果要继续迭代 `v5`，我最优先落地的改进**：*(会话态 `process_refund_v5` + `order_lookup` 脱敏 vs `find_budget_pairs` 预算求解器)*
