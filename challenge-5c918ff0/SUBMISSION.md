# SUBMISSION — 多数据库联合检索 Skill

> 本说明对应题号 challenge-5c918ff0（2026-12 期「文献检索」赛道）。
> 作品 = 本目录下的 `SKILL.md`（Skill 本体）+ `scripts/{joinsearch,linker,sources,import_responses}.py` + `references/*` + `examples/*`（全文本文件）。

## 好任务

同一个科研问题往往要在多个学术数据库里查：Crossref、Europe PMC、OpenAlex、PubMed 各自的字段语义、论文身份标识（DOI / PMID / PMCID / OpenAlex ID）、返回格式与覆盖范围都不一样。基础 Agent 的典型做法是把同一条查询原样复制到每个库，拿回若干份结构不同的响应后直接拼接——同一篇论文以不同标识符出现多次，作者名/期刊名写法不一致，年份、卷期、DOI 在各库含义并不完全等价，合并之后既说不清一共找到多少篇不同论文，也说不清某条记录来自哪个库、哪个字段被哪个库覆盖。表面上“每个库都查过了”，实际交付的是一份无法核对、无法去重的清单。

这道题真正值得做：把“多库检索”从**拼接**变成**可审计的联合**。判断做对不看接了几个库，而看三件事——(1) 不同库的结果能否可靠归并成一份不重复、字段可用的记录集；(2) 每条记录的关键字段能否追溯到来源库与原始响应；(3) 哪些库、哪些字段没覆盖到，能否被明确说出来而不是被静默吞掉。

## 好作品

本 Skill 是一个可被 Agent 调用的「多数据库联合检索」流程，输入 `/input/case.json`（研究问题 + 可选数据库集合 / 查询变体 / 结果上限 / output_contract），输出 `/app/output/result.json`（合约完备）及其证据与可复核预览。

关键流程（`scripts/joinsearch.py` 编排，`sources.py` 做各库 adapter，`import_responses.py` 做本地原始响应的归一，`linker.py` 做实体解析）：

0. **源绑定输入识别**——2026-12 固定案例以本地真实响应形式下发（实际 Crossref / Europe PMC / 出版方响应，无实时远程覆盖要求）。入口自动识别 case 里声明的 `source_responses` 等材料（或 `--source-responses PATH`），把原始响应归一进统一 schema，全程离线、可复现；未声明时才走实时适配器。两条路径共用同一套去重/合并/溯源内核。
1. **多源查询编排**——按各库自己的检索语法翻译查询（Crossref `query.bibliographic` / Europe PMC `search` / OpenAlex `search` / PubMed E-utilities），处理分页、限流（honours `Retry-After`）、超时与共享额度耗尽；近重复查询变体按内容词 Jaccard >0.7 去重，避免把同一条查询机械复制到所有库。
2. **字段标准化**——所有源记录重写进统一 schema（DOI 小写去前缀、PMID/PMCID 纯数字、OpenAlex id 去 URL、年份 4 位、作者去重）；缺失保持 `None`，绝不臆补。
3. **跨源标识符 cross-link**——非 Crossref 库报告的 DOI 再到 Crossref 反查（`--crosslink-cap` 上限），让两库相关性排序无交集时标识符合并依然能触发。
4. **去重**——union-find 按 `DOI > PMID > PMCID > OpenAlex ID > 归一化题名+年份` 优先级链（题名相似度 ≥0.90 且年份 ±1）；每条合并边记录所用键与置信度；不同 DOI 绝不合并；仅靠模糊匹配的进入 `review_queue` 交人工仲裁。
5. **合并与冲突消解**——每个字段取该字段优先级最高库的值，赢家记入 `field_sources`，落败值全部保留在 `field_conflicts`，合并结果稳定可复现。
6. **来源回溯**——每条记录保留来源库、请求 URL、HTTP 状态、尝试次数、返回条数与字段来源，使结论可逐条核对。
7. **覆盖与失败说明**——逐库字段出现率、只在单库收录的论文、系统性缺失字段、失败库、fuzzy 合并待仲裁列表，以及诚实状态（`success` / `partial` / `empty_result`）。

调用方式：

```bash
python3 scripts/joinsearch.py --input /input/case.json --out /app/output --work /app/work
# 确定性离线自测（不联网，走内置 fixture）：
python3 scripts/joinsearch.py --input examples/example-case.json --out /tmp/out --work /tmp/work --offline
```

仅需 `python3` 标准库；`jsonschema` 开启严格合约校验、`matplotlib` 开启预览（缺任一，运行继续并在 `validation`/`previews` 里明说）。可选环境变量 `OPENALEX_API_KEY`、`NCBI_API_KEY`、`SEARCH_CONTACT_EMAIL`。

适用条件：需要跨多库找文献并保留筛选证据的场景；不用于单库全文阅读、绕过服务限流，也不在有金标准的系统综述中替代审定流程。

## 好效果

相对「基础 Agent 把同一查询复制到每库再拼接」：

- **去重可解释**：离线自测 7 条 raw → 4 条 unique（DOI 精确合并 2 边 + 模糊题名 1 边进 `review_queue`），`metrics.raw_records - metrics.merged_records` 恰为重复数，可机器核验。
- **逐字段可回溯**：每条合并记录带 `source_record_refs` + `field_sources` + `field_conflicts`，能沿“库—查询—原始响应—映射—去重—合并”链路复核。
- **缺口不静默**：`coverage` / `source_status` / `review_queue` 明确报告哪库挂、哪个字段系统性缺失、哪些只在单库收录。
- **可复现**：`--offline` 走内置 fixture 确定性重放，产出 `result.json` + `evidence.jsonl` + `report.md` + 真实渲染的 PDF/PNG 预览，合约用 `jsonschema` 校验。
- **源绑定等价**：把同一批 7 条记录分别以「原始 Crossref/Europe PMC/OpenAlex 响应」和「已归一 canonical」两种形态喂入，得出的合并结构完全一致（4 unique、去重边键、`review_queue`、逐记录来源均逐项相同），证明本地原始响应归一不改变既有的去重/合并语义。
- **出版方响应不丢**：本地用 10 条真实形态的出版方/聚合器响应（IEEE `articles`、Elsevier `search-results.entry`、Springer `records`、Dimensions `publications`、Semantic Scholar `data`、arXiv `entries`、PubMed esummary、Elasticsearch `hits.hits[]._source`、嵌套 `data.documents`）逐条归一校验通过（DOI/题名/作者/刊名/年卷期页码逐字段对齐），且与 Crossref 同 DOI 的出版方副本能在端到端管线里正确合并为一条（`sources = [crossref, publisher]`），证明出版方记录既不被丢弃、也不破坏去重语义。

> 本自述是对作品的说明；正式 3 案例的白板与测评结果由平台提供，本提交不预置正式答案。