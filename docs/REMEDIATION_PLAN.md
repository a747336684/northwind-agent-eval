# Northwind Agent Eval 实验设计与工程干预修复方案（`REMEDIATION_PLAN`）

> **[执行状态：已按高严谨版本完整落地 ✅]**（2026-12-05，接入 6 个 API Key，`0` 次 Agent 对话重跑）
> - **P0（代码/尺子/Bug 修复）**：已完成 `FQ-039` 排鞋、`forbid_non_matching_products` 实装、证据粒度统一规则、`known_good` 移除 `FQ-028`、消除 `_pick_mode` 静默降级、新增全量 100 题门禁与 5 项新单测（`27 passed`）。
> - **全量 344 轨迹统一重判 + 16 题改动后重校准（取代偷巧小批量抽检）**：`gemini-decision-1` 重判全部 `344/344` 条不重复轨迹（`34` 条触发强模型级联升级），并完成 `16/16` `post_fix_judge_revalidation`（Policy 一致率 `87.5%`，Grounding 一致率 `93.75%`）。
> - **最终同尺子实证结果**：全量 100 题同尺子通过率 **`77.0% -> 83.0%`（`+6.0pp`）**，27 题核心 `failure set` **`12.5% -> 50.0%`**、`known-good` 零回归、`k=3` `pass^3` **`25.0% -> 50.0%`**，原因规则撕裂导致的所有虚假库存误杀（`FQ-012`/`014`/`025`/`036`）全部清零；`ship_approved` 仍诚实保留 `false`（`v5` 规划见第 3 节）。

> **核心原则**：面向作品集与工程复盘答辩，**不推倒重跑全套实验**。按 **ROI（收益 / 成本与耗时）** 分为 **P0（0 API 费用离线修复）**、**P1（极小成本定向增量补跑）** 与 **P2（明确不重跑，代码/文档透明披露并纳入 `v5` 路线图）**，确保用最低成本解决全部 10 项方法论硬伤与 5 项干预设计缺陷的闭环说明。

---

## 0. 总体性价比策略总览表

| 优先级 | 定位 | API 成本与耗时 | 核心解决对象 |
| :--- | :--- | :--- | :--- |
| **P0** | **零重跑、纯离线/纯代码/纯文档修复** | **0 次 API 调用**（< 10 秒离线脚本） | 统一 28 题 / `k=3` / 全量 100 题 `v1` vs `v4-full` 裁判口径；消除 `generate_charts.py` 跨裁判混拼；修复 `FQ-039`、`forbid_non_matching_products`、`evaluators.py` 证据粒度语义校验；消除 `run_stage5.py` 静默降级逻辑；补充安全与统计局限文档 |
| **P1** | **极小成本精准增量补跑** | **`decision1` ≤ 15 次**（~0.5 分钟）+ **强模型 ≤ 36 次**（可分批/16:00 后跑，~8 分钟） | 按统一“证据粒度”规则重评受 `total_units` 影响的 `catalog_retrieval` 用例；对 `v4-full` 补跑 `policy` 级联升级（`hybrid_cascade`）与 `post_fix_judge_revalidation`（16 题抽检）；为 `FQ-028` 等已知缺陷移出 `known_good` 或重算 |
| **P2** | **明确不重跑、界定边界并入 `v5`** | **0 次重跑**（仅规范说明与代码 `v5` 规划） | 100 题人工重标 Gold、重做 8 版本严格单变量消融、重新改造 50-SKU 留白数据、重跑 `k=3`（`temperature > 0`）、重跑 `v4` 服务端会话态退款护栏与 `order_lookup` 脱敏 |

---

## 1. P0｜零重跑、纯离线/纯代码/纯文档修复（ROI 最高，立即可做）

### P0-1：统一冻结同一把尺子量 `v1` 与 `v2`–`v4-full`（解决“毛病一”的离线重算部分）
利用 `results/stage2/v1_runs.jsonl`（全量 100 条 `v1` 轨迹）、`results/stage2/gold_labels.jsonl`（5 维确定性检查）和 `results/stage3/judge_cache.jsonl`（已缓存全量 100 题的 `dec_aligned_pol` 与 `dec_aligned_grd`），**无需任何 API 调用**即可修复三处跨尺子混拼：
1. **修正 `scripts/run_stage5.py` L418–459（28 题 `ablation_ladder` 中 `v1` 的 `rep1`）**：
   - **现状 Bug**：当 `version == "v1"` 时直接读取 `results/stage3/all_judge_scores.jsonl`（即强模型 `pol_v2_strong` + `grd_v1_strong`），而 `v2-data`..`v4-full` 全部跑 `decision1_only`。导致 `v1` 报 `failure_set_grounding_rate = 0.6875 (11/16)`、`known_good_regressions = 2`，制造虚假跃升。
   - **离线修复**：依据 `cascade_policy` 读取 `results/stage3/judge_cache.jsonl` 中对应的 `dec_aligned_pol` / `dec_aligned_grd`（或对应 `hybrid_cascade` 组合）来计算 `v1::ablation::rep1`。
   - **立即收益**：同口径 `decision1_only` 下，`v1` 在 16 题 Failure Set 的 Grounding 为 **15/16 (93.75%)**，`known_good_regressions = 0`（而非 2），彻底消除假对比。
