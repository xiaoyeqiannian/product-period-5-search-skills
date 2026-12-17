# 文献筛选与智能排序 — 提交说明

本文件说明本次提交解决的问题、作品用法与相对基础 Agent 的增益。作品本体是
`SKILL.md`（`literature-screening-ranking` v0.3.0）及其脚本、参考规格与测试；
公开镜像见 `GITHUB_URL.txt`。本说明对应候选 `att-8245f415ef`。

## 好任务

科研人员拿到一份**有限的候选文献快照**时，真正要做的不是“按关键词排个序”，而是：
根据研究问题逐条判断保留 / 待定 / 排除，识别预印本与正式版的重复以及元数据冲突，
把综述与原始研究、不同人群/设计/干预的记录区分开，并让每一条判断都能回到原文证据
复核。难点在于：候选里常常混着“标题关键词命中、但人群或研究设计并不匹配”的记录，
同一篇论文还可能有多个版本；如果只给一个黑箱排序，复核者无法知道为什么留、为什么
排前面，也无法复现。

本 Skill 把“读契约 → 全量筛查 → 去重与冲突升级 → 显式排序 → 证据回链”做成一条
可重放流程；对缺失字段、空输入、损坏输入和无法解析的查询，明确输出不确定或错误状态，
不编造文献、元数据或人工评审结论。它只使用 `/input` 下的有限快照，不声称实时数据库
召回，也不替代人工评审或官方评分。

## 好作品

- **运行时契约**：`scripts/contract_parse.py` 解析 `output_contract` 的多种形态
  （字段数组、required/fields schema、properties-only、path-map），脚本不硬编码字段名；
  `scripts/run.py` 先写契约完整的 `result.json` 骨架，再做真实筛查并整体重写，保证任何
  早期失败也留下可解析文件；`case_id` 逐字复制。
- **全量筛查**：`scripts/screen_rank.py` 不截断候选集，每条记录都有
  `decision` / `reason` / `confidence` / `rubric_conditions` / `source_locator` /
  `evidence`。证据用轻量词干匹配定位到原文 span（如 `therapies` 对应 `therapy`），
  span 带字段、起止偏移与原文片段；`reason` 列出全部命中词而非截断前缀。
- **去重与冲突**：标题归一化后按声明规则
  **published venue > completeness > decision tier > first index** 选代表记录；
  同组记录记录 `decision_variants`，年份/DOI/venue 不一致时写入 `conflicts` 供人工复核。
- **显式排序**：排序键为
  `decision tier → relevance proxy → evidence count → distinct query terms → year → record_id`，
  并在 `ranking.tie_break` 与 `k_kept` 中公开；所有规范化记录都返回，不做静默截断。
- **验证与异常收口**：`validation.pass` 在所有契约字段填充后计算，新增
  `all_contract_fields_present` 与 `custom_fields`；未知字段会得到带说明的结构化摘要并
  写入 `uncertainty`。空候选集、损坏 JSON、缺失契约分别落入 `empty_input` /
  `input_error` / `partial_contract`。
- **可复用资源**：`references/screening-rubric.md` 固定决策阈值、词干/span 规则、去重
  与排序规则；`references/result-schema.md` 固定结果字段、契约形态与失败行为；四套测试
  （契约解析、骨架/回退、端到端、回归）与一份合成 9 条夹具可独立重跑。
- **本版整合**：合并第一轮两项已本地验证的改进（词干感知证据定位、distinct-query-term
  优先的同分排序），并修复三个可复现缺陷（去重合并键顺序与声明不一致、`validation.pass`
  在字段映射前计算、待定理由被截断）；补齐 `SUBMISSION.md`、参考文档与 `GITHUB_URL.txt`。

## 好效果

- 相对继承基线候选，本版保持 9 条固定回放的筛选决定与排序不变
  （`decisions_changed=[]`、`rank_changed=false`、重复折叠 9→8），同时修正了
  5 条记录的证据 span 边界/词形、补全了 4 条待定记录的理由，并补齐交付契约与公开链接；
  回放收据见 `attempts/att-8245f415ef/run/replay-summary.json`。
- 本地可复核：四个测试脚本全部输出 `RESULT: ALL PASS`；`run.py` 对合成夹具、空集、
  损坏 JSON 和未知契约字段均有覆盖；每条规则在 `references/` 中有精确规格，任何复核者
  可用同一夹具复算同一结果。
- 相对基础 Agent：基础 Agent 需要自行发明输出结构、去重/排序口径和证据格式；本 Skill
  把这些变成确定性、可重放的流程，并把“不确定/冲突/缺失”显式留痕，便于第二人复核。
  效果口径以本地固定夹具与机器可查断言为主，不把它当作组织方隐藏案例的官方得分。
- 诚实边界：本候选尚未收到平台官方分数；继承的历史基线提交 95880 为 62.6667 分，
  不是本候选得分。`GITHUB_URL.txt` 已指向公开可访问的作品目录，用于满足 +5 附加分的
  交付前提，是否加分由平台评定。本文不虚构任何官方分数或人工评审结果。
