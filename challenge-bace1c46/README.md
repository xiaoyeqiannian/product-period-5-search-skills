# evidence-anchored-literature-quality

围绕"文献研究质量评价"的 Skill：在组织方提供的 source-bound 记录束上完成检索、筛选、排序，
并产出"维度—判断—证据—等级"的可复核质量评价表（不声称 live 全网覆盖或全球最新）。

## 用法

- 装载：评测环境把 `SKILL.md` 装到 `/skills/weekly-skill` 后运行 DeepSeek Harness。
- 输入：`/input/case.json` + 组织方保留的 Crossref/EuropePMC/publisher 响应、引用图、增量导入
  状态与文献文件；实际读取文件，不凭标签臆测正文。
- 输出：`/app/output/result.json`，保留 `output_contract` 全部字段与 case_id，含诚实的状态
  （completed/partial/failed）、sources、uncertainty 与 change_log。

## 关键方法

- retrieval-to-appraisal quality gate：相关性与质量分治，含确定性去重与来源优先级。
- design-stratified bias domains：先判设计，再选偏倚领域。
- 证据锚定 + 引文极性门：判断逐条回到最小原文片段，方向和文本一致。
- 弃权与不确定性机械传播：不可评/沉默即 insufficient_evidence，`unresolved_rows` 可重算。
- 独立盲复核 + 字段级一致性闸门；失败态契约；统计分母对账；已知条目召回探针。

## 适用条件与限制

- 只处理给定记录，不声称 live 覆盖、全球最新、补造全文/引用/状态。
- 全文不可得/仅摘要/图表不可解析/语言或预印本状态特殊时，按失败态契约记录并降级，
  关键领域缺失则总体 `inconclusive`。
- 不替代同行评审、事实核验或临床/政策决策。

## 失败处理与自查

- 检索/解析失败进入 `audit_trail.failures`（failure_id/kind/stage/effect_on_result）。
- 机器自查：`python3 scripts/failure_contract_check.py result.json`。
- 复核查验：`evidence-record-template.json` 是证据行模板，第二评估人按同 schema 录入比对。