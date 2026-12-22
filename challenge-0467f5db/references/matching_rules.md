# 命中判定规则（matching-rules-2026-12-17）

命中判定必须可被第三方独立复算，因此规则固定、版本化、可打印。

## 归一化

- **DOI**：URL 百分号解码（如 `%2F` → `/`）→ 去 `https://doi.org/` /
  `http://dx.doi.org/` / `doi:` 前缀 → 转小写 → 保留成对括号（如
  `10.1000/foo(bar)`）→ 去尾部 `.` `,` `;` 与不配对的 `)` → 去 `?`/`#` 之后。
  占位值（空、`N/A`、`None`、`unknown`、`missing` 等）视为无 DOI；必须匹配
  `10.<digits>/...` 才有效，包裹符/前缀如 `(10.1000/foo)` 会先被剥离。
- **PMID**：去 `pmid:`/`pmc:` 前缀与空白，纯数字才有效，占位值视为缺失。
- **标题**：NFKD 分解并去组合符（NFC/NFD 等价）；HTML 实体/标签清洗；
  希腊字母 α/β/… 映射为 `alpha`/`beta`/…；转小写；非字母数字转空格；去停用词；
  长度 ≤2 且不含数字的 token 去掉，**保留数字 token**（`IL-2` 与 `IL-6` 不混同）。
- **年份**：接受整数、整值浮点、`YYYY`/`YYYY-MM-DD` 等日期字符串；
  布尔值与小数年份被拒绝并视为未知（不崩溃、不当作 1）。
- **作者姓氏**：支持 `Smith J` / `J. Smith` / `Smith, John` 三种写法；
  参考项与检索项作者集合有交集才视为作者相容（任一方缺失作者时不阻塞）。

## 三级判定

| 判定 | 条件 | 是否计入 coverage_rate |
|-|-|-|
| `strict_hit` | 归一化 DOI 相等或归一化 PMID 相等（且无标识冲突）；或标题 token 完全相等 + 年份相容 + 作者相容（且无标识冲突）；或 DOI/PMID 之一缺失但标题+作者+年份相等 | 计入分子 |
| `fuzzy_hit_needs_adjudication` | 同一年份且标题 token Jaccard ≥ 0.80（另要求顺序 bigram ≥ 0.25，防止词序颠倒误并；标识冲突的同名记录也进此列待裁决） | **不计入**，单列待人工裁决 |
| `missed` | 以上都不满足 | 计入遗漏 |

同一标识下命中多个不同标题的候选时，按 `(标题Jaccard, 顺序bigram, record_id)`
确定性取最佳，并在 `match.ambiguous_same_key_candidates` 记录其余候选；
检索记录顺序不影响结果。

## 为什么 fuzzy 不进分子

标题近似匹配可能把不同论文判成同一篇。把它计入覆盖率会系统性高估覆盖率，正是题目
点名的失效方式之一。因此 fuzzy 只报告：`coverage.fuzzy_hits` 与逐条
`status=fuzzy_hit_needs_adjudication`，并要求人工裁决后才可晋升。

## 覆盖率口径

```
coverage_rate            = strict_hits / denominator
coverage_rate_usable_only= strict_hits / |参考集中非 unusable 记录|
denominator              = 冻结去重后的参考集大小（绝不来自检索结果）
```

分母有两个显式口径：全参考集，以及剔除 `record_unusable`（撤稿/无法获取全文）后的
可用集。两个数都报，避免“用分母选择美化覆盖率”。`record_unusable` 保留在分母中
但绝不计入分子。

## 去重键与冲突

安全重复（同 DOI/PMID，或 标题+作者+年份 相容，或同一标识一方缺 DOI/PMID）会合并，
后到记录记入 `reference_set.duplicates_merged`，不计入分母；合并时 `unusable`
状态取并集（不可用记录被合并后仍不可用）。

若两条记录**标识不同但标题+作者+年份相同**（如 DOI 冲突），则不合并：
两条例入 `reference_set.identifier_conflicts` 并各自保留在分母中；后续命中判定
若遇标识冲突，返回 `fuzzy_hit_needs_adjudication`（附 `conflict_candidates`），
绝不静默按先来后到吞掉一条。全部冲突候选（含参考集去重对与匹配阶段出现的候选）
完整导出到 `identity_conflicts.items[]` 与 `identity_conflicts.csv`，每个候选保留
`database`/`query_id`/`source` 与全部标识符，参考侧候选带 `retrieval_links`；
若同一参考项在严格命中之外还存在冲突候选，严格命中保持原状态，冲突候选记入
`conflicting_candidates_ignored`，且冲突不计为严格命中或补检新增；所有冲突参考项
与 fuzzy 参考项都进入 `closed_loop_review.review_queue`（完整队列），`sample`
仍只是固定每 5 篇抽检。

## 查询表达式与遗漏归因

- **布尔 AST**：查询表达式按括号、`OR`、`AND`/隐式 AND、`NOT`（含 `-term`）解析为
  AST，优先级 `NOT` > `AND` > `OR`；`NOT` 只作用于紧随其后的项或括号组。
  例如 `(biomarker NOT animal) OR pulmonary` 中 `NOT animal` 仅约束左分支，
  独立分支 `pulmonary` 命中时不得判为被否定排除。
- **短语与邻近**：引号短语与 `"phrase"~N`、`NEAR/N` 保留词序和最大间隔，
  且只在同一字段内匹配（不跨题名/摘要边界）；普通 AND 词项可跨字段。
- **字段限制归因**：只有把原查询按原分组/否定语义扩展字段（题名 → 题名+摘要）
  后确实命中，才归为 `field_limitation`；扩展后仍不命中归为 `term_variant_miss`。
- **否定归因**：仅当去掉 NOT 约束后正向条件成立（即“去掉 NOT 才命中”）才标
  `excluded_by_negation=true`；正向条件本就不成立不算排除，独立 OR 分支已命中
  也不算排除。
- **补检验证**：字段扩展补检式保留原查询分组与 NOT 语义，逐篇用新查询表达式
  重新匹配后才计入 `newly_retrieved`/`marginal_gain`。每个非元数据补检动作都对
  当前全部残余逐篇复核，首次命中唯一归属；原查询已满足者单列 `log_verification`，
  身份待核/撤稿不可用不计新增。

## 检索键索引

检索集按以下键建立 `key -> [records]` 索引：`doi:`、`pmid:`、
`tay:<title>|<first_author_surname>|<year>`、`tay:<title>||<year>`、`title:<title>`。
参考项按 DOI/PMID 精确键 → 标题+作者+年份 → 标题模糊 的顺序匹配，
每个键下的候选全部参与，不存在“后到覆盖先到”的顺序依赖。
