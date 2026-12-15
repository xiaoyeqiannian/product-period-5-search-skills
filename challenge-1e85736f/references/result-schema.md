# 输出 result.json 结构（可复用参考）

## 顶层键的确定（重要）

- 运行时案例 `/input/case.json` 可能带 `output_contract` 字段。它的两种形态都要支持：
  - **字符串列表**（如 `["case_id","subscription","results","evidence","status","uncertainty","change_record"]`）：每个元素是一个**顶层字段名**，result.json 必须为每个元素输出一个同名顶层键；
  - **对象**：按其声明的字段名/类型填充。
- 若 `output_contract` 缺失，使用下方 fallback 结构。

## fallback 结构（output_contract 缺失时）

```json
{
  "case_id": "<从 /input/case.json 原样复制，禁止 runtime-assigned 或占位>",
  "subscription": { "research_question": "...", "query": "...", "timezone": "...", "prior_snapshot_id": "...", "window": { "start": "...", "end": "..." }, "sources": ["prior","crossref","europepmc","arxiv","reference-graph"] },
  "results": [
    { "stable_key": "...", "key_type": "doi|arxiv|title-author-year", "classification": "new|version_update|correction_or_retraction|previously_seen|uncertain",
      "title": "...", "declared_date": "...", "publication_date": "...", "delayed_index": true/false,
      "source_locations": ["crossref","europepmc","arxiv"], "evidence": "...", "retraction_target": "...", "reminder": "..." }
  ],
  "evidence": [ { "query": "...", "prior_snapshot_id": "...", "window": {"start":"...","end":"..."}, "decision": "...", "stable_key": "...", "source_locations": ["..."] } ],
  "status": { "state": "ok|partial|empty_window|error|non_replayable", "warnings": ["..."], "errors": ["..."] },
  "uncertainty": [ { "record": "...", "issue": "...", "handling": "..." } ],
  "change_record": { "prior_snapshot_id": "...", "current_snapshot_ids": ["crossref.json","europepmc.json","arxiv.json","reference-graph.json"], "counts": {"new":N,"version_update":N,"correction_or_retraction":N,"previously_seen":N,"uncertain":N}, "dedup_actions": ["..."], "reminder_keys": ["dryrun-case-001#query#start#end#stable_key#classification"], "rerun_note": "replayable|non_replayable（原因）" }
}
```

## 字段口径备注（与本工作包其他文件保持一致）

- `subscription.research_question`（不是 `question`）；`subscription.sources` 用源名字符串数组；加 `prior_snapshot_id` 便于回放。
- `change_record.current_snapshot_ids` 是**复数**源标识数组（对比 SKILL.md 示例里的单数 `current_snapshot_id`，以本文件复数形式为准）。
- `change_record.reminder_keys` 是**平铺的字符串数组**（每个元素是一条由 `#` 拼接的提醒键字符串），与 `references/reminder-rules.md` 保持一致，不是嵌套数组。

## 诚实性要求

- 空窗口/零新增：保留完整结构，`results: []`，`status.state = "empty_window"`（或匹配状态）。
- 读取/权限/解析错误：写入 `status.errors` 与 `uncertainty`，写清「已完成/未完成」。
- 不补造 DOI、期刊、日期、版本、状态或全文；不把提醒内容当科学结论。
- `result.json` 一旦可读就尽早落盘（预算 900s），随后逐步完善。