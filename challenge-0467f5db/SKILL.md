---
name: search-coverage-gap-matrix
description: Deterministic, offline retrieval coverage and gap analysis. Freezes a conflict-aware, de-duplicated reference set as the coverage denominator; matches retrieval results against published exact/fuzzy rules; classifies every miss with concrete query/database/field/window evidence using per-database query scoping and boolean/proximity/negation parsing; simulates supplementary queries whose every claimed new hit is verified against the new query expression; renders a database x time-window x topic-cluster coverage matrix (CSV + real PNG/PDF). Use when a search task must report coverage, misses and supplementary-search gain over a known reference set. No network, no LLM, resources none.
---

# search-coverage-gap-matrix

## 1. 用途与适用条件

判断一次文献检索是否真的找到了关键文献。核心三问：覆盖率的分子分母是否来自可核对的
参考集；每条漏检能否指认到具体查询式/字段/来源/时间窗；补检后遗漏是否真的下降。

适用：案例输入里已经给出**参考集（已知相关文献）**、**检索结果集**、**查询记录**。
不适用：没有参考集、无法定义命中判定、或需要联网数据库/引文索引的题目。

本 Skill 刻意不做的事：不猜文件内容，不补造文献，不把“没检索到”等同于“不相关”，
不把 fuzzy 匹配偷偷算进覆盖率，不宣称任何**前向**引文覆盖或跨库最新性
（输入只提供 retained reference graph，后向才可用）。

## 2. 输入

- `case.json`（平台运行时为 `/input/case.json`，也可 `--case` 指定任意路径）。
- 引擎容错读取：字段可位于顶层，或嵌套在 `input` / `case` / `task` / `data` 之下。
- 使用字段：`case_id`、`research_question`、`search_scope`、`reference_set`、
  `queries`、`retrieved`、`topic_clusters`、`reference_graph`、`output_contract`。
- 缺失的可选字段有确定性回退：无 `topic_clusters` 时由查询词派生；
  无 `output_contract` 时不额外要求字段。字段细节见 `references/output_contract.md`。
- **显式空值与缺失不同**：`"retrieved": []` 是已声明空检索集，覆盖率按 0 计算并归因；
  只有字段整体缺失才记 `status.errors` + `coverage_rate: null`，绝不把缺失当 0。

## 3. 调用方式

```bash
python3 scripts/coverage_analysis.py --case /input/case.json --out /app/output
python3 scripts/selfcheck.py  --result /app/output/result.json --case /input/case.json
```

`--out` 下产出：`result.json`、`coverage_per_reference.csv`、`gap_classification.csv`、
`coverage_matrix.csv`、`coverage_matrix.png`、`coverage_report.pdf`。
只依赖 Python 标准库；PNG/PDF 预览额外需要 matplotlib（缺失时渲染降级为
`artifacts.render_error`，JSON/CSV 仍完整）。

## 4. 输出

单案例一份 `result.json`，含 `case_id` 与 canonical 分区：`status`、`reference_set`、
`retrieved`、`coverage`、`gaps`、`supplementary_search`、`coverage_matrix`、
`evidence`、`uncertainty`。若案例自带 `output_contract`，其每个声明字段都会出现在
`result.json` 里；字段类型按声明自动适配（例如声明为 number 的覆盖率给数值、
声明为 list 的遗漏给 id 列表），映射表在 `scripts/coverage_analysis.py` 的
`CONTRACT_ALIASES` 与 `_adapt_contract_value`。

## 5. 关键方法

匹配规则、覆盖率口径、漏检分类体系、补检与停止规则见：

- `references/matching_rules.md` — 什么算命中，Unicode/DOI/作者归一化与 fuzzy 处置
- `references/gap_taxonomy.md` — 七类漏检及其判定证据（按库独立归因）
- `references/output_contract.md` — 输入/输出字段与合同满足
- `references/usage.md` — 完整调用步骤与最小示例（含示意输出）

## 6. 异常处理与限制

- **空检索集 / 缺检索集**：显式空集 → 覆盖率 0 并逐条归因；字段缺失 → `null` + 明确
  error，两者都不静默。
- **年份类型**：接受 int / 日期字符串；拒绝 bool 与小数年份（视为未知，不崩）。
- **Unicode / 希腊字母 / 短数字词**：NFKD + 去组合符 + 希腊字母转名，
  NFC/NFD 标题等价；`IL-2` 与 `IL-6` 因数字 token 保留而不会混同。
- **DOI 形态**：解码 URL 百分号、去 `doi:`/URL 前缀、保留成对括号、去尾部标点，
  占位值（`N/A`/`None` 等）视为缺失。
- **参考集去重**：同 DOI/PMID 或 标题+作者+年份 的安全重复合并；标识冲突的同名记录
  不合并、记入 `reference_set.identifier_conflicts`；合并时不可用状态优先保留。
- **撤稿 / 无法获取全文**：`record_unusable`，保留在参考集里但不计入命中，且不进入
  可行动补检目标（残余里单列为 `residual_unusable`）。
- **来源未收录 / 时间窗截断 / 标识异常 / 字段限制 / 词变体 / 来源或日志缺失**：
  按固定优先级归因，证据带具体 query/db/field/year；查询按数据库隔离，
  跨库查询不会污染本库归因。
- **查询表达式**：解析 OR / AND / NOT / `-term` / `"phrase"~N` / 通配符；
  证据会标出被否定词排除、邻近约束失败、字段限制等。
- **补检收益是离线上界且逐条验证**：每条 `newly_retrieved` 都用新查询自己的
  表达式/字段/年份窗重新匹配过；无法验证的目标放入 `excluded_targets` 并写原因。
  增益 0 的元数据修复动作（`identifier_anomaly`）只做一次，不重复空转。
  必须真实重跑后才可宣称“遗漏已下降”；`supplementary_search.caveat` 里明说。
- **人工抽检一致性不自动填**：`closed_loop_review.human_agreement` 保持 null。

## 7. 自查

```bash
python3 scripts/selfcheck.py --result /app/output/result.json --case /input/case.json
```

从 `result.json` 重新计数覆盖率分子分母、逐条命中状态、漏检分类、补检增益与矩阵
一致性，校验 PNG/PDF 是真实格式、`case_id` 与输入一致、`output_contract` 字段存在
且类型不违背声明；任何不一致以非零退出码报失败。
