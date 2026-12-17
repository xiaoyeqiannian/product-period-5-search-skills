# 检索覆盖率与遗漏分析 Skill（challenge-0467f5db）

- `SKILL.md` — Skill 本体（`search-coverage-gap-matrix` v0.2.0，离线确定性 Python 标准库）
- `references/` — 命中规则、漏检分类体系、输入输出合同、调用示例
- `scripts/coverage_analysis.py` — 覆盖/漏检/补检/矩阵/预览引擎
- `scripts/selfcheck.py` — 独立复算与格式自查
- `examples/fixture_case.json` — 本地自测夹具（非官方案例、非答案）
- `tests/regression_probes.py` — 51 项离线回归断言
- `SUBMISSION.md` — 好任务 / 好作品 / 好效果说明
- `GITHUB_URL.txt` — 本作品公开链接

快速运行：

```bash
python3 scripts/coverage_analysis.py --case examples/fixture_case.json --out run/output
python3 scripts/selfcheck.py --result run/output/result.json --case examples/fixture_case.json
python3 tests/regression_probes.py
```
