# 漏检分类体系（gap taxonomy）

每条未命中参考项**必须**落到以下一类，并在 `gaps.items[].evidence` 里给出可核对证据
（具体查询式、数据库、字段、年份区间或可用性状态）。判定按表中顺序执行（客观事实
优先）；**归因使用参考项来源库对应的查询**，其他数据库的查询不参与本库判定。

| # | reason | 判定条件 | 证据字段示例 |
|-|-|-|-|
| 1 | `record_unusable` | 参考项标记撤稿 / 无法获取全文（合并重复时状态取并集） | `availability`, `record_id`, `retrieved_but_ineligible` |
| 2 | `source_not_indexed` | 参考项来源库不在本次检索的数据库集合内 | `reference_source`, `queried_databases` |
| 3 | `time_window_truncation` | 参考项年份落在其来源库所有相关查询年份窗之外（支持整数/字符串年份与显式年份列表） | `reference_year`, `query_windows`, `queried_year_range` |
| 4 | `identifier_anomaly` | 缺 DOI 或标识冲突/合并后元数据冲突，无法稳定匹配 | `missing`, `title_key`, `identifier_conflict`, `merged_metadata_conflicts` |
| 5 | `field_limitation` | 标题被查询覆盖（或缺失词在摘要中），且证据词只在未检索字段（如 abstract）；摘要与查询词有真实重叠才触发 | `searched_fields`, `term_only_in`, `abstract_query_term_overlap`, `nearest_query`, `candidate_query_fields` |
| 6 | `term_variant_miss` | 标题存在未被本库查询覆盖的 token，或布尔/否定/邻近约束导致不匹配 | `uncovered_title_terms`, `nearest_query`, `nearest_query_expression`, `excluded_by_negation`, `negated_terms_present`, `proximity_constraint`, `boolean_clause_structure` |
| 7 | `source_or_log_incompleteness` | 某条本库查询按标题（或扩展字段）本应命中却缺席，指向来源响应或日志缺失 | `queries_expected_to_match`, `query_evidence`, `reference_source`, `reference_year` |

## 判定细节

- **查询表达式解析**：空白分隔为 AND（同一子句内），`OR` 分句，`AND` 可显式写；
  `NOT term` / `NOT (a b)` / `-term` 为排除词；`"phrase"~N` 与 `NEAR/N` 为邻近约束；
  `*` 为通配符。所有解析均离线、确定性。
- **字段限制**：只有摘要与查询正词有真实重叠、且标题被查询覆盖或最近查询的缺失词
  能在摘要中找到时才判 `field_limitation`；摘要与查询毫无重叠时不会误报。
- **年份窗**：按参考项自身来源库的相关查询检查，支持 `year_from`/`year_to`、
  `year_range`、显式 `years` 列表；布尔/小数年份不会误判为有效年份。
- **标识冲突**：同名不同 DOI/PMID 的两条参考项各自保留并都进入
  `identifier_conflict` 证据，不会被合并成一条。

## 设计约束

- 不设“未分类/其他”。归不到 1–6 的，就是第 7 类，且必须列出本应命中的 query_id。
- 每类的补检动作不同：`term_variant_miss` 补词表；`field_limitation` 扩字段；
  `time_window_truncation` 扩年份；`source_not_indexed` 加来源；
  `identifier_anomaly` 先修元数据（单靠修复**不新增命中**，边际收益如实记 0）；
  `record_unusable` 不做补检，作为残余遗漏解释保留。
- **补检动作逐条验证**：每条 `newly_retrieved` 必须通过新查询自身的
  表达式/字段/年份窗/数据库校验；未通过的目标进入 `excluded_targets` 并附原因
  （如 `uncovered_terms:...`、`year_outside_new_window`、`database_not_matching`）。
- **全残余集复算与唯一归属**：每个非元数据动作都对当前全部未解决遗漏复核（不仅本类
  目标），同一篇只归首个命中它的动作；`sum(marginal_gain)=|union newly_retrieved|`，
  `residual_missed = 初始遗漏 − newly_retrieved_ids − log_verification_ids`。交换动作
  顺序保持并集/残余/停止理由不变，`newly_retrieved_attribution` 显式记录首次归属。
- **日志核查与净新增分列**：原查询在本库按声明字段/年份/来源已满足却缺席的记录
  归入 `source_or_log_incompleteness` 动作的 `log_verification`；它是日志/响应完整性
  核查，不计入 `newly_retrieved`/`marginal_gain`（也不计入
  `coverage_after_offline_upper_bound`，另见 `coverage_after_log_verification_upper_bound`）。
- **身份待核与不可用不计新增**：`identifier_anomaly`（缺 DOI / 标识冲突待核）以及
  撤稿/无法获取全文的记录即使被某补检表达式意外匹配，也不计入 `newly_retrieved`；
  它们留在 `residual_actionable`/`residual_unusable` 或 `excluded_targets` 中并写明原因。
- **零增益不重复**：同一条零增益动作不会在后续轮次重复；`identifier_anomaly`
  的元数据修复动作只执行一次。重复执行同一条件在第一次已覆盖全残余后不可能新增。
- **残余分层**：`residual_missed` 全部残余（已扣除净新增与日志核查确认）；
  `residual_actionable` 仍可行动的；`residual_unusable` 仅不可用记录（不进入补检目标）；
  `residual_actionable_classes` 列出残余类别；`stop_reason` 说明原因，
  `stop_reason_code` 与 `residual_actionable` 是否为空一一对应并由自查校验。

## 反模式对照（对应题面点名的四种失效）

1. 以结果定义分母 → 分母固定来自 `reference_set`，脚本里无任何“从检索结果反推分母”路径。
2. 把没找到当作不相关 → 未命中记录全部保留并逐条归因。
3. 归因泛泛 → 每个 reason 都带具体 query/db/field/window 证据；跨库查询不串扰。
4. 补检空转 → 每轮补检报 `newly_retrieved` 与 `marginal_gain`，全部新命中经新查询
   表达式复核，增益 0 的重复动作被阻止，并给出停止原因。
