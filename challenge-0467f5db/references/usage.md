# 完整调用步骤与最小示例

## 运行步骤

1. 确认输入：平台运行时为 `/input/case.json`；本地复现可用任意同结构文件。
2. 跑引擎（在 `/app/work` 下，产物落 `/app/output`）：

   ```bash
   python3 scripts/coverage_analysis.py --case /input/case.json --out /app/output
   ```

   终端会打印一行摘要：`wrote .../result.json | coverage=<r> (<strict>/<denom>) | gaps={...} | fuzzy=<n>`。
3. 跑独立自查：

   ```bash
   python3 scripts/selfcheck.py --result /app/output/result.json --case /input/case.json
   ```

   退出码 0 = 所有断言通过；非 0 = 有字段缺失、类型不符或数字对不上，必须先修。
4. 人工看四处：`gaps.items[].evidence` 是否指到了具体查询/库/字段/年份；
   `supplementary_search.rounds[].newly_retrieved` 是否都在 `verified_new_hits` 里
   （未通过的看 `excluded_targets[].reasons`）；
   `newly_retrieved_attribution` 是否每篇只归属一次、`log_verification_ids` 是否与净新增
   分列且未计入 `total_marginal_gain`；
   `supplementary_search.residual_actionable` 与 `residual_unusable` 是否分开，
   `stop_reason_code` 是否与 `residual_actionable` 一致。
   可选 `--supplementary-order reverse` 只用于顺序敏感性自测（默认 forward），
   forward/reverse 的并集、残余与停止理由应一致。

## 最小示例（**示意输出，示例，不是正式案例结果**）

输入：`examples/fixture_case.json`（`LOCAL-FIXTURE-COVERAGE-001`，保留 DOI 前缀
`10.0000/fixture.*`，仅用于自测代码路径，不是官方案例、不是白板、不是答案）。

```bash
python3 scripts/coverage_analysis.py --case examples/fixture_case.json --out run/output
python3 scripts/selfcheck.py --result run/output/result.json --case examples/fixture_case.json
```

示意结果（本仓库实测，示例）：

- 覆盖率 `0.4167`（strict 5 / 分母 12），fuzzy 1（待裁决，未计入分子）。
- 漏检分类：`term_variant_miss` 1、`field_limitation` 1、`time_window_truncation` 1、
  `source_not_indexed` 1、`identifier_anomaly` 1、`record_unusable` 1。
- 补检：4 条新增命中（词变体/字段/时间窗/来源各 1），每条都通过新查询表达式校验；
  `identifier_anomaly` 元数据修复动作只做一次、增益 0；残余遗漏 2 条
  （`residual_actionable=["R10"]`、`residual_unusable=["R11"]`）；
  离线上界覆盖率 `0.75`；停止原因 = 剩余可行动遗漏无离线正增益解，
  且不可用记录不进入检索补救。
- 身份冲突：夹具无冲突，`identity_conflicts.count=0`，`identity_conflicts.csv`
  仅表头；`closed_loop_review.review_queue` 仅列出 fuzzy 参考项 R05。
- 预览：真实 PNG（数据库×主题簇热力图）与 2 页 PDF；CSV 四份（新增
  `identity_conflicts.csv`）。
- 自查：14 项断言全部通过，`SELFCHECK PASS`。
- 同输入同目录重跑 `result.json` 完全一致（确定性）。

## 失败处理

- 缺 `matplotlib`：JSON/CSV 正常，`artifacts.render_error` 记录原因，不视为运行失败。
- `case.json` 缺 `reference_set`：分母为 0，覆盖率记 `null`（不填 0），
  `status.not_completed` 说明缺什么。
- `reference_set` 显式为 `[]`：覆盖率为 `null`（无可测分母）、`status.errors` 说明
  空参考集；矩阵渲染为占位 PNG/PDF，不崩溃。
- 显式 `retrieved: []`：覆盖率 `0.0` 并逐条归因，不等同于缺失。
- 缺 `retrieved` 字段：`coverage.computable=false`、`coverage_rate=null`，
  `status.errors` 明确指出“不能从缺失的检索集计算覆盖率”。
- 字段名与本文不同：引擎按别名与容错读取匹配；仍读不到时在 `status.errors` 明写。
- `output_contract` 声明了未见过的键：按声明类型给类型正确的占位并在
  `contract_check.unmapped_keys` 标出，`selfcheck` 仍会检查键存在与类型。
