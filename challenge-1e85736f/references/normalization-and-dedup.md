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
3. 否则 规范化标题 + 一作（前 50 字符）+ 出版年份 → `key_type = "title-author-year"`，并标注 `key_confidence = "low"`；
4. 都没有 → `stable_key = null`，分类 `uncertain`（不得强行造键）。

关键护栏：**绝不把一个标识符类别当成另一类**（不要把 arXiv 当 DOI 劈开，也不要把标题回退键当成 DOI/arXiv）。DOI 与 arXiv 并存时以 DOI 为规范键，但保留 arXiv 作为来源位置与合并证据。

## 5. 合并（跨源去重）

- 仅当满足其一才合并：① 规范键相同；② 显式等价证据（reference-graph 边 `preprint-of`/`published-of`/`version-of`/`is-version-of`/`update-to`）。
- **禁止**按标题模糊相似度合并。
- preprint（arXiv）↔ published（DOI）合并后：以 published DOI 为规范键，`source_locations` 保留两者，`evidence` 记录该合并。

## 6. 窗口与「新」的判定

- 窗口为半开区间 `[start, end)`；时间以 case 声明的时区解释。
- 记录属于当前窗口 ⟺ 其 `index_date`（导入/索引日期）落在 `[start, end)`（或符合 case 声明的 recency 规则）。
- 「出版旧但本窗刚入库」= delayed-index，`delayed_index = true`，与「出版新」分开报告，不得丢弃。