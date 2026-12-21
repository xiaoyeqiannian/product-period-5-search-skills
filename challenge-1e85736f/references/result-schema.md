# 输出 result.json 结构（可复用参考）

## 顶层键的确定（重要）

- 运行时案例 `/input/case.json` 可能带 `output_contract` 字段。以下形态都要支持：
  - **字符串列表**（如 `["case_id","subscription","results","evidence","status","uncertainty","change_record"]`）：每个元素是一个**顶层字段名**，result.json 必须为每个元素输出一个同名顶层键；
  - **对象**：按其声明的字段名/类型填充；
  - **列表子集或缺失**：仍输出下方完整 fallback 结构（13 个顶层键），确保契约字段齐全且富证据不丢失。
- 若 `output_contract` 缺失，使用下方 fallback 结构。

## fallback 结构（output_contract 缺失或为子集时，v4 共 13 个顶层键）

```json
{
  "case_id": "<从 /input/case.json 原样复制，禁止 runtime-assigned 或占位>",
  "subscription": { "research_question": "...", "query": "...", "timezone": "...", "prior_snapshot_id": "...", "window": { "start": "...", "end": "..." }, "sources": ["prior","crossref","europepmc","arxiv","reference-graph"] },
  "queries": [ { "id": "q1", "query": "...", "window": {"start":"...","end":"..."}, "sources": ["crossref","europepmc","..."] , "purpose": "broad screen over all source records" } ],
  "iterations": [ { "round": 1, "query_id": "q1", "result_count": 11, "count_rule": "raw_source_records", "action": "...", "definition": "..." } ],
  "results": [
    { "stable_key": "...", "key_type": "doi|arxiv|title-author-year", "classification": "new|version_update|correction_or_retraction|previously_seen|uncertain",
      "title": "...", "authors": ["..."], "journal": "...", "published_date": "...", "index_date": "...", "declared_date": "...",
      "delayed_index": true/false, "source_locations": ["crossref","europepmc","arxiv"], "aliases": [],
      "prior_match": null, "prior_snapshot_id": "...", "version": null, "retraction_target": null,
      "title_changed": false, "previous_title": null, "metadata_delta": null, "metadata_changed": false,
      "evidence": "...", "reminder": "case#query#start#end#stable_key#classification" }
  ],
  "excluded": [ { "stable_key": "...", "classification": "out_of_window", "reason": "...", "excluded_reason": "...", "index_date": "...", "window_start": "..." } ],
  "reference_graph": { "edges": [ { "from": "arXiv:...", "to": "10....", "type": "preprint-of|cites|retraction-of|...", "evidence": "..." } ], "sources": ["reference-graph"] },
  "reminders": [ { "reminder_key": "case#query#start#end#stable_key#classification", "stable_key": "...", "classification": "new|version_update|correction_or_retraction", "title": "...", "reason": "...", "source_locations": ["..."], "window": {"start":"...","end":"..."}, "delayed_index": false } ],
  "quality_checks": [ { "check": "window_bounds|dedup|reminder_idempotency|honest_suppression", "rule": "...", "passed": true, "detail": "..." } ],
  "evidence": [ { "stable_key": "...", "query_id": "q1", "query": "...", "prior_snapshot_id": "...", "window": {"start":"...","end":"..."}, "classification": "...", "decision": "...", "reason": "...", "evidence": "...", "source_locations": ["..."], "in_prior": false, "prior_match": null, "delayed_index": false } ],
  "screening": { "method": "...", "query_terms": ["..."], "ranking_basis": "...", "candidates": [{"rank": 1, "stable_key": "...", "classification": "...", "query_terms_matched": ["..."], "included": true}], "omissions": {"out_of_window": [], "uncertain": [], "not_covered": "...", "source_errors": []} },
  "retry_plan": [{"source": "crossref", "kind": "rate_limit|timeout|auth|server_error|source_error|read_or_parse_error", "retryable": true, "attempts": [...], "action": "...", "http_status": 429, "retry_after": 30}],
  "status": { "state": "ok|partial|empty_window|error|non_replayable", "warnings": ["..."], "errors": ["..."], "counts": {"new":N,"version_update":N,"correction_or_retraction":N,"previously_seen":N,"uncertain":N,"out_of_window":N}, "source_formats": {"crossref": "loaded"}, "source_errors": [{"source": "...", "kind": "...", "http_status": 429, "retryable": true, "retry_after": 30, "message": "..."}], "retry_plan": [...], "unrecognized_sources": [] },
  "uncertainty": [ { "stable_key": "...", "record": "...", "issue": "...", "handling": "..." } ],
  "change_record": { "prior_snapshot_id": "...", "prior_watermark": "...", "current_snapshot_ids": ["crossref","europepmc","arxiv","reference-graph"], "current_sources": ["..."], "reference_graph_sources": ["reference-graph"], "workflow_sources": ["workflows/queries.json"], "counts": {"new":N,"version_update":N,"correction_or_retraction":N,"previously_seen":N,"uncertain":N,"out_of_window":N}, "dedup_actions": ["..."], "merge_notes": ["..."], "reminder_keys": ["case#query#start#end#stable_key#classification"], "rerun_note": "replayable|non_replayable（原因）" }
}
```

