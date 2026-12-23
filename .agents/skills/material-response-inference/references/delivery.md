# V2.3 本地操作与第 3 版报告

使用项目 Python 和 [依赖](../scripts/requirements.txt)。下文从 Skill 目录调用，`PROJECT` 是私有项目目录，`RUN` 是该项目下每轮独立的新目录。JSON 使用 UTF-8，草稿另存，禁止直接覆盖原件和冻结文件。完整审计目录可能含私有信息，留在本地。

## V2.3 资料核对、重读、事件与本地工作台

```bash
# M1：资料核对与版本锁定（聊天与本地页面共用同一套逻辑）
python3 scripts/workflow.py intake-init "$PROJECT" init.json
python3 scripts/workflow.py intake-import "$PROJECT" artifact_or_desc.json
python3 scripts/workflow.py intake-entry "$PROJECT" entry.json
python3 scripts/workflow.py intake-decide "$PROJECT" decision.json
python3 scripts/workflow.py intake-pending "$PROJECT"
python3 scripts/workflow.py intake-confirm "$PROJECT" [confirm.json]
python3 scripts/workflow.py preview "$PROJECT"
# 旧版 V2.1/V2.2 项目显式导入为待核对草稿（不补造历史授权）
python3 scripts/workflow.py intake-import-legacy "$PROJECT"

# M2：原件重读单次授权与失效追踪
python3 scripts/workflow.py reread-request "$PROJECT" reread_req.json
python3 scripts/workflow.py reread-decide "$PROJECT" reread_dec.json
python3 scripts/workflow.py reread-consume "$PROJECT" reread_entry.json
python3 scripts/workflow.py impact "$RUN" impact.json
python3 scripts/workflow.py invalidate "$RUN" invalidate.json

# M3：独立事件日志与可重建快照
python3 scripts/workflow.py event "$RUN" event_or_batch.json
python3 scripts/workflow.py events-snapshot "$RUN"
python3 scripts/workflow.py events-rebuild "$RUN"

# M4：可选本地交互工作台（仅绑定 127.0.0.1）与离线 HTML 导出
python3 scripts/server.py --project "$PROJECT" --run "$RUN" --port 8765
python3 scripts/server.py --project "$PROJECT" --run "$RUN" --export-offline workspace-offline.html

# 外置工具按需发现（两级加载）与本地运行监控汇总
python3 scripts/tools_registry.py list
python3 scripts/tools_registry.py describe chemkit
python3 scripts/metrics.py "$PROJECT"
```

已启用 V2.3 草稿的项目在确认生效版本前禁止 `plan`；草稿有未确认变更或全不公开（`local_only=true`）时同样拒绝外发规划。`plan` 签发 `policy=3` 并锁定生效快照摘要与条目版本。

## 资料与计划

```bash
python3 scripts/workflow.py save "$PROJECT" input.json
python3 scripts/workflow.py status "$PROJECT"
python3 scripts/workflow.py plan "$PROJECT" "$RUN"
```

input.json 是 [项目数据](../assets/project.schema.json)。新项目 scope 和 verification 默认 balanced，各自可选 quick、balanced、deep。后续修改从 current.json 的 data 复制**完整**资料再编辑。history 存各次完整快照，当前资料.md 便于浏览。检查 alerts、changed、affected、recheck_questions 和 rescreen。这些标记相对上一版，多次更新要与研究轮次逐一核对。用新目录重新规划，已有结果仍绑定旧版本。主输入、辅助条件、依赖资料或任务改变时重查，只有消息、依赖和查证条件完全不变时才可沿用经核对的原件，明确原始日期和轮次。关联、筛选和复核需重新评估。

先审查 audit/plan.json 中的 routes、deferred 和 messages。只逐字发送对应 messages 值，禁止共享整个计划或审计目录。记录实际传递内容，不能事后从计划冒充回执。

## 回执、进度和冻结

每个路径键和后续 review 在 audit/ 下分别保存文件。

- `receipt-键.json` 按 [回执格式](../assets/receipt.schema.json) 保存实际 message、history、workspace、notes。记录对历史继承和环境的实查及异常。trace 可指向同目录的 `events-键.json`，包含真实 exit 和 events 数组，每项保留 type 及必要可核对信息。只有明确无历史、已核实环境、成功且仅存在可识别网页和代理事件时才标记已核实。缺少可审计工具记录写 unverified。记录不能证明系统级隔离。
- `response-键.txt` 保存原文，路径返回 [单个 JSON 对象](../assets/path-contract.txt)。未启动时由协调者注明原因，history 取 not_started，message 为空，路径状态 skipped 或 blocked，input_summary、queries 和研究数组为空。已启动但失败时保留错误原件和回执，另注明由协调者整理受阻记录。部分成果用 partial。污染或无效回复单独保存失败轮次，新轮次重查，禁止修改原始研究主张来通过校验。
- 运行时调用 `python3 scripts/workflow.py progress "$RUN" event.json`。仅填 path（路径键、fusion 或 review）、calls、new_sources、signal 和 severity。非负整数记录实际可见数量与相对严重性。signal 取 progress、duplicate、expansion、rate_limit、access、quota、delay、conflict、isolation、cost 或 private。追加 progress.jsonl，首次异常或严重程度升高返回 notify。由协调者据此通知用户。事件不可见时不伪造数量。

