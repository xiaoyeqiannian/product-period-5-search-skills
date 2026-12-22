# 检索覆盖率与遗漏分析 Skill（challenge-0467f5db）

- `SKILL.md` — Skill 本体（`search-coverage-gap-matrix`，离线确定性 Python 标准库）
- `references/` — 命中规则、漏检分类体系、输入输出合同、调用示例
- `scripts/coverage_analysis.py` — 覆盖/漏检/补检/矩阵/预览引擎
- `scripts/selfcheck.py` — 独立复算与格式自查
- `examples/fixture_case.json` — 本地自测夹具（非官方案例、非答案）
- `tests/regression_probes.py` — 80 项离线回归断言
- `SUBMISSION.md` — 好任务 / 好作品 / 好效果说明
- `GITHUB_URL.txt` — 本作品公开链接

关键能力：冲突感知去重的冻结参考集作为覆盖率分母；命中判定区分严格命中与
待核身冲突（完整导出身份冲突与人工复核队列）；每条漏检按库隔离与布尔 /
邻近 / 否定解析落到具体查询、字段、时间窗；补检净增益按全残余集复算并唯一归属，
逐条用新查询自身表达式复核；渲染数据库 × 时间窗 × 主题簇覆盖矩阵（CSV + 真实 PNG/PDF）。

快速运行：

```bash
python3 scripts/coverage_analysis.py --case examples/fixture_case.json --out run/output
python3 scripts/selfcheck.py --result run/output/result.json --case examples/fixture_case.json
python3 tests/regression_probes.py
```