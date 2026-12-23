# 研究图册与工作附录

已有正式轮次时，在完成复核、解封和目录校验之后才生成。用户只给已有资料并要求离线、简析或试阅时，可直接做独立简析，不代填派发、复核或外部检索。不要为了出图追问必填字段。一次交付一个私有 HTML 和其数据文件，保持原始报告可复查。

## 调用

从 Skill 目录使用已安装 scripts/requirements.txt 的 Python。图册使用本地固定模板，编辑 JSON 中的判断和依据。生成新文件，不覆盖原件。

```bash
# 正式轮次。先列出可引用的样品、候选和证据
python3 scripts/views.py --run "$RUN" --catalog
python3 scripts/views.py --run "$RUN" --spec views.json --out research.html
# 独立简析
python3 scripts/views.py --spec views.json --out research.html
```

正式轮次缺少可做阶段或作用图的资料时，只用 `--run "$RUN" --out research.html`，保留原结论、全部候选及工作附录。禁止从查询时间推测样品变化。旧版 Markdown、JSON 和冻结摘要保持不动。图册不是原复核签字的一部分，交付前核对映射与引用。

## 编写 views.json

[字段约束](../assets/views.schema.json)。除数值、数组外均为短字符串。`refs` 是非空 ID 数组。正文写材料、工艺和影响结论的差异。先写可优先核对什么，再写关键反证、适用边界和下一个能区分解释的观察。不要把原报告的候选等级改成样品鉴定。

- 顶层必填 `title`、`summary`、`next`。可用 summary_refs 引用摘要涉及的记录。按需选择下列数组，数组顺序控制阶段与步骤顺序。若下一次观察无法区分，应在 next 写明何时仍无结论。
- 独立简析必填 `records` 和 `candidates`。每项记录 `{id,kind,source,text}`，kind 取 sample（本样观察）、document（其他材料实录）、lead（只有题录或未经确认的线索）。sample 另填 `sample` 样品号。每项候选 `{id,label}`。ID 跨表唯一。同一材料的不同型号或层位要区分。没有资料编号时可为用户原话分配本地编号，保留原意。
- 正式轮次不传 records、candidates。引用已校验的本轮观察和事实 ID、证据摘记 ID、融合候选 ID。外部资料用证据编号，不用来源号。多套解释允许复用同一观察，同源证据不重复加权。
- `stages` 是同一试样按先后排列的实际观察，至少两项。每项 `{label,observed,refs,comparisons}`，refs 只引样品记录。comparisons 数组允许为空，每项 `{candidate,status,reason,refs}`。status 可为 partial（部分相符）、conflict（有差异）、unknown（待核）、consistent（相符）。空格为未评。范围、位置或响应方向改变时另起一行，不要合并掉有区分力的中间态。不要将新增机理并入用户给的候选名称，衍生解释另列为推断。第一处差异、残留现象、与早期不同的恢复状态优先解释。未做循环不宣称可逆或不可逆。不同处理的平行样禁止拼成连续阶段。未知时间按顺序展示。
- `interactions` 是多组分作用图。每项 `{from,to,action,kind,refs,limit}`。from、to 是两个不同的物质、材料相、环境因素或响应名称。kind 可为 reported（仅原资料所述条件）、analogy（迁移）、inferred（假设）、conflict（反证）、unknown（缺口）。limit 写适用范围或缺证条件。只在能提出具体作用关系时选用。推断用虚线，每条箭头单独引用。同一终点不证明不同步骤发生在同一样品。
- `processes` 每项 `{route,steps}`，每一步 `{action,kind,refs,limit}`，kind 同作用图。并列比较有依据的工序顺序，未证实的次序标为推测。
- `series` 每项 `{label,sample,x,x_unit,y,y_unit,conditions,points}`，每点 `{x,y,ref}`。x、y 为有限数值，ref 为该样品实测记录的 ID。源记录须有纵轴数值 value 和单位 unit，conditions 字符串数组须含按原记录规范化的 `横轴名=数值 单位`，横轴名和单位须一致，数值按相等比较，允许空格和小数位差异，保留原始描述。缺少定量条件则回到定性对照。单组至少两点，横坐标严格递增。每组单独画原始点，不补点、不外推，异条件分组。禁止将颜色词、先后顺序、资料发布时间或检索时刻换算成测量值。
- `history` 仅用于有明确继承或替代证据的技术演变。每条 `{date,change,basis,refs}` 写 ISO 日期、变化、关系依据和可回读的文献摘记，至少两条，按日期排序。发表先后本身不证明技术传承。
- `events` 仅正式轮次可填，放在工作附录。每项 `{path,kind,detail,receipt}`，kind 为 search、access、download、parsed、failed 或 trace。receipt 是实际日志定位。可选 time 为真实带时区 ISO 时间。下载、解析另填本路 `source_id`。区分失败、被拦截、文件格式已核实和已提取正文，没有回执就留空。参数、令牌、内部路径及敏感查询先脱敏。不得编造或把路径自报当作主机回执。