```bash
python3 scripts/workflow.py freeze "$RUN"
# 如需追查，先按 exploration.md 处理下一批，再以最新累计目录执行融合
python3 scripts/workflow.py fuse "$RUN" fusion.json > draft.json
```

freeze 检查消息、输入回填、本路引用及完整性并冻结路径和清单。fusion.json 按 [融合格式](../assets/report-v2.schema.json) 的 fusion_plan 编写，groups、study_links、combinations、relations 均为数组，可为空。未合并的原候选自动保留。不要写入筛选。检查来源重复提示。根据 [筛选规则](review.md) 补全 draft.json 的 screening、summary、predictions 和 validation_directions，另存 initial.json。字段见 [报告格式](../assets/report-v3.schema.json)。

初筛前执行 `python3 scripts/workflow.py citations draft.json` 获得各候选原命题的全部有效支持与反证。priority 与 excluded 的 evidence_ids 必须包含这些编号，不能按编号截取。额外机理或间接依据仍需说明。更正后以新 JSON 重新运行 citations。正文只解释对判断最重要的依据，完整对照在附录。

留出项只用于有明确预期的验证。每个 holdout 记录编号必须在初筛 predictions 中至少一次写入 holdout_ids，工具在本地核对编号，不发送给审查者。无法预先预测时改用 screening。解封后按初筛预测数组的顺序从 1 开始编号，在 final.json 顶层写 holdout_results 数组。每个绑定恰有一项，含 record（原编号）、prediction（整数序号）、result（expected、alternative、inconclusive 或 other）和 reason。原预测不可改写、换序或事后新增留出关联。

## 复核与交付

```bash
python3 scripts/workflow.py review "$RUN" initial.json > mapping.json
python3 scripts/workflow.py reviewed "$RUN" > final.json
python3 scripts/workflow.py finalize "$RUN" final.json
python3 scripts/workflow.py validate "$RUN"
# 对任意已冻结的轮次按需生成/刷新精简研发决策简报与期刊图录级 HTML / PDF
python3 scripts/workflow.py brief "$RUN"
python3 scripts/workflow.py brief-html "$RUN" [--pdf] [--blocks doc_blocks.json]
```

逐步执行。第一步冻结初筛与预测，映射仅供协调者使用。只发 audit/review-message.txt 并保存上述 review 回执与回复。回复含 details、逐项 judgments 和字符串数组 issues。未派发时照实提交 receipt-review.json，history=not_started、workspace=unverified、message 为空，notes 写原因。response-review.txt 是状态记录，含非空 details 和空数组 judgments、issues。不能复制初筛补齐复核。已派发但事件无法核实时保留实际原件和限制。review_mode 由回执生成。未派发或独立性未核实时不得新增优先项或硬排除。

第二步恢复原编号，带回留出资料。补全 final.json 的 review.findings 中每项 resolution。相对初筛改判或与复核有分歧时，逐项新增含 id、candidate_id、issue、resolution 的处置。留出结果另填 holdout_results。保留冻结预测，可追加。按 [纠错格式](../assets/review.schema.json) 记录更正。新假设写入 review_hypotheses 并补筛选。不要手改并集。

最后两步自动生成并核验 `report.json`、完整审计版 `report.md`、精简研发决策简报 `brief.md`、`brief.html`、`review.json`、原始记录和摘要。各交付物职责分工如下：

- **`brief.html` / `brief.pdf`（面向研发的核心可读交付）**：由 `scripts/doc_render.py` 从 `report.json`（及可选 `doc_blocks.json` 专题图录数据）确定性渲染，正文呈现科研本体元数据（快照版本、来源组数、证据深度构成、候选与优先项数）、执行摘要、核心竞争方案、定量判别图表与学术三线表、盲审裁决、优先验证路线与实验安全边界。
- **`brief.md`**：纯文本精简决策简报，与 `report.md` 同源，适合聊天与版本对比。
- **`report.md` / `report.json`（完整审计存档）**：保留全部路径原件、候选并集、证据摘记、更正溯源与 SHA-256 签章。
- **监控汇总（`scripts/metrics.py` / 工作台「监控汇总」分区）**：集中统计各轮次的模型层级占比、检索与工具调用分布、证据深度预警、盲审分歧率与阶段墙钟耗时。

检查 [交付内容](../assets/report-template.md)。SHA-256 用于检测不一致，不能证明回执真实、文献正确或结论成立。V2.1 已签发的第 3 版轮次保留旧规则只读重验。新建计划采用 policy=2。历史第 2 版目录沿用 `research_data.py validate-delivery`，第 1 版单文件用 `research_data.py validate`。

## 研究图册

正式轮次通过 validate 后，按 [图册说明](views.md) 在私有交付目录创建 views.json 和 research.html。可以从已校验的第 3 版归档重绘。图册单独校对，不属于原报告签章。缺乏可比较的顺序或测量时，省略对应图。用户仅要求已有材料的离线简析可独立生成，不能据此宣称完成正式研究。
