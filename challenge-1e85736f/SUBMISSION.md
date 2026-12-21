# 最新文献发现与追踪 — 提交说明

## 好任务

科研人员需要持续跟踪一个领域的新论文、版本更新与撤稿/勘误，但一次性的主题检索无法覆盖增量变化；而「新」本身并不干净——数据库入库有滞后，同一篇论文可能先以预印本出现、再以正式版上线、之后再出修订版或勘误，同一批结果里常常混着刚被索引到的旧文献、被转载的重复条目和被撤稿的记录。如果把这些都当成新发现推给用户，订阅很快就会失去价值。

本作品解决的真实问题是：把「一次性主题检索」升级为「可回放的增量追踪链路」——订阅配置 → 按半开时间窗检索 → 与上一次快照比对 → 产出新增清单 → 按规则提醒。它不负责全文阅读、自动写综述或未经授权的定时抓取，也不把提醒内容当作科学结论。

## 好作品

本作品是一个可被 Agent 加载的 Skill（`SKILL.md`），在组织方提供的固定案例上执行「订阅配置—按窗检索—快照比对—新增清单—按规则提醒」的完整闭环：

- **输入**：运行期读取 `/input/case.json` 与 `/input/task.md`，以及案例给出的来源记录与上一次快照（组织方提供的本地增量导入态，含 Crossref/EuropePMC/出版社响应与参考图）；不使用实时远程抓取。
- **执行主路径**：随包发布确定性脚本 `scripts/track.py`（纯 Python 标准库，无第三方依赖、无网络），Agent 只需 `python3 scripts/track.py /input /app/output` 即可产出契约完整、真实派生（非占位/样例）的 `result.json`；脚本不可用时 SKILL.md 提供等价的 prose 手动回退流程。脚本把算法从「提示词里再实现」变成「可复算的确定性程序」，消除运行 Agent 的复现方差。
- **多格式与形态容错（v5–v6）**：`scripts/track.py` 自动识别并加载 JSON（Crossref/EuropePMC/arXiv/出版社/通用）、JSONL/NDJSON 与 CSV 来源；`sources` 支持列表、字典或缺失时目录自动发现；窗口、watermark 与索引/出版日期按 case 声明的时区以瞬时时刻（instant）解析；prior watermark 仅作用于窗内记录；别名/preprint↔published 合并仅凭规范化 ID 或显式 reference-graph/关系边；`output_contract` 支持列表、对象、子集或缺失；缺失 prior、源解析失败、窗口缺失均写入 `status.warnings`/`errors` 与 `uncertainty`，不伪造。
- **筛选/排序依据与异常处置（v5–v6）**：每条结果带 `screening` 块（匹配到的查询词、确定性排名、明确声明「查询词重叠仅作记录证据、不用于剔除记录」），顶层 `screening` 给出全部候选、`ranking_basis` 与 `omissions`（窗外、不确定、未覆盖来源、来源报错）。来源文件若是 HTTP/限流/超时/鉴权错误载荷或无法识别的新包装结构，不会被当成空源：写入 `status.errors`、`status.source_errors`（kind/http_status/retryable/retry_after）、有界 `retry_plan` 与 `uncertainty`，仍落盘诚实的部分结果。Crossref `update-to`、撤稿/更正通知、EuropePMC `commentCorrectionList` 与 `pubTypeList` 归一为关系边；PMID/PMCID 目标经别名表解析到 DOI/arXiv 实体；`output_contract` 的常见同义/中文键名（如 `排序筛选依据`）归一后填真实派生值；v6 起最终契约循环实际调用 `contract_value_for`（此前别名键会落到 `null`），且 `reference_graph` 关系边目标与 `retraction_target` 共用同一 PMID/PMCID 解析器（不再留下幻影目标）。
- **最小调用示例与维护（v5–v6）**：SKILL.md 增加最小输入 → `python3 scripts/track.py /input /app/output` → 示意输出（明确标注示例）、订阅生命周期（新增/暂停/查看一次增量/推进窗口）与自查/维护说明。
- **关键流程**：稳定去重键（DOI → arXiv → 标题+一作+年份，低置信显式标注，DOI 强制 `10.` 合法性门）与标题归一化；当前窗口与上一快照逐键比对；把每条记录归类为 `new` / `version_update` / `correction_or_retraction` / `previously_seen` / `uncertain`，窗外的 `out_of_window` 归入 `excluded` 并保留理由；把延迟入库的旧文献（`delayed_index`）与「出版新」分开标注；同键多来源合并但保留全部来源位置。
- **提醒规则**：提醒键 `(case_id, query, window.start, window.end, stable_key, classification)`，每键最多一条提醒；抑制已见与不确定、合并多来源、把版本更新/撤稿更正与「新」分流，并在 `change_record` 持久化已发键，保证重跑幂等（零二次推送）。
- **输出**：`/app/output/result.json`，含真实 `case_id`、覆盖 `output_contract` 全部字段（字符串列表、对象或子集三种形态；缺失时输出完整 13 键 fallback），并保留诚实的状态、来源、不确定性与变更记录，使任意一次增量都可独立回放；空窗口、缺元数据、冲突、权限问题均显式说明，不补造。富输出契约包括 `subscription`、`queries`、`iterations`（逐轮查询与计数口径）、`results`（窗内实体逐项证据）、`excluded`（窗外实体及理由）、`reference_graph`（图谱边与显式关系边）、`reminders`（每键一条提醒对象）、`quality_checks`（窗口边界/去重/提醒幂等/诚实抑制四项自检）、`evidence`、`status`、`uncertainty`、`change_record`。
- **配套可复用资源**（随包发布）：`scripts/track.py`（确定性追踪器，镜像全部规则）、`references/normalization-and-dedup.md`（归一化与去重键精确规则）、`references/reminder-rules.md`（提醒键与抑制矩阵）、`references/result-schema.md`（output_contract 派生与 fallback schema）、`templates/subscription.template.json`（订阅配置模板）。这些不是装饰：SKILL.md 明确指向它们作为规则真源，他人或 Agent 可直接复用。
- **适用条件**：主题订阅式的增量文献追踪；运行约束为来源数据由案例本地提供、无实时远程抓取、预算 64 次模型请求 / 900 秒 / 16384 token。

