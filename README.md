# Material Response Inference V2.3

面向 Codex / DeepSeek Harness 的材料逆向研究 Skill。从零散表征、工况和性能线索出发，先经资料核对与权限锁定，再分路检索论文、专利与产品资料，汇总候选原料、作用机理和制法，提出可区分竞争解释的验证方向。

## 使用

在宿主中打开此目录，或将 [完整 Skill 文件夹](.agents/skills/material-response-inference/) 复制到研究项目的 `.agents/skills/` 下。复制时保留 `SKILL.md`、`agents/`、`assets/`、`references/` 和 `scripts/`。目录名 `.agents` 以点开头，部分文件管理器默认隐藏它。

本地工具使用 Python，已在 Python 3.11 验证。以下命令在包含 `.agents` 的项目根目录执行。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r .agents/skills/material-response-inference/scripts/requirements.txt
.venv/bin/python .agents/skills/material-response-inference/scripts/workflow.py --help
.venv/bin/python .agents/skills/material-response-inference/scripts/resources.py local
# 可选：按需启动仅绑定 127.0.0.1 的本地交互工作台（关闭页面不影响宿主研究）
.venv/bin/python .agents/skills/material-response-inference/scripts/server.py --project <项目目录> --port 8765
```

新建对话，输入 `$material-response-inference`，说明研究目标、已有资料和可公开使用的线索。**纯聊天即可完成全流程**；如需可视化核对原件、批量授权或观察分支进度，可按需启动本地工作台或导出离线 HTML 快照。

## V2.3 核心能力

- **资料核对与版本锁定（M1）**：分开记录“资料写了什么”“是否属于目标样品”“证据强度”与“外发权限”。确认转写不会自动升级假设为实测，也不会自动授权外发；未核对、过期或全不公开的版本禁止启动外发检索。
- **研究拦截、原件重读与失效追踪（M2）**：研究中重读原件须先提交范围与原因并获单次授权，新结果经再次确认后方能生效；条目更正后自动沿“条目 → 分支 → 证据/候选 → 结论”传播失效，保留公开文献事实、隔离受影响样品结论，无关分支继续推进。
- **关键前提复核**：唯一优先项或硬排除若依赖单一图注、未确认前提或推定缺失，须展示撤去该前提后的结果与独立依据；缺少独立依据时降级，允许无优先项。
- **独立事件日志与可重建泳道（M3）**：独立 `events.jsonl` 与确定性可重建 `events-snapshot.json`，区分派发与实际开工，按计数来源分别累计，支持去重、冲突检测、断行恢复与离线回放。
- **可选本地工作台（M4）**：仅绑定 `127.0.0.1` 的标准库服务，校验 Host、Origin、会话令牌与目录边界；与聊天共用同一套校验与版本逻辑。

## 研究与交付

| 阶段 | 可检查的内容 |
|---|---|
| 资料核对 | 原件摘要与覆盖清单、原文/转写/解析分列、样品归属、六类用途、公开表述与生效快照 |
| 研究规划 | 独立问题、合并与暂缓项、主线索、辅助条件、派发预览与允许外发的信息 |
| 分路调查 | 各路检索过程、事件泳道、显式父子连线、原始证据与候选、实际派发与隔离记录 |
| 融合与筛选 | 完整候选并集、竞争关系、组合理据、反证、失效隔离与关键前提复核 |
| 复核与交付 | 匿名复核、分歧处置、区分性预测、Markdown 报告、结构化 JSON、本地 HTML 研究图册与版本溯源 |

[研究图册](.agents/skills/material-response-inference/references/views.md) 可从已校验的第 3 版轮次生成，也支持仅用已有材料做离线简析。V2.1 / V2.2 冻结目录仍可只读校验。

请将私有研究目录放在公开源码目录之外。公开包仅含通用模板、脚本、说明和接口定义，不包含特定行业、化合物、测试答案或用户文件。只发送获准公开的检索线索。目录校验检查记录一致性，结论仍需核对原始出处和实验依据。

[Skill 入口](.agents/skills/material-response-inference/SKILL.md) · [研究方法](.agents/skills/material-response-inference/references/research.md) · [工具与访问限制](.agents/skills/material-response-inference/references/tools.md) · [交付与验证](.agents/skills/material-response-inference/references/delivery.md)
