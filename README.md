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

因为准确度主要靠“分路检索 + 脚本检查 + 独立盲审”来保证，这套流程完全可以用最便宜的模型来完成绝大部分工作：

- **分工方式**：可以考虑把（且只把）部分决策环节交给旗舰模型来处理，其余工作（甚至全部工作）都交给最便宜的模型来完成即可。
- **实测表现**：在实际使用 Helium 完成绝大部分工作的情况下，实现了等同甚至部分优于 6.3 Astra High（使用 ChatGPT 客户端进行深度搜索）和 Neon Mid（使用 Gemini Web 端进行深度搜索） 的效果。

## 怎么用
直接把本仓库分享给你的 Agent 助手，他会搞定一切！

详细说明：[Skill 入口](.agents/skills/material-response-inference/SKILL.md) · [研究方法](.agents/skills/material-response-inference/references/research.md) · [追查规则](.agents/skills/material-response-inference/references/exploration.md) · [筛选与复核](.agents/skills/material-response-inference/references/review.md) · [交付与验证](.agents/skills/material-response-inference/references/delivery.md)
