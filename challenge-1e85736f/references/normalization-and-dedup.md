# 归一化与去重键规则（可复用参考）

本文件是 `SKILL.md` 的配套参考，给出稳定去重键的**精确**判定规则。执行时以本文件为准；与 SKILL.md 不一致时以更具体的规则为准。

## 1. DOI 归一化

- 去掉可选的 `https://doi.org/`、`http://dx.doi.org/`、`https://dx.doi.org/` 前缀（大小写不敏感）。
- 整体转小写，去掉结尾的 `.`、`,`、`;`。
- **合法性门**：归一化后必须匹配 `^10\.\d{4,9}/.+`（即 `10.` 目录前缀 + 4–9 位注册机构代码 + 后缀）。
  - 不满足该模式的一律**不是 DOI**（例如 arXiv 编号 `arXiv:2611.00001` 不是 DOI，标题回退键也不是 DOI）。
- 例：`https://doi.org/10.1000/XYZ.1` → `10.1000/xyz.1`；`10.1000/XYZ.1.` → `10.1000/xyz.1`。

## 2. arXiv 归一化

- 匹配 `arXiv:` 前缀（可无）、`YYMM.NNNNN`（4–5 位后缀），可带 `vN` 版本号。
- 规范化成 `arXiv:YYMM.NNNNN`（去掉版本号）。
- 例：`2611.00001v2` → `arXiv:2611.00001`；`arXiv:2611.00001` → `arXiv:2611.00001`。

## 3. 标题归一化（仅作回退键）

- Unicode NFKC，小写化，空白折叠为单空格，去掉所有非 word 字符。
- 例：`"Prior Paper  Beta: A Subtitle!"` → `priorpaperbetaasubtitle`。

## 4. 去重键优先级（每记录只取第一个命中的）

1. 规范化 DOI → `key_type = "doi"`；
2. 否则规范化 arXiv id → `key_type = "arxiv"`；
3. 否则 规范化标题 + 一作（前 50 字符）+ 出版年份 → `key_type = "title-author-year"`，并标注 `key_confidence = "low"`；回退键精确拼接格式为 `<规范化标题>|<一作(前50字符)>|<出版年份>`，年份缺失写空字符串（如 `mysterytitle|unknown|`）；
4. 都没有 → `stable_key = null`，分类 `uncertain`（不得强行造键）。

关键护栏：**绝不把一个标识符类别当成另一类**（不要把 arXiv 当 DOI 劈开，也不要把标题回退键当成 DOI/arXiv）。DOI 与 arXiv 并存时以 DOI 为规范键，但保留 arXiv 作为来源位置与合并证据。

## 5. 合并（跨源去重）

- 仅当满足其一才合并：① 规范键相同；② 显式等价证据（reference-graph 边 `preprint-of`/`published-of`/`version-of`/`is-version-of`/`update-to`）。
- **禁止**按标题模糊相似度合并。
- preprint（arXiv）↔ published（DOI）合并后：以 published DOI 为规范键，`source_locations` 保留两者，`evidence` 记录该合并。

## 6. 窗口与「新」的判定

- 窗口为半开区间 `[start, end)`；时间以 case 声明的时区解释。
- 记录属于当前窗口 ⟺ 其 `index_date`（导入/索引日期）落在 `[start, end)`（或符合 case 声明的 recency 规则）。
- **导入/索引日期字段优先级（用于窗口成员判定）**：取「显式为入库/索引」的字段——Crossref 用 `deposited`（若缺用 `indexed`；二者都缺用 `created`），EuropePMC 用 `firstIndexDate`（若缺用 `inEPMC`），arXiv 用 `updated`（提交侧的 `submitted` 是出版日期不是索引日期）。不要用出版日期 `published`/`published-print`/`issued`/`pubYear` 来判定窗口成员。
- 「出版旧但本窗刚入库」= delayed-index，`delayed_index = true`，与「出版新」分开报告，不得丢弃。

## 7. 分类判定（new / version_update / previously_seen / correction_or_retraction / uncertain）

- `new`：键在当前窗口、且不在 prior 快照。
- `version_update`：键已在 prior **且**存在**显式**更新信号——`is-version-of`/`version-of`/`update-to`/`has-update` 关系边，或 `version`/`revision`/`edition` 字段值与 prior 不同。
- `previously_seen`：键已在 prior **且无显式更新信号**——即使当前标题/元数据与 prior 不同（重入库/改标题/加副标题都不算版本更新）；该元数据差异写进 `evidence`/`uncertainty`，不升格为 version_update。
- `correction_or_retraction`：显式 correction/erratum/retraction 通知，作为**独立记录**（自有键）指向目标键。
- `uncertain`：日期缺失/null、元数据冲突、等价关系无法判定。

> 反例（已实测触发）：prior 里有 `10.1000/prior.2`，当前窗口同 DOI 再入库且标题从 `Prior Paper Beta` 变为 `Prior Paper Beta: A Subtitle`、无任何 version/relation 信号 → 应判 `previously_seen`（元数据变更备注在 evidence），**不是** `version_update`。仅凭「标题变化 + 新 index 日期」判版本更新是错的。

## v5 关系边补充

- Crossref 顶层 `update-to`（列表或对象，元素类型含 retract/correct/erratum/concern/remove/update）映射到对应关系边：撤稿→`retraction-of`、更正/勘误→`correction-of`、关注/expression→`expression-of-concern-for`、移除→`removes`、其余→`update-to`。
- EuropePMC `commentCorrectionList.commentCorrection`（单对象或数组）与 `pubTypeList`（字符串/数组/对象）均归一化；PMID/PMCID 目标经别名表解析到已存在的 DOI/arXiv 稳定键，避免产生幻影别名键。
- 关系类型大小写/连字符归一后匹配（含 `is-retracted-by`、`has-retraction`、`is-corrected-by`、`has-correction`、`is-expression-of-concern-for`、`has-removal` 等别名）。
- v6 起 `reference_graph` 关系边与 `retraction_target` 使用同一解析器（PMID/PMCID/别名 → 已存在的 DOI/arXiv 稳定键），不再输出未解析的裸 PMID 目标。
