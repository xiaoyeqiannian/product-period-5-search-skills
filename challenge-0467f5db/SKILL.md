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
`coverage_matrix.csv`、`identity_conflicts.csv`、`coverage_matrix.png`、
`coverage_report.pdf`。
只依赖 Python 标准库；PNG/PDF 预览额外需要 matplotlib（缺失时渲染降级为
`artifacts.render_error`，JSON/CSV 仍完整）。

## 4. 输出

单案例一份 `result.json`，含 `case_id` 与 canonical 分区：`status`、`reference_set`、
`retrieved`、`coverage`、`gaps`、`supplementary_search`、`coverage_matrix`、
`identity_conflicts`、`evidence`、`uncertainty`。若案例自带 `output_contract`，其每个声明字段都会出现在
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
- **原生 Crossref / EuropePMC / 出版方字段形态**：题目实际案例为 source-bound
  （真实 Crossref/EuropePMC/publisher 响应）。引擎会归一化这些原生字段——Crossref 的
  `title` 取列表首项为字符串、`author` 对象取 `family` 为姓氏、`published-print`/
  `published-online`/`issued` 的 `date-parts` 取年份；EuropePMC 的 `authorString`
  按 `,`/`;` 拆成“姓 名首字母”再取姓、`pubYear` 直接取年份（仅 `authorString`/`author_string`
  按键名触发多作者切分，通用 `authors`/`author` 字符串保留“姓, 名”单作者语义）。
  归一化后与扁平字段
  （`year`/`authors`/`title` 字符串）得到一致的命中与归因：无标识符记录也能靠
  标题+作者+年份严格命中，年份窗/时间截断归因不再因原生字段形态而失去年份。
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
- **查询表达式**：按括号解析 OR / AND / NOT / `-term` / `"phrase"~N` / 通配符
  为布尔 AST，保留分组与局部 NOT 作用域（如 `(A NOT B) OR C` 中独立分支 C 命中
  不算被排除）；短语/邻近只在同一字段内匹配。字段限制归因要求按原分组/否定语义
  扩展字段后确实命中；只有“去掉 NOT 才命中”才标 `excluded_by_negation`。
- **补检净增益按全残余集复算并唯一归属**：每个非元数据补检动作都对当前全部未解决
  遗漏逐条重新验证（不仅是本类目标），每篇最多归属一次（`newly_retrieved_attribution`
  记录首次归属）；`sum(marginal_gain) == total_marginal_gain == |newly_retrieved_ids|`，
  `residual_missed = 初始遗漏 − newly_retrieved_ids − log_verification_ids`。交换动作
  顺序不改变并集、最终残余或停止理由，只可能改变首次归属。原查询本就满足的记录
  单列 `log_verification`（日志/响应核查），**不计入**补检新增强度
  `total_marginal_gain`/`coverage_after_offline_upper_bound`；身份待核
  (`identifier_anomaly`) 与撤稿/不可用记录永不计为新增。每条新命中都用新查询自己的
  表达式/字段/年份窗复核，无法验证者进入 `excluded_targets` 并写原因；条件重复的
  零增益动作不重复执行，元数据修复动作只做一次。停止理由带 `stop_reason_code` 并与
  `residual_actionable` 一致。必须真实重跑后才可宣称“遗漏已下降”；
  `supplementary_search.caveat` 里明说。
- **身份冲突完整导出**：参考集去重冲突与匹配阶段出现的全部标识冲突都进入
  `identity_conflicts.items[]`（参考对/参考-检索对），每个候选保留 DOI/PMID/
  title/year/authors、`source`、`database`、`query_id` 与冲突字段；`identity_conflicts.csv`
  逐候选展开同一清单（无冲突时仅表头）。严格命中旁的冲突候选记入
  `conflicting_candidates_ignored` 且不改变原严格命中；冲突永不计为严格命中或补检新增。
- **人工复核清单完整**：`closed_loop_review.review_queue[]` 覆盖所有身份冲突涉及参考项
  与全部 fuzzy 待裁决参考项（`sample` 仍只是固定每 5 篇抽检），逐项带冲突 id、
  匹配规则、匹配记录与候选记录 id；`human_agreement` 保持 null 不自动填。

## 7. 自查

```bash
python3 scripts/selfcheck.py --result /app/output/result.json --case /input/case.json
```

从 `result.json` 重新计数覆盖率分子分母、逐条命中状态、漏检分类、补检增益与矩阵
一致性，校验身份冲突清单/复核队列/逐篇 JSON/`identity_conflicts.csv` 四处一致、
PNG/PDF 是真实格式、`case_id` 与输入一致、`output_contract` 字段存在
且类型不违背声明；任何不一致以非零退出码报失败。