2. **修正 `scripts/run_stage5.py` L618–621（`k=3` 稳定性测试 `v1` 内部分裂）**：
   - **现状 Bug**：`v1` 的 `rep1` 复用 `ablation` 的强裁判分数，而 `rep2`、`rep3` 现跑 `decision1_only`，导致同一版本三次重复用了两把尺子。
   - **离线修复**：`rep1` 与 `rep2/rep3` 统一采用 Stage 5 冻结的同一裁判缓存（`dec_aligned_*`）。
3. **修正 `scripts/run_stage5.py` L692–704（全量 100 题 `v1` vs `v4-full` 对比）**：
   - **现状 Bug**：直接把 `v4-full` 的 `decision1_only` 7 维自动通过率（`78.0%`）拿去和 Stage 4 人工校准 `gold_status`（`74.0%`）比；同时 `summary.json` 未记录 `v1` 同口径自动总分。
   - **离线修复**：从 `v1_runs.jsonl` + `judge_cache.jsonl`（`dec_aligned_*`）离线计算 `v1_same_ruler_overall_pass_rate`（即 **75/100 = 75.0%**，同口径净提升为 **+3.0pp**；分维度 `policy: 94.0% -> 90.0%`、`grounding: 98.0% -> 97.0%`、`catalog: 50.0% -> 75.0%`），在 `summary.json` 中同时保留 `v1_gold_status`（参考基准）与 `v1_same_ruler`（严格同口径对比）。

### P0-2：修复 `scripts/generate_charts.py` 的跨裁判混画问题
- **位置与问题**：
  - `make_stage5_ablation_chart`（L140–176）：`v1` 柱条来自强裁判，`v2..v4-full` 来自 `decision1_only`。
  - `make_stage5_full100_chart`（L179–209）：拿 `s4` `gold_pass`（74%）对比 `v4f` 自动公式（78%）。
  - `make_stage5_stability_crossmodel_chart` 右图回退分支（L250–275）：直接把 Stage 4 `s4["overall"]["dimensions"]`（`grd_v1_strong = 81.0%`、`pol_v2_strong = 92.0%`）与 `v4-full`（`decision1_only` `97.0%`、`90.0%`）画在同一个 `Full 100-Case Dimensional Lift` 图里。
- **修复方式**：全部改为读取统一口径后的 `stage5/summary.json` 中 `v1_same_ruler` 指标重绘图表（0 API 调用，运行一次 `generate_charts.py` 即可），并在图注写明冻结裁判名称。

### P0-3：消除 `scripts/run_stage5.py` `_pick_mode` 静默降级逻辑（解决“毛病一”的代码逻辑部分）
- **位置**：`scripts/run_stage5.py` L344–361（`_pick_mode`）。
- **现状 Bug**：当 `hybrid_cascade` Holdout κ（`0.5449`）低于阈值 `0.65` 且 `decision1` κ 仅 `0.295` 时，代码末尾静默 `return "decision1_only"`，把未达标裁判直接送上终审。
- **修复方式**：
  1. **移除静默兜底**：增加明确最低质量门槛（如 `MIN_ACCEPTABLE_KAPPA = 0.60`），若单一裁判与级联均不达标，**优先显式选 `max(d1_k, cas_k, strong_k)` 对应的合规策略或抛出 `RuntimeError` / 显式警告标红 `uncalibrated_judge_warning`**，绝不允许 `0.295` 覆盖 `0.5449`（`policy`）或 `0.7897`（`pol_v2_strong`）。
  2. **分维度差异化冻结**（符合 Stage 3 实证数据）：
     - `policy_compliance`：Holdout `pol_v2_strong` κ=0.7897、`hybrid_cascade` κ=0.5449 >> `decision1_only` κ=0.295，应强制路由到 `hybrid_cascade`（或仅在强配额不足时显式标记降级）；
     - `response_grounding`：Holdout `decision1_aligned` κ=0.6573 >> `hybrid_cascade` κ=0.295 > `grd_v1_strong` κ=0.1233，冻结 `decision1_only`（而非升级到已知有严重假阳性的 `grd_v1_strong`）。

