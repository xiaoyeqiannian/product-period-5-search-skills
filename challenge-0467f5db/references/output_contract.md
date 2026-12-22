# 输入/输出字段与 output_contract 满足

## 输入 `case.json`（容错：顶层或 `input`/`case`/`task`/`data` 之下）

| 字段 | 必需 | 说明 |
|-|-|-|
| `case_id` | 是 | 案例标识；不得为 `EXAMPLE-*` 或占位符 |
| `reference_set[]` | 是 | 已知相关文献（分母）。每项：`id`/`doi`/`pmid`/`title`/`authors`/`year`/`source`/`availability`/`abstract`(可选) |
| `retrieved[]` | 是 | 检索结果。每项：`record_id`/`database`/`query_id`/`doi`/`pmid`/`title`/`authors`/`year`。显式 `[]` 表示空检索集（覆盖率 0 并归因）；字段整体缺失才记 `null` + error |
| `queries[]` | 是 | `query_id`/`database`/`expression`/`fields`/`year_from`/`year_to`/`years`(可选) |
| `topic_clusters` | 否 | `{簇名: [词]}`；缺失时由查询词确定性派生 |
| `reference_graph` | 否 | `{记录id: [被引id]}`，仅用于标注后向可用性；**不**产生前向覆盖声明 |
| `output_contract` | 否 | 平台声明的输出字段字典，见下 |
| `research_question` / `search_scope` | 否 | 原样回填，便于复核 |

字段别名容错：如 `candidates`/`records`/`search_results` 可作 `retrieved`，
`known_set`/`included_set` 可作 `reference_set`；若同一字段显式存在空列表 `[]`，
优先按“已声明空集”处理，不会回退到其他别名。

## 输出 `result.json` canonical 分区

`case_id`、`skill`、`generated_at`、`matching_rules_version`、`research_question`、
`search_scope`、`reference_set`、`status`、`retrieved`、`coverage`、`gaps`、
`supplementary_search`、`coverage_matrix`、`identity_conflicts`、
`closed_loop_review`、`evidence`、`uncertainty`、`artifacts`、`contract_check`。

关键子字段：

- `coverage.denominator / eligible_denominator / strict_hits / fuzzy_hits /
  missed_count / unusable_count / computable / coverage_rate /
  coverage_rate_usable_only / miss_rate / per_reference[] / gap_taxonomy_counts`
  （`computable=false` 时 `coverage_rate` 为 `null`，不填 0）
- `reference_set = {frozen_count, items[], duplicates_merged[], unusable_ids[],
  identifier_conflicts[], input_key}`
- `gaps.items[] = {reference_id, reason, evidence}`
- `supplementary_search.rounds[] = {round, trigger_gap_class, affected_misses[],
  new_query, newly_retrieved[], marginal_gain, log_verification[],
  log_verification_ids[], cumulative_missed_remaining[], verified_new_hits[],
  excluded_targets[], requires_live_confirmation, note}`
  - 非元数据动作的 `affected_misses` 是该步开始时全部未解决残余（可含待核/不可用
    且会在 `excluded_targets` 写明不计新增原因）；`newly_retrieved ∪ excluded_targets
    ∪ log_verification_ids = affected_misses`。
  - `newly_retrieved` 只含新查询净新增且首次归属本篇的文献；`marginal_gain =
    len(newly_retrieved)`；原查询已满足者只进 `log_verification`（`marginal_gain` 为 0）。
  + `total_marginal_gain`（= `sum(marginal_gain)` = `|newly_retrieved_ids|`）/
  `newly_retrieved_attribution{ref_id:{round,query_id,trigger_gap_class}}` /
  `log_verification[]` / `log_verification_ids[]` / `coverage_before` /
  `coverage_after_offline_upper_bound`（仅净新增，不含日志核查） /
  `coverage_after_usable_upper_bound` / `coverage_after_log_verification_upper_bound` /
  `newly_retrieved_ids` / `residual_missed` / `residual_actionable` /
  `residual_unusable` / `residual_actionable_classes` / `stop_reason` /
  `stop_reason_code`（`no_actionable_residual` 或 `actionable_residual_unresolved`） /
  `supplementary_order` / `caveat`
  - 不变式：`residual_missed = 初始遗漏 − newly_retrieved_ids − log_verification_ids`，
    `residual_actionable = residual_missed − residual_unusable`。
- `coverage_matrix = {axes{databases,year_buckets,topic_clusters}, cells[],
  empty_cells_expected_nonzero[], definition}`
- `identity_conflicts = {schema_version, complete, count, items[],
  reference_conflict_ids{}, definition}`：`items[]` 含 `conflict_id`（`IC-001…`）、
  `kind`（`reference_pair` / `reference_vs_retrieved`）、`contexts[]`、`reference_ids[]`、
  `conflict_fields[{field,values}]`、`candidates[]`（`side`=`reference`/`retrieved`、
  `record_id`、`doi`、`pmid`、`title`、`year`、`authors`、`source`、`database`、
  `query_id`、`conflict`，参考侧另含 `retrieval_links[]`）、`strict_hit_preserved`、
  `strict_match_record_id`、`reference_statuses[]`、`requires_human_adjudication=true`、
  `coverage_effect="none"`。`reference_conflict_ids` 把参考 id 映射到冲突 id 列表。
- `closed_loop_review = {sample_size, sample[], review_queue[], review_queue_size,
  human_agreement, note}`：`sample` 是固定每 5 篇抽检；`review_queue[]` 是完整
  人工复核队列，覆盖所有冲突参考项与 fuzzy 待裁决参考项，每项含 `reference_id`、
  `reference_status`、`in_coverage_reference_set`、`review_reasons[]`、
  `identity_conflict_ids[]`、`match_rule`、`matched_record_id`、
  `candidate_record_ids[]`、`requires_human_adjudication=true`；
  `human_agreement` 保持 null。
- `artifacts` 额外含 `identity_conflicts_csv`（逐候选展开，列为 `conflict_id, kind,
  contexts, reference_ids, candidate_side, record_id, database, query_id, doi, pmid,
  title, year, authors, source, conflict_fields, strict_hit_preserved,
  strict_match_record_id, requires_human_adjudication`；无冲突时仅表头）。
- `status = {completed[], not_completed[], errors[], warnings[]}`
- `evidence.queries[]` 记录查询清单，`evidence.reference_graph` 含 `adjacency`
  与 `edge_list`；`evidence.input_keys_detected` 记录命中的输入字段名
- `uncertainty[]`：显式不确定性，不藏限制

## output_contract 满足

`coverage_analysis.py` 读取案例自带的 `output_contract`，对每个声明键：

1. 已在 canonical 分区中 → 原样保留（canonical 分区结构稳定）；
2. 未在 → 按 `CONTRACT_ALIASES` 别名表映射到最接近的 canonical 分区，并按声明
   类型自动适配：声明为 list 时给列表（如遗漏 id 列表 / 查询列表 / 记录列表），
   声明为 number 时给数值（如 `coverage_rate`、遗漏数、增益），声明为 string 时
   给摘要字符串；
3. 仍无法映射 → 按声明类型写类型正确的占位（`list`→`[]`、`number`→`0`、
   `string`→`""`，其余为带 `declared_in_output_contract` 说明的对象），
   **绝不静默丢失，也不给错的类型**。

`contract_check.mapping` 记录每个声明键的处置方式，`unmapped_keys` 列出占位键；
`selfcheck.py` 会断言每个声明键都真实存在于最终 `result.json`，并按声明描述检查
类型（当覆盖率不可计算时，数值字段允许为 `null`）。
