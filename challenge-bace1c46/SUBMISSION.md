# 文献研究质量评价 Skill — 提交说明

本文件说明本次提交解决的问题、作品用法与相对基础 Agent 的增益。作品本体为 `SKILL.md`
（`name: evidence-anchored-literature-quality`）及其文本资源。

## 好任务

研究者拿到文献真正要判断的是：研究设计是否支持结论、样本与统计是否站得住、偏倚风险落在
哪些具体环节、报告是否缺项，以及上述每条判断分别对应原文的哪一段。这些工作目前主要依赖
个人经验，同一篇文献由不同人评价，维度划分、证据选取和风险等级常常对不上，既难以统一，
也难以复核。

现有 Agent 通常给"该研究设计合理、样本量适中、结论可靠"式的整体评价：复述摘要、不落到
具体维度；给出等级却不给证据位置；遇到原文没有报告的内容，倾向于补齐一个看起来合理的
判断，而不是承认证据不足。结果是评价表看起来完整，复核时却无法逐条回到原文。

本 Skill 把"检索相关性"与"研究质量评价"拆成两个独立决策，强制每条判断锚定到句子级/表格级
原文证据并给出显式弃权规则，使同一篇文献可由第二人按记录逐条复核并复现同一判断。它做的是
评价辅助，不替代同行评审、事实核验或临床/政策决策。

## 好作品

本 Skill 装载于 `/skills/weekly-skill`，读取 `/input/case.json` 与组织方保留的 source-bound
记录（Crossref/EuropePMC/publisher 响应、引用图、增量导入状态），产出遵守 `output_contract`
的 `/app/output/result.json`。关键机制：

1. **检索-评价质量闸门**（retrieval-to-appraisal quality gate）：先把"候选是否相关、身份/版本/
   来源状态是否可解析"与"研究质量"分治；含确定性去重、来源优先级与字段级引用校验。仅当记录
   合格且来源状态能满足该领域所需证据时才允许进入质量评价；摘要/元数据记录可保留为检索命中，
   但对所有需要全文的领域 `appraisal_eligibility=blocked`。
2. **按研究设计分层的偏倚领域**（design-stratified bias domains）：先依据给定证据判定研究设计，
   再由设计推导适用领域，而非对所有论文套同一张清单；设计未定则只评与设计无关的报告项。
3. **证据锚定**（evidence anchoring）：每条维度行带 `candidate_id/dimension/judgment/evidence/
   location/risk_level/uncertainty`；`location` 必须定位到来源 id/路径 + 页码/章节/表/图/段落/行，
   并引用最小原文片段；引文极性门（polarity gate）保证证据片段与判断方向一致，方法学描述
   不等于实现成功，沉默不等于低风险。
4. **弃权与不确定性机械传播**：`insufficient_evidence` 专用于沉默、文本不可得、间接索引或未解
   矛盾；`unresolved_rows` 是从 evidence_table 可重算的整数，不是一句叙述。
5. **独立盲复核与裁决 + 字段级一致性闸门**：第二评估人拿同一来源束与冻结量表、不看首评判断，
   逐字段比较并保留分歧行，而非用单一加权分掩盖领域分歧。
6. **失败态契约**：检索/解析/权限/语言失败进入 `audit_trail.failures`（machine-visible），
   绝不把空结果当成功的穷尽检索；统计口径按分子/分母对账；组织方给定已知条目时跑有界召回探针。

## 好效果

相对基础 Agent 的泛化摘要，本 Skill 的增益点是：维度覆盖由研究设计驱动、每条判断有原文锚点、
不可评即弃权、人工复核集中在真实分歧而非全文重读。增益的可验证性由两部分支撑：

- `scripts/failure_contract_check.py`：对 `result.json` 做机器可查的失败契约校验（failure_id 唯一、
  source_id 可解析、失败条目进入 unresolved gaps）。
- `evidence-record-template.json`：证据行模板，供第二评估人按同一 schema 录入并与首评逐字段比对。

本提交为首次正式提交，尚未在本平台 3 个固定案例上获得官方分数，本文不虚构任何基准分。