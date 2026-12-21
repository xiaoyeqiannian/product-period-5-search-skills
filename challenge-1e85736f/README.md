# 最新文献发现与追踪（challenge-1e85736f · 2026-12 第 5 期 · 文献检索赛道）

Bohrium Playground「玻尔 AI 产品挑战赛」2026-12（第 5 期）文献检索赛道赛题「最新文献发现与追踪」参赛作品（v6）。

- `SKILL.md` — 可被 Agent 调用的增量文献追踪 Skill（订阅→按窗检索→快照比对→新增清单→按规则提醒）
- `SUBMISSION.md` — 提交说明（好任务 / 好作品 / 好效果）
- `scripts/track.py` — 确定性、纯标准库追踪器（多格式 JSON/JSONL/CSV 加载、瞬时时刻窗口/watermark、reference-graph 别名合并、13 键富输出、幂等提醒、error-payload/retry_plan、透明 screening/omissions、output_contract 别名派生、update-to/PMID 关系边解析）
- `references/` — 归一化与去重键、提醒规则、结果 schema 的精确规则（随包发布、可直接复用）
- `templates/subscription.template.json` — 订阅配置模板