## 字段口径备注（与本工作包其他文件保持一致）

- `subscription.research_question`（不是 `question`）；`subscription.sources` 用源名字符串数组；加 `prior_snapshot_id` 便于回放。
- `change_record.current_snapshot_ids` 是**复数**源标识数组（对比 SKILL.md 示例里的单数 `current_snapshot_id`，以本文件复数形式为准）。
- `change_record.reminder_keys` 是**平铺的字符串数组**（每个元素是一条由 `#` 拼接的提醒键字符串），与 `references/reminder-rules.md` 保持一致，不是嵌套数组。
- `results` 只放窗内实体（含 `new` / `version_update` / `correction_or_retraction` / `previously_seen` / `uncertain`），每实体一行；`out_of_window` 实体放入 `excluded` 并保留 `reason`，不混入 `results`。
- `queries` / `iterations` 记录实际执行的查询计划与逐轮计数口径（原始记录数 → 窗内唯一实体数）；`reference_graph` 保留图谱边与显式关系边；`reminders` 只含已发提醒对象，其 `reminder_key` 与 `change_record.reminder_keys` 一致；`quality_checks` 至少包含 `window_bounds`、`dedup`、`reminder_idempotency`、`honest_suppression` 四项自检。
- `status.state` 在存在不确定记录、抑制项或源加载告警时为 `partial`，但 `status.errors` 为空；若输入缺失导致无法完整运行，`status.errors` 写明错误且仍尽早落盘结果。

## v5 字段备注

- `screening`：透明筛选/排序依据与遗漏说明（`results[].screening` + 顶层 `screening`）；查询词重叠只作记录证据，**不得**据此剔除记录或宣称科学相关性结论。
- `status.source_errors` / `status.retry_plan`（顶层同含 `retry_plan`）：来源返回限流/超时/鉴权/服务端错误载荷、解析失败或无法识别包装结构时逐源记录，`retryable` 给出是否可重试；部分结果照常落盘并写入 `uncertainty`。
- `output_contract` 字段名按归一化匹配，支持常见同义/中文名（如 `排序筛选依据` → `screening`），匹配到已有派生值的键直接复用该值（v6 起最终契约循环实际调用该派生逻辑；只有确实无法派生的键才是 `null` + `status.warnings`）。

## 诚实性要求

- 空窗口/零新增：保留完整结构，`results: []`，`status.state = "empty_window"`（或匹配状态）。
- 读取/权限/解析错误：写入 `status.errors` 与 `uncertainty`，写清「已完成/未完成」。
- 不补造 DOI、期刊、日期、版本、状态或全文；不把提醒内容当科学结论。
- `result.json` 一旦可读就尽早落盘（预算 900s），随后逐步完善。