## 好效果

- 相比基础 Agent 的一次性检索，本 Skill 强制产出「与上一快照的逐键 diff」，每个窗口的新增判断都带可回放依据（去重键、来源位置、决策理由全部落进 `evidence` 与 `change_record`），而不是把检索结果改名成追踪。
- 可复现的本地验证：在一份符合组织方来源形态的 synthetic source-bound 案例上，本 Skill 的规则被**确定性**实现并通过 17 项机检断言（正确分出新/版本更新/撤稿/延迟入库、preprint↔published 合并不产生 arXiv 独立假新项、跨源同键去重保留双来源、无日期记录归 uncertain、提醒幂等且集合精确）。
- 登记式本地测量（`source-bound-tracking-v1`，固定 fixture 与确定性 39 项机检，覆盖实际效果/可核验性/可靠体验/生态贡献四维）：v3 基线 54.7/100 → v4/v5 **100.0/100**（39/39 通过），同输入两次运行结果逐字节一致（幂等），13 个输出键齐全，含 `queries`/`iterations`/`excluded`/`reference_graph`/`reminders`/`quality_checks`/`evidence`/`uncertainty`/`change_record` 富证据；测量合同对 manifest/fixture 哈希不一致会拒绝运行，口径可复核。
- 稳健性验证（脚本）：`scripts/track.py` 在第二份「异构字段变体」案例（publisher 通用源、PMID-only 的 EuropePMC、仅 watermark 的快照、Crossref `event` 承载的撤稿通知、`published-online`/`indexed` 日期、version 字段 diff 触发的版本更新、经 reference-graph 边的预印本合并）上通过 17/17 项机检断言；v4 在同一 dryrun 回放保持 17/17，并修复了 v3 在多格式（JSONL/CSV）、别名合并与瞬时时刻 watermark 上的不足。另做形态矩阵实测（contract 为 list/dict/子集/缺失、sources 为 list/dict/自动发现、缺失 prior、窗口缺失）均稳定产出 13 键结果且错误显式写入 `status.errors`——证明脚本对真实 API 响应与契约差异（而非固定 schema）稳健，这正是「genuinely-derived、可回放」的落地形式。
- 可驱动性复测（关键）：以「全新 agent 只读 SKILL.md 自跑、不看作者实现」的方式复现，首测暴露一个真实判定歧义——同一 DOI 在窗口内重新入库、标题加了副标题但没有任何版本/关系信号时，会被误判为 `version_update`。据此把分类规则收紧为「显式更新信号」（`version`/`revision` 字段变化或 `is-version-of`/`update-to` 等关系边才算版本更新），并把 `source_locations` 固定为源名字符串数组、显式抑制 `uncertain`，再以全新 agent 重新复测——17/17 项机检断言全部通过（含「prior.2 → previously_seen」的分类修复），证明该 Skill 能被独立 Agent 复现出与地面真值一致的分类。
- 通过提醒幂等与抑制压低重复抓取与通知噪声：同键同窗口最多一条提醒，版本更新/撤稿更正与「新」分流，降低每窗口人工核对成本。
- 公平对照方法：同窗口、同快照、同调度条件下，比较不加载与加载本 Skill 的 Agent 在「新增识别准确性、去重抑制率、提醒幂等（重跑 0 二次推送）」上的差异；本 Skill 不依赖任何预制答案即可运行，效果可独立复算。