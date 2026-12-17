# 检索覆盖率与遗漏分析 Skill — 提交说明

本文件说明本次提交解决的问题、作品用法与相对基线的增益。作品本体为 `SKILL.md`
（`name: search-coverage-gap-matrix`，v0.2.0）及其文本资源（`references/`、`scripts/`、
`examples/`、`tests/`）。全部为离线确定性 Python 标准库实现，无网络、无 LLM。

## 好任务

文献检索的难点不只是“搜到很多”，而是说清楚**已知相关文献有没有被真正覆盖**。研究者
需要知道覆盖率的分母是否来自可核对的参考集、每条遗漏落在哪一次查询/哪个数据库/哪个
字段/哪段时间窗、补充检索是否真的带来新增命中。题目点名的四种失效——以结果定义分母、
把没找到当作不相关、归因泛泛、补检空转——都会让覆盖率报告看似完整却无法复核。

本 Skill 把“算覆盖—列漏检—做补检—留证据”做成可独立复算的闭环：分母冻结自输入参考集，
每条未命中文献保留并归因，补检声称的新增命中逐条用新查询自身校验，残余遗漏显式分层。
它不替代数据库接入、全文阅读或系统综述正式纳排，也不宣称任何前向引文覆盖或跨库最新性。

## 好作品

装载于 `/skills/weekly-skill` 后读取 `/input/case.json`，产出遵守 `output_contract` 与
`case_id` 的 `/app/output/result.json`，并附 3 份 CSV、真实 PNG 热力图与 PDF 报告。

调用方式：

```bash
python3 scripts/coverage_analysis.py --case /input/case.json --out /app/output
python3 scripts/selfcheck.py --result /app/output/result.json --case /input/case.json
```

关键流程与 v0.2.0 改进（均针对可复现的基线缺陷，附回归测试）：

1. **参考集冻结与冲突感知去重**：按 DOI/PMID 与标题+作者+年份安全合并重复；
   同名但标识冲突的记录不合并、保留并记入 `identifier_conflicts`；合并时不可用状态取并集；
   撤稿/无全文记录保留在分母但永不计入分子。显式空检索集按 0 覆盖率归因，字段缺失则
   覆盖率记 `null` 并写明确 error，不把缺失静默当 0。
2. **稳健归一化与命中规则**：年份接受 int/日期字符串并拒绝 bool/小数；Unicode NFKD、
   NFC/NFD 等价、希腊字母转名、保留数字 token（IL-2 与 IL-6 不混同）；DOI 百分号解码、
   保留成对括号、剥离包裹符与占位值；命中按“标识符精确 → 标题+作者+年份 → 模糊”判定，
   fuzzy 单列待人工裁决、绝不计入分子。
3. **按数据库隔离的漏检归因**：七类固定优先级（不可用/来源未收录/时间窗/标识异常/
   字段限制/词变体/来源或日志缺失），只使用参考项来源库对应的查询，跨库查询不污染归因；
   解析 OR/AND/NOT/`-term`/邻近 `~N`/通配符，证据落到具体 query/db/field/year。
4. **逐条验证的补充检索**：每轮新查询带表达式、字段、数据库、年份窗；每个
   `newly_retrieved` 都必须通过新查询自身的重新匹配，未通过者进入 `excluded_targets`
   并写原因；增益为 0 的元数据修复动作只做一次，残余分为
   `residual_actionable` 与 `residual_unusable`，并给出停止原因和离线上界警示。
5. **合同满足与机器自查**：`output_contract` 键按别名映射且按声明类型适配
   （number/list/string）；`selfcheck.py` 复算覆盖率、分类计数、补检增益/残余、矩阵、
   真实 PNG/PDF 签名、case_id 一致性与合同字段类型，任一不符非零退出。

最小示例见 `examples/fixture_case.json`（本地自测夹具 `LOCAL-FIXTURE-COVERAGE-001`，
非官方案例、非预置答案），说明与示意输出见 `references/usage.md`。回归测试
`tests/regression_probes.py` 覆盖 51 项断言（年份/Unicode/DOI/空集与缺失/去重冲突/
跨库隔离/否定与邻近/字段限制/标识歧义确定性/空参考集渲染/夹具重跑确定性等）。

## 好效果

相对继承基线的实际改动与本地可验证结果：

- 继承基线 `93512`（平台已有记录分数 72.3333，来自 `work-5b4935f9ce`）在本目录对应
  `baseline/source/`；本次 v0.2.0 在其上按上述缺陷逐项修复，未提交预制答案，也未重复
  提交旧候选。
- 夹具实测：strict 5/12 = 0.4167、fuzzy 1 单列、六类漏检各 1；补检 4 条新增命中全部
  经新查询表达式校验，`identifier_anomaly` 动作增益 0 且仅一次；残余可行动 `R10` 与
  不可用 `R11` 分离；离线上界 0.75；`selfcheck.py` 12 项断言全部通过；同输入同目录重跑
  `result.json` 完全一致。
- 51 项回归断言全部通过，其中针对基线曾出现的崩溃/误判（混合年份类型、NFC/NFD、
  IL-2/IL-6、DOI 形态、空检索、缺失检索、标识冲突、跨库污染、否定/邻近、空参考集渲染、
  case_id 内外层、合同类型）逐一验证。
- 本 Skill 为离线确定性计算，重复运行与规模变化下结果一致，异常输入显式落入
  `status.errors/not_completed` 或 `uncertainty`；不使用网络或模型推理，成本稳定。

**分数口径说明**：本次候选尚未在平台固定 3 个案例上获得新的官方分数，本文只报告
冻结基线的既有记录分数与本地夹具/回归结果，不虚构任何官方评测分、白板或基准分。
