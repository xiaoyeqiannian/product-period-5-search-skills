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
`supplementary_search`、`coverage_matrix`、`closed_loop_review`、`evidence`、
`uncertainty`、`artifacts`、`contract_check`。

关键子字段：

- `coverage.denominator / eligible_denominator / strict_hits / fuzzy_hits /
  missed_count / unusable_count / computable / coverage_rate /
  coverage_rate_usable_only / miss_rate / per_reference[] / gap_taxonomy_counts`
  （`computable=false` 时 `coverage_rate` 为 `null`，不填 0）
- `reference_set = {frozen_count, items[], duplicates_merged[], unusable_ids[],
  identifier_conflicts[], input_key}`
- `gaps.items[] = {reference_id, reason, evidence}`
- `supplementary_search.rounds[] = {round, trigger_gap_class, affected_misses[]
  , new_query, newly_retrieved[], marginal_gain, cumulative_missed_remaining[],
  verified_new_hits[], excluded_targets[], requires_live_confirmation, note}`
  + `total_marginal_gain` / `coverage_before` / `coverage_after_offline_upper_bound`
  / `coverage_after_usable_upper_bound` / `newly_retrieved_ids` / `residual_missed`
  / `residual_actionable` / `residual_unusable` / `stop_reason` / `caveat`
- `coverage_matrix = {axes{databases,year_buckets,topic_clusters}, cells[],
  empty_cells_expected_nonzero[], definition}`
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
