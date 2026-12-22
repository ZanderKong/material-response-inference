# Material Response Inference

- 用于材料前期逆向研究 Skill。
- **在实际使用 Helium 完成绝大部分工作的情况下，实现了等同甚至部分优于 6.3 Astra High（使用 ChatGPT 客户端进行深度搜索）和 Neon Mid（使用 Gemini Web 端进行深度搜索） 的效果。**
- 当你手里只有针对竞品零散的测试数据、使用工况、材料反应现象甚至只有使用场景和预期效果时，
- 它可以帮你分头检索论文、专利和产品资料，整理出候选原料、配方结构、制备工艺和作用机理，
- 并给出一套可以直接用来区分真假方案的实验清单。


## 相比直接用通用 Agent 或深度搜索有什么优势

直接把材料问题丢给通用 Agent 做深度搜索，常见的问题是“顺着第一条线索编一个听起来很顺的故事”，或者把搜索摘要当成实测结论。这个 Skill 用固定流程和本地脚本解决了四个痛点：

- **不容易被单一线索带偏**：先把反应现象、仪器数据和产品背景拆成几条独立路线分别查，查完之前互相不看结果；最后再派一个完全不知道前因后果的独立代理做匿名复核，专门找漏洞和过度推断。
- **把原文、计算和猜测分得很清楚**：程序会自动检查每一条依据的来源深度。只看过搜索摘要的资料不能拿来当核心证据，本地脚本算出来的理论数值也会单独标明，避免把文献猜想包装成确定结论。
- **给出的下一步能直接进实验室**：除了大方向，报告会优先整理能直接回查现有原始谱图的定量指标（例如精确质量差、特征碎片比例、元素质量平衡），再按成本从低到高列出验证实验和必要的安全提醒。
- **同时给简报和完整存档**：最终会生成两份 Markdown 文档——`brief.md` 是可以直接看懂和执行的核心决策简报，`report.md` 是保留全部检索记录、原始出处和复核分歧的完整报告；另外还支持导出离线 HTML 图册和启动本地核对页面。

## 实际测试效果与低成本用法

因为准确度主要靠“分路检索 + 脚本检查 + 独立盲审”来保证，这套流程不需要全程都用最贵的旗舰模型：

- **分工方式**：将占工作量 85%–90% 以上的公开资料检索、补充追查和匿名盲审全部交给更便宜的轻量级推理模型；只在制定检索计划、决定是否补充追查、跑本地数值计算以及汇总最终结论时调用高能力模型。
- **实测表现**：在真实商业材料逆向测试中，上述低成本组合在显著减少高档模型额度消耗的前提下，复现了全高档模型得出的全部核心原料方向与杂质干扰判断。轻量模型承担的独立盲审同样能够抓出过度外推的配方组合，并补充原本漏掉的竞争机理。
- **使用建议**：使用轻量模型做检索时，默认允许其直接读取公开专利页、论文和原厂 PDF 正文（不接触本地工作区文件），避免所有资料都停留在搜索引擎摘要层。

## 怎么用

### 1. 放入 Skill 目录

在宿主中直接打开本仓库，或将 [完整 Skill 文件夹](.agents/skills/material-response-inference/) 复制到你的研究项目根目录下的 `.agents/skills/` 中（保留 `SKILL.md`、`agents/`、`assets/`、`references/` 和 `scripts/`）。

### 2. 初始化本地 Python 环境（Python 3.11+）

在包含 `.agents` 的项目根目录运行：

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r .agents/skills/material-response-inference/scripts/requirements.txt
.venv/bin/python .agents/skills/material-response-inference/scripts/workflow.py --help
# 可选：启动仅限本机访问（127.0.0.1）的核对工作台，关闭页面不影响研究
.venv/bin/python .agents/skills/material-response-inference/scripts/server.py --project <项目目录> --port 8765
```

### 3. 开始研究

新建对话并输入 `$material-response-inference`，说明研究目标、手头已有的测试资料以及哪些信息允许用于公开检索。**纯聊天即可跑完整个流程**：

1. **资料核对**：梳理已有数据，确认哪些内容属于目标样品以及哪些可以公开检索。
2. **分路检索**：自动拆出多条独立检索路线并行查论文、专利和产品资料。
3. **补充追查**：如果首轮缺少关键定量指标、原厂技术文档或原文细节，自动针对缺口补查。
4. **整合与盲审**：合并所有候选方案并由独立代理匿名复核，处理分歧并剔除站不住脚的推演。
5. **输出交付**：校验通过后生成 `brief.md`、`report.md`、`report.json` 及离线 HTML 图册。

## 注意事项

请将包含私有样品数据的研究目录放在本仓库之外。本仓库只包含通用流程、模板和校验脚本，不含任何具体行业案例、化合物或用户文件。脚本校验用于保证推导过程严谨和记录一致，最终配方与机理结论仍需通过实验实测确认。

详细说明：[Skill 入口](.agents/skills/material-response-inference/SKILL.md) · [研究方法](.agents/skills/material-response-inference/references/research.md) · [追查规则](.agents/skills/material-response-inference/references/exploration.md) · [筛选与复核](.agents/skills/material-response-inference/references/review.md) · [交付与验证](.agents/skills/material-response-inference/references/delivery.md)
