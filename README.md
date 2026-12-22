# Material Response Inference

面向 Agent 宿主的材料逆向研究 Skill。该 Skill 从不完整的表征数据、使用工况、材料表现或目标性能线索出发，依次执行资料核对、权限锁定、多路独立公开取证、定向追查、候选融合与匿名盲审，最终输出候选原料、配方结构、制备工艺、作用机理以及能够区分竞争解释的实验验证方案。

## 相比通用 Agent 的优势

通用 Agent 或单轮深度搜索在面对不完整的逆向线索时容易围绕首条检索命中构建单一叙事，并将二手摘要与实验证实混为一谈。该 Skill 通过流程约束与脚本校验解决以下核心问题：

- **路径隔离与反锚定**：将材料响应现象、表征线索与获准披露的领域信息拆分为彼此隔离的独立路径进行并行检索，各路在冻结前不得交换中间结果，最终由无前置历史上下文的独立子代理对脱敏数据包执行逐项盲审与分歧裁决，防止单一假设过早主导全局推断。
- **证据分级与硬性脚本校验**：将检索摘要、文献摘要、专利或文档正文及本地确定性计算严格分级，内置校验脚本强制拦截以检索线索或未确认前提直接支撑优先验证或硬性排除的行为，并在输出中明确区分文献披露、跨体系类比、本地计算与实验实证。
- **定量判据与可执行验证路线**：支持在首轮探索后针对定量判别缺口、原厂工程文档缺口与原文访问深度缺口触发定向补查（`extend`），并在终稿中给出可直接回查现有原始数据的定量判据（如精确质量差、特征碎片比与质量平衡估算）、可证伪预测及涉及危化试剂或气体熏蒸时的实验安全边界。
- **双视图交付与全链路溯源**：在保存完整审计报告 `report.md`、结构化 `report.json` 与离线交互图册的同时自动渲染高密度研发决策简报 `brief.md`，完整记录生效快照版本、原件重读授权与条目更正后的失效传播路径。

## 分级模型协同与低成本运行

该 Skill 的质量保障依托于多路隔离、结构化返回契约、本地脚本校验与独立盲审机制，因此无需在全流程中持续调用最高档位模型：

- **算力分层分配**：在实际运行中可将占总检索与上下文吞吐量 85%–90% 以上的宽搜子路径、定向补查路径与匿名盲审任务下放给轻量级低成本推理模型执行，仅将任务规划、批次间追查决策、本地确定性脚本计算、候选并集融合与终稿分歧裁决保留给高能力主协调模型。
- **原文抓取与成本收益**：配合对锁定公开专利、论文与原厂 PDF 的仅内存正文抓取授权，该分级协同方案能够在显著降低高档模型额度消耗与综合运行成本的同时稳定复现核心科学判断与竞争解释，适合频繁迭代或多轮次的长周期逆向调研。

## 核心机制

- **资料核对与版本锁定**：分列原文、转写与解析内容，独立标注样品归属、证据强度与外发权限；未核对、过期或未授权外发的版本无法启动公开检索。
- **原件重读与失效追踪**：研究中途如需重读原件须先提交范围与原因并获单次批准；当既有条目发生更正时系统自动沿“条目 → 分支 → 证据/候选 → 结论”传播失效并隔离受影响样品结论，同时保留有效公开文献事实与无关分支进度。
- **关键前提复核**：当唯一优先项或硬性排除依赖单一图注、未确认前提或推定缺失时须列出撤去该前提后的推演结果与独立依据，缺少独立依据时自动降级。
- **事件日志与可选本地工作台**：通过 `events.jsonl` 与确定性可重建的 `events-snapshot.json` 记录各分支运行状态，并附带仅绑定 `127.0.0.1` 的标准库交互工作台供按需核对原件与进度。

## 研究与交付

| 阶段 | 可检查产物与内容 |
|---|---|
| 资料核对 | 原件摘要与覆盖清单、原文/转写/解析分列、样品归属、用途分类与生效快照 |
| 研究规划 | 独立问题拆分、合并与暂缓项、主辅线索边界、派发预览与允许外发清单 |
| 分路调查 | 多路检索与正文抓取记录、事件泳道、显式父子追查连线、原始证据与隔离回执 |
| 融合与筛选 | 完整候选并集、竞争与组合关系、反证边界、失效隔离与关键前提复核 |
| 复核与交付 | 匿名盲审记录、分歧处置、区分性预测、精简决策简报 `brief.md`、完整审计报告 `report.md`、`report.json` 与离线 HTML 图册 |

## 安装与使用

在宿主中打开此目录，或将 [完整 Skill 文件夹](.agents/skills/material-response-inference/) 复制至研究项目根目录下的 `.agents/skills/` 中（需保留 `SKILL.md`、`agents/`、`assets/`、`references/` 与 `scripts/`）。本地工具基于 Python 3.11+ 运行，在包含 `.agents` 的项目根目录执行以下命令即可完成初始化：

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r .agents/skills/material-response-inference/scripts/requirements.txt
.venv/bin/python .agents/skills/material-response-inference/scripts/workflow.py --help
.venv/bin/python .agents/skills/material-response-inference/scripts/resources.py local
# 可选：启动仅绑定 127.0.0.1 的本地交互工作台（关闭页面不影响宿主研究）
.venv/bin/python .agents/skills/material-response-inference/scripts/server.py --project <项目目录> --port 8765
```

在宿主中新建对话并调用 `$material-response-inference`，提供研究目标、已有表征或工况资料及允许公开检索的边界即可通过纯聊天完成全流程。

## 边界与说明

私有研究目录应独立存放在公开源码目录之外。公开仓库仅包含通用模板、校验脚本、规范说明与接口定义，不含任何特定行业案例、化合物答案或用户文件。脚本校验用于保障推理结构与记录一致性，最终技术结论仍须结合原始出处与实验室实测加以确认。

[Skill 入口](.agents/skills/material-response-inference/SKILL.md) · [研究方法](.agents/skills/material-response-inference/references/research.md) · [追查规则](.agents/skills/material-response-inference/references/exploration.md) · [筛选与复核](.agents/skills/material-response-inference/references/review.md) · [交付与验证](.agents/skills/material-response-inference/references/delivery.md)