## 交付核对

图册从简到详。样品记录与引用可打开核对，检索式、下载、派发和取证顺序统一放在工作报告附录。输出为本地私有文件。校验只能检查结构、出处范围和部分逻辑，不能证明引文支持判断；须逐项检查原文条件、样品归属、访问层级、反证与更正。原文摘记若只支持某一环节，不要延伸为整条路径已成立。

## 期刊简报图录组件（doc_blocks.json）

当需要为 `brief.html` / `brief.pdf` 补充专题定量图表或结构化对照表时，在轮次目录编写 `doc_blocks.json` 并运行 `python3 scripts/workflow.py brief-html "$RUN" --blocks doc_blocks.json`（可选 `--pdf`）。Agent 只需填写结构化 JSON，排版、配色与矢量绘制由 `scripts/doc_render.py` 确定性完成。

顶层结构：`{"title": "可选定制标题", "kicker": "可选眉题", "evidence_note": "可选证据边界说明", "safety_note": "可选实验安全红线", "sections": [...]}`。每个 section 含 `id`、`title`、`intro`（可选）与 `blocks` 数组，支持以下组件类型：

- `layers`：全组分或结构分层列表。`{"type": "layers", "items": [{"index": "01", "title": "...", "body": "..."}]}`。
- `academic-table`：学术三线表（跨页重复表头，数值右对齐等宽）。`{"type": "academic-table", "title": "表 1 ...", "columns": [{"key": "name", "label": "指标", "numeric": false}], "rows": [{"name": "..."}], "note": "表注"}`。
- `small-multiples-spectrum`：小倍数棒状谱图对比（带可切换诊断窗口）。`{"type": "small-multiples-spectrum", "title": "图 1 ...", "x_range": [35, 195], "x_ticks": [40, 80, 120, 160], "windows": [{"label": "m/z 108", "start": 104, "end": 112}], "stats": [{"label": "...", "value": "...", "sub": "...", "tone": "blue|red|teal"}], "panels": [{"title": "...", "subtitle": "...", "role": "...", "role_tone": "blue|amber|muted", "summary": "...", "color": "#1d4ed8", "peaks": [{"x": 185, "y": 100, "diagnostic": false, "label": "185"}]}], "caption": "...", "source": "..."}`。
- `stage-flow`：多阶段响应或工艺流程图（含色斑圆点与实/虚线箭头）。`{"type": "stage-flow", "title": "图 2 ...", "width": 800, "height": 296, "nodes": [{"id": "n0", "x": 72, "y": 166, "r": 32, "title": "...", "sub": "...", "fill": ["#faf8f3", "#ece7dc", "#d8d1c3"], "stroke": "#d8d2c5"}], "edges": [{"from": "n0", "to": "n1", "label": "...", "sub": "...", "style": "solid|dashed", "tone": "accent|muted|amber|blue", "curve": 0}], "caption": "..."}`。
- `grouped-bar`：分组横向条形图。`{"type": "grouped-bar", "title": "图 3 ...", "unit": "%", "items": [{"label": "...", "value": 85.2, "tone": "accent|blue|amber|red|muted", "note": "..."}], "caption": "..."}`。
- `evidence-bar`：证据深度构成条。`{"type": "evidence-bar", "title": "...", "items": [{"label": "full_text", "count": 12, "tone": "accent"}], "caption": "..."}`。
- `callout`：低饱和柔和底色重点提示块。`{"type": "callout", "tone": "info|safety", "title": "...", "body": "..."}`。