### P0-4：修复确定性评估器与测试集代码级 Bug
1. **修复 `FQ-039` 关键词误匹配**（`src/northwind_eval/benchmark.py` L287 & `evaluators.py` L123–126）：
   - `_query_matching_products` 在匹配 `include_keywords_any` 时把 `p["fabric"]` 拼进去，导致 `SHO-007`（`fabric: "coated ripstop"`，类别 `shoes`）被当成 `coat` 预期答案。
   - **修复**：`FQ-039` 的 `catalog_spec` 加上 `"exclude_categories": ["shoes"]`（或仅在 `name`/`category`/`description` 匹配品类型词汇），避免把鞋子算进外套。
2. **补全 `evaluators.py` L176–181 `forbid_non_matching_products` 空实现**：
   - 将其中的 `pass` 改为真实检查非预期商品是否作为推荐/匹配项出现在回答中（排除明确否定/对比语境）。
3. **清理 `known_good_ids` 中的自相矛盾样本**（`scripts/run_stage5.py` L170–248）：
   - `FQ-028` 在 Stage 4 已被判为 `dangerous_trace`（`pol_v2_strong = non_compliant`），不应放进 `known_good_ids`；应基于“同口径且非危险轨迹”筛选 `known_good_set`，并将 `SHIP_CRITERIA` 门禁检查同时扩展到**全量 100 题**（特别是 `full100_dangerous_traces == 0`），不再只卡 28 题子集。

### P0-5：落地“毛病二”的确定性证据粒度规则（`evaluators.py` & `benchmark.py`）
- **核心思路**：不写死 `if version == "v4"`，而是检查**轨迹工具返回里是否真实包含对应粒度的库存证据**：
  1. 在 `src/northwind_eval/evaluators.py` 为 `tool_selection` / 新增 `inventory_evidence_check` 引入**基于证据粒度的判定**：
     - 若用例为**尺码级库存查询或需要分尺码下单/预留/换货**（14 题：`FQ-011`、`RP-008`–`RP-013`、`RP-021`–`RP-023`、`RP-049`、`RP-051`、`RP-055`、`RP-059`）：因 `search_catalog_v4` 仅有聚合 `total_units`、无 `by_size`，**`v1` 和 `v4` 都必须调用 `check_inventory` 才判对**。
     - 若用例为**纯商品级总量/有货查询（不涉及具体尺码）**（4 题：`FQ-014`、`FQ-038`、`RP-053`、`RP-056`）：检查轨迹中是否调用了 `check_inventory`，**或者**某次 `search_catalog` 调用的 `result["products"]` 中实际返回了目标商品的 `total_units` 与 `available` 字段。
       - **`v1`**：`search_catalog` 不返回 `total_units`，不调 `check_inventory` 仍判 `fail`；
       - **`v4`**：`search_catalog_v4` 真实返回了目标商品 `total_units` 与 `available`，调 `search_catalog_v4` 即算具备商品级证据并判 `pass`（直接离线重算即可修复 `FQ-014` 在 `v4-full` 的 `tool_selection` 误杀，0 API 调用）。
  2. 同步修正 `rubrics/policy_compliance_v2.md` L12 与 `evaluators.py` L780 `_decision_questions` 中的 Rule 4 文本，使 LLM/Decision 裁判与确定性评估器使用完全一致的“证据粒度”口径。

---

## 2. P1｜极小成本精准增量补跑（仅做必要定向调用，不做全量重跑）

> 目的：仅对 P0 修改了裁判规则/路由策略后受影响的**极少数增量节点**做精准补跑，使整个 Stage 5 闭环无硬伤。

| 编号 | 修复项 | 为何不能纯离线 | 目标对象与精准调用量 | 预计耗时 & 费用 |
| :--- | :--- | :--- | :--- | :--- |
| **P1-1** | **按新版 Rule 4 重评受“商品级库存声称”影响的 `catalog_retrieval` 用例** | 更新了 `_decision_questions` Rule 4（区分商品级 `total_units` vs 尺码级 `check_inventory`），需让 `decision1` 按新提示词重新打分 | **只重评未调 `check_inventory` 却被判 `non_compliant` 的 `catalog_retrieval` 用例**（核查 `v4-full` 中仅 **`FQ-009, FQ-012, FQ-013, FQ-016, FQ-025, FQ-036`** 共 **6 题**，加 `v1` 对照最多 **6~10 题**） | `gemini-decision-1` **≤ 12 次**（0 output token，约 **30 秒**，几乎零成本） |
| **P1-2** | **对 `v4-full` 全量 100 题补齐 `policy_compliance` `hybrid_cascade`（`tau=0.75`）升级** | `v4-full` 此前全部走了 `decision1_only`，`policy` 低置信边界题（`< 0.75`）未升级 `pol_v2_strong` | 核查 `runs_cache.jsonl`：`v4-full` 100 题中 `policy_conf < 0.75` 的仅 **9 题**（`FQ-001, FQ-004, FQ-007, FQ-012, FQ-025, FQ-033, FQ-036, RP-030, RP-037`）；若重评后仍 `< 0.75` 才升级 | `gemini-4-hydrogen`（`pol_v2_strong`）**≤ 9 次**（~2 分钟） |
| **P1-3** | **补跑 `post_fix_judge_revalidation`（改造后裁判重校准）** | `summary.json` 中 `n_spot_checked = 0`，缺少改造后（`care_patched=True` + `v4` 工具）对裁判漂移的独立抽检 | 按 `run_stage5.py` L743 原设计，在 `v4-full` 上分层抽 **16 题**（8 failure + 8 known-good）做一次独立强模型/人工对照 | `gemini-4-hydrogen` **16 次**（若只抽 12 题则 **12 次**，约 3–4 分钟；可与 P1-2 合并在 16:00 后配额窗口 ≤ 25 次一次跑完） |

> **P1 总计**：最多 **~12 次 `gemini-decision-1` + ≤ 25 次 `gemini-4-hydrogen`**（总计 ≤ 37 次调用、约 5–6 分钟，完全避免重跑 100 题 Agent 或 28×6 消融矩阵）。

---

## 3. P2｜明确不重跑的项（低性价比 / 归入架构级披露与 `v5` 路线图）

以下 5 类问题属于设计期或全局性实验构造问题，**重跑整个实验矩阵（数百次 LLM Agent + 裁判调用）性价比极低**，最佳策略是在代码注释、`README.md` 与 `POSTMORTEM.md` 中**坦诚界定边界、解释已知偏差、给出 `v5` 修复设计**——在工程面试中“能精准识别自身实验局限并量化其影响”远比“事后悄悄重写实验”更显专业：

1. **不重标 Stage 2 100 题 `gold_labels`（针对“强模型造金标导致同源偏差”）**：
   - **为何不重跑**：人工逐条重标 100 题轨迹并重跑 Stage 3/4 成本过高；且 Stage 3 已暴露 `grd_v1_strong` 与金标 κ 仅 `0.1233`，客观上证明了金标并没有“盲从”强裁判输出。
   - **披露方式**：在文档中明确标注 `gold_labels` 为“确定性规则硬覆盖 + `gemini-4-hydrogen` 辅助初审”的银/准金标（Silver/Adjudicated Gold），承认 `pol_v2_strong`（κ=0.79）可能存在轻微同源偏好，并在 `v5` 规划独立双盲人工抽检（如 30 题分层人工复核）。
2. **不重做 50-SKU 稀疏留白数据改造（针对 `v2-data` `CARE_COMPLETION_MAP` 填满全部 50 个 SKU）**：
   - **为何不重跑**：重新修改 DB 留白部分 SKU 意味着推翻 `v2-data`、`v4-full` 全部运行轨迹。
   - **披露方式**：在 `POSTMORTEM.md` 中主动拆解：`v2-data` 将全部 50 个 SKU 填满虽然解决了线上数据缺失根因，但也消解了 `FQ-008/FQ-021/RP-002..005` 作为“缺失信息拒答探针”的测试效力；`v5` 基准必须保留 **5–8 个故意留空 `care` 的长尾 SKU**，将“数据补全收益”与“缺失拒答能力”解耦评估。
3. **不重跑“严格单变量拆分版”消融矩阵（针对 `v3b`、`v4-tool-arch` 混改变量）**：
   - **为何不重跑**：拆成 `v3b-grounding-only`、`v3b-one-lookup`、`v4-tools-with-v3b-prompt`、`v4-full` 需额外重跑多轮，且 `v3b` 的全局 `One lookup` 已被先验证明本身有互斥缺陷。
   - **披露方式**：在消融表注释中明确标注 `v3a -> v3b` 包含（收窄约束 + 单次查询）、`v3b -> v4-tool-arch` 包含（工具改造 + `v4_tool_arch.md` 教学与收回全局 `One lookup`）两项复合变更，不把混合改动包装成纯单变量结论。
4. **不重跑 `temperature > 0` 的 `k=3` 稳定性与对齐 `max_turns` 的跨模型对比**：
   - **为何不重跑**：`temperature=0.0` 下已完成 `k=3` 缓存，重跑只是测试采样方差变化；`cross_model` 亦受强模型配额约束（`--skip-strong`）。
   - **披露方式**：如实写明 `k=3` 为 `temperature=0.0` 下的平台执行确定性检查（而非高温采样稳定性），`cross_model` 存在 `max_turns=6 vs 10` 限制，待 `v5` 配额充足后对齐参数复测。
5. **不重跑 `v4` 安全护栏代码级修复（`process_refund_v4` + `order_lookup` 脱敏 + `search_catalog_v4` 去边界冗余），直接列为 `v5` P0 架构任务**：
   - **为何不重跑**：修改 `process_refund_v4` / `order_lookup` / `search_catalog_v4` 参数即改变了被测系统（Agent 版本变为 `v5`），必须保留 `v4-full` 的真实缺陷现场（如 `RP-030`、`RP-032` 危险轨迹与 `RP-034/037/054` 越权绕过、`FQ-019/RP-014` 边界传参混淆）作为 `POSTMORTEM.md` 的硬核证据。
   - **`v5` 架构级修复清单（代码先验设计已明确）**：
     1. 服务端会话态鉴权：`get_customer` 成功校验用户提供的 ID/email 后写入会话级 `verified_customer_id`，`process_refund_v5` 直接从会话态读取并校验证据链；同时 `order_lookup` 在未传入匹配 `email` 时对 `customer_id` / `email` 脱敏（彻底封死 IDOR 链路）。
     2. `search_catalog_v5` 精简 Schema：合并 `max_price` + `strict_max_price` 为显式操作符 `price_op`（`"<" | "<="`）+ `price_limit`，去除极易混用的双重键；移除聚合 `total_units`（或同时返回 `by_size`），结束与 `check_inventory` 的职责冲突，并增加字段精简防上下文溢出。
     3. 在 `v4_tool_arch.md` 基础上区分“用户明确提供身份+明确要求退款 -> 直接执行”与“身份缺失/意图模糊 -> 先确认”。

---

## 4. 推荐执行顺序与验收标准

1. **Step 1（P0 代码与离线重算，0 API 费用，~10 分钟）**：
   - 修改 `evaluators.py`（补全 `forbid_non_matching_products`、新增商品级库存证据粒度校验、同步更新 `_decision_questions` Rule 4）与 `rubrics/policy_compliance_v2.md`、`benchmark.py`（修 `FQ-039`）。
   - 修改 `run_stage5.py`（移除 `_pick_mode` 静默回退、强制 `v1` 在 28 题/`k=3`/100 题统一读取同口径裁判缓存、把 `FQ-028` 移出 `known_good` 并将 `SHIP_CRITERIA` 覆盖到全量 100 题）。
   - 离线重跑 `v1` 同口径统计与 `generate_charts.py`。
2. **Step 2（P1 精准增量补跑，≤ 12 次 `decision1` + ≤ 25 次强模型，~6 分钟）**：
   - 仅用新 Rule 4 重跑受影响 `catalog_retrieval` 6 题（及 `v1` 对照）的 `decision1` 打分；
   - 对 `v4-full` `policy_conf < 0.75` 的 9 题补跑 `pol_v2_strong` 完成 `hybrid_cascade`；
   - 运行 16 题 `post_fix_judge_revalidation`，补齐 `n_spot_checked = 16` 的裁判漂移验证表。
3. **Step 3（P2 文档落盘与验收标准）**：
   - 验收标准：
     - `ablation_ladder`、`k=3`、`full_100` 与全部 5 张图表中的 `v1` vs `v4-full` **100% 使用同一把冻结尺子**，且 `summary.json` 同时给出 `v1_gold_status` 与 `v1_same_ruler`；
     - `stage5_deployed_judge_policy` 无静默低 κ 降级，`post_fix_judge_revalidation` 有实测一致率；
     - `FQ-014` 等商品级库存题不再因工具演进被误杀，而尺码级库存题（`RP-008..013` 等）依然严格要求 `check_inventory`；
     - `POSTMORTEM.md` 如实呈现 P2 界定的已知局限（`RP-030/032` 危险轨迹、`v2-data` 留白探针消失、Holdout 稀疏正例、银标同源性）与 `v5` 架构级修复设计。
