"""Render a private, standalone research atlas without changing a sealed run."""
import argparse
import json
import re
import sys
from html import escape
from math import isfinite
from pathlib import Path
from urllib.parse import urlsplit

import research_data as rd
from research_data import require
import workflow

KINDS = {"reported": "原条件记录", "analogy": "跨体系类比", "inferred": "推断",
         "conflict": "存在差异", "unknown": "待核"}
MATCH = {"consistent": "相符", "partial": "部分相符", "conflict": "有差异", "unknown": "待核"}
ACCESS = {"full_text": "全文", "abstract": "摘要", "full_text_excerpt": "正文片段",
          "search_snippet": "检索片段", "metadata": "题录"}
EVENT = {"search": "检索", "access": "访问", "download": "下载", "parsed": "解析",
         "failed": "失败", "trace": "证据流转"}


def archive(run):
    workflow.verify(run)
    report = rd.load_json(run / "report.json")
    plan = workflow.read_plan(run)
    paths = rd.path_indexes(report)
    corrections = report["review"].get("evidence_corrections", [])
    access = {x["evidence_id"]: x["access"] for x in corrections}
    records = {}
    for x in plan["state"]["data"]["records"]:
        if x["use"] == "planning":
            continue
        sample = x["kind"] not in ("target", "constraint") and x["status"] == "confirmed"
        value = f" {x['value']} {x.get('unit', '')}" if "value" in x else ""
        records[x["id"]] = dict(id=x["id"], sample=x["sample"], text=x["text"] + value,
            kind="sample" if sample else "lead", source=x["source"], status=x["status"],
            limits=[*x.get("conditions", []), x.get("method"), x.get("detection_limit"), x.get("uncertainty"), x.get("audit")],
            value=x.get("value"), unit=x.get("unit"), conditions=x.get("conditions", []))
    for k, e in paths["evidence"].items():
        require(k not in records, f"样品和摘记编号重名 {k}")
        src = paths["sources"][e["source_id"]]
        level = access.get(k, e["access"])
        records[k] = dict(id=k, kind="lead" if level in ("metadata", "search_snippet") else "document",
            source=src["title"], text=e["statement"], url=src.get("url"),
            status=f"{e['source_id']} · {ACCESS[level]} · {e['locator']}",
            limits=e["conditions"] + e["limitations"])
    return report, plan, records, rd.index(report["fused_candidates"], "融合候选")


def validate(spec, records, candidates, report=None):
    """References are checked against one project version, never resolved by text similarity."""
    rd.check_schema(spec, "views")
    require(not records.keys() & candidates.keys(), "记录与候选 ID 重复")
    if report is not None:
        require("records" not in spec and "candidates" not in spec, "正式轮次不能替换原记录与候选")
    else:
        require(records and candidates and not spec.get("events"), "独立简析需要本地记录和候选，不记录执行事件")
    changed = (report or {}).get("review", {}).get("evidence_link_corrections", [])

    def check(row, kinds=None):
        rd.check_references(row["refs"], records, "图册")
        if kinds:
            for key in row["refs"]:
                require(records[key]["kind"] in kinds, f"{key} 的来源类型不能支持此处的标注")
        for correction in changed:
            target = row.get("candidate")
            if not target or correction["target_id"] not in [target, *candidates[target].get("members", [])]:
                continue
            if correction["evidence_id"] not in row["refs"]:
                continue
            if correction["role"] == "irrelevant":
                require(False, "请移除复核已标无关的摘记，改引适用的依据")
            if correction["role"] == "counter":
                require(row.get("status", row.get("kind")) not in {"consistent", "reported"},
                        "不能把复核反证写成直接支持")

    names = set()
    for stage in spec.get("stages", []):
        check(stage, {"sample"})
        names.update(records[k]["sample"] for k in stage["refs"])
        seen = set()
        for entry in stage["comparisons"]:
            k = entry["candidate"]
            require(k in candidates and k not in seen, f"阶段候选缺失或重复 {k}")
            seen.add(k)
            check(entry, None if entry["status"] == "unknown" else {"sample", "document"})
            if entry["status"] == "consistent":
                require(all(records[r]["kind"] != "sample" or records[r]["sample"] in names for r in entry["refs"]),
                        "另一试样只可作对照，不能直接判相符")
    require(len(names) <= 1, "同一阶段序列不能拼接不同样品")
    steps = [s for route in spec.get("processes", []) for s in route["steps"]]
    for row in spec.get("interactions", []) + steps:
        if "from" in row:
            require(row["from"].strip() != row["to"].strip(), "作用双方必须不同")
        check(row, {"sample", "document"} if row["kind"] in {"reported", "analogy", "conflict"} else None)
    for series in spec.get("series", []):
        last = None
        for pt in series["points"]:
            src = records.get(pt["ref"])
            require(src and src["kind"] == "sample" and series["sample"] == src["sample"],
                    "定量点必须对应同一样品的实际记录")
            require(isfinite(pt["x"]) and isfinite(pt["y"]) and (last is None or pt["x"] > last),
                    "定量坐标必须有限且横轴严格递增")
            require(src.get("value") == pt["y"] and series["y_unit"] == src.get("unit"),
                    "纵轴缺实测值或单位与输入不一致")
            expected = f'{series["x"]}={pt["x"]} {series["x_unit"]}'
            pattern = re.escape(series["x"]) + r"\s*=\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*" + re.escape(series["x_unit"])
            require(any((match := re.fullmatch(pattern, s.strip())) and float(match[1]) == pt["x"]
                        for s in src.get("conditions", [])), "横轴缺实测条件 " + expected)
            last = pt["x"]
    dates = []
    for row in spec.get("history", []):
        check(row, {"document"})
        dates.append(row["date"])
    require(dates == sorted(dates), "技术演变记录日期乱序")
    for event in spec.get("events", []):
        route = report["paths"].get(event["path"])
        require(route, "未知调查分支")
        if "source_id" in event:
            require(any(x["id"] == event["source_id"] for x in route["sources"]), "回执来源不属于该分支")


def h(value):
    return escape(str(value))


def text(values):
    return " · ".join(h(x) for x in values if x is not None and x != "")


def refs(keys):
    return " ".join(f'<a class="ref" href="#ref-{h(k)}">{h(k)}</a>' for k in keys)


def details(title, body):
    return f"<details><summary>{h(title)}</summary>{body}</details>"


def table(head, rows, responsive=False):
    css = "scroll stage-table" if responsive else "scroll"
    def cell(i, value):
        label = f' data-label="{h(head[i])}"' if responsive else ""
        return f"<td{label}>{value}</td>"
    return (f'<div class="{css}"><table><thead><tr>' + "".join(f"<th>{h(x)}</th>" for x in head) +
            "</tr></thead><tbody>" + "".join("<tr>" + "".join(cell(i, x) for i, x in enumerate(row))
            + "</tr>" for row in rows) + "</tbody></table></div>")


def stages(rows, candidates):
    keys = list(dict.fromkeys(x["candidate"] for row in rows for x in row["comparisons"]))
    body = []
    for i, row in enumerate(rows, 1):
        data = {x["candidate"]: x for x in row["comparisons"]}
        cells = [f'<b>{i}　{h(row["label"])}</b>', h(row["observed"]) + refs(row["refs"])]
        for k in keys:
            if k not in data:
                cells.append('<small>未评</small>')
                continue
            x = data[k]
            cells.append(f'<b class="{x["status"]}">{MATCH[x["status"]]}</b><br>{h(x["reason"])} '
                         + refs(x["refs"]))
        body.append(cells)
    return ('<p class="sub">按实际先后排列，行距不表示持续时间。空项不作反证。</p>' +
            table(["阶段", "样品观察"] + [candidates[k]["label"] for k in keys], body, responsive=True))


def step(row):
    kind = row["kind"]
    return (f'<strong class="{kind}">{KINDS[kind]}</strong>　{h(row["action"])} '
            f'{refs(row["refs"])}<small>{h(row["limit"])}</small>')


def lanes(rows):
    actors = list(dict.fromkeys(x[k] for x in rows for k in ("from", "to")))
    total = len(actors)
    head = "".join(f"<b>{h(x)}</b>" for x in actors)
    parts = [f'<div class="scroll"><div class="lanes" style="--n:{total}"><div class="actors">{head}</div>']
    for i, x in enumerate(rows, 1):
        a, b = [actors.index(x[k]) for k in ("from", "to")]
        left, right = sorted((a, b))
        parts.append(f'<div class="lane {x["kind"]}"><i class="{"reverse" if a>b else "forward"}" '
                     f'style="left:{100*(left+.5)/total}%;width:{100*(right-left)/total}%"></i>'
                     f'<div><b>{i}　{h(x["from"])} → {h(x["to"])}</b>　{step(x)}</div></div>')
    return ('<p class="sub">实线为原条件记录，虚线为类比、推断或缺口，红线表示异议。'
            '每一行单独核对来源，顺序不代表实测时间或完整因果链。</p>' + "".join(parts) + "</div></div>")


def plot(series):
    pts = series["points"]
    x0, x1 = pts[0]["x"], pts[-1]["x"]
    y0, y1 = min(p["y"] for p in pts), max(p["y"] for p in pts)
    require(isfinite(x1-x0) and isfinite(y1-y0), "坐标范围溢出")
    dots = []
    for p in pts:
        x = 66 + 535 * ((p["x"]-x0)/(x1-x0))
        y = 105 if y0 == y1 else 175 - 140 * ((p["y"]-y0)/(y1-y0))
        dots.append(f'<circle cx="{x}" cy="{y}" r="4"><title>{h(p["ref"])} · {p["x"]}, {p["y"]}</title></circle>')
    ticks = [(66,201,x0),(601,201,x1),(30,105,y0)] if y0 == y1 else [
        (66,201,x0),(601,201,x1),(30,180,y0),(30,40,y1)]
    xlabel, ylabel = [f"{series[k]} ({series[k+'_unit']})" for k in ("x","y")]
    return (f'<h3>{h(series["label"])}</h3><p>{text([series["sample"],series["conditions"]])}</p>'
            f'<figure><figcaption>纵轴 {h(ylabel)}　/　横轴 {h(xlabel)}</figcaption>'
            '<svg viewBox="0 0 660 216" role="img" aria-label="原始测量点"><path d="M66 15V181H620" '
            'fill="none" stroke="#84948d"/>' + "".join(dots) +
            "".join(f'<text x="{x}" y="{y}">{v:.5g}</text>' for x,y,v in ticks) + '</svg></figure>' +
            details("查看精确读数",table([xlabel,ylabel,"记录"],[(p["x"],p["y"],refs([p["ref"]])) for p in pts])))


def source_link(record):
    title, url = h(record["source"]), record.get("url")
    if url and url.startswith(("https://", "http://")):
        try:
            parsed = urlsplit(url)
            if parsed.hostname and not parsed.username and not parsed.query and (not parsed.fragment or re.fullmatch(r"page=[1-9][0-9]*", parsed.fragment)):
                return f'<a rel="noopener noreferrer" target="_blank" href="{h(url)}">{title} ↗</a>'
        except ValueError:
            pass
    return title


def evidence(records):
    kinds = {"sample": "本样记录", "document": "资料摘记", "lead": "线索或约束"}
    parts = []
    for k, row in records.items():
        meta = text([k, kinds[row["kind"]], row.get("sample"), row.get("status")])
        if "limits" not in row and "value" in row:
            meta += " · " + text([*row.get("conditions", []), row["value"], row["unit"]])
        parts.append(f'<article id="ref-{h(k)}"><small>{meta}</small><p>{h(row["text"])}</p>'
                     f'{source_link(row)}<small>{text(row.get("limits", []))}</small></article>')
    return details(f"记录与出处　{len(records)}", "".join(parts))


def work(report, plan, spec, records):
    data = plan["state"]["data"]
    items = [f'<p>{h(report["goal"])}</p>', details("原轮次的限制与复核说明",
             "<p>" + text(report.get("limitations", [])) + "</p><p>" + h(report["review"]["details"]) + "</p>")]
    items.append(details("原始输入与用途", table(["编号", "样品", "有效记录", "状态与用途"], [
        [refs([x["id"]]) if x["id"] in records else h(x["id"]), h(x["sample"]),
         h(x["text"]), text([x["status"], x["use"]])] for x in data["records"]])))
    if report.get("intake_snapshot"):
        sn = report["intake_snapshot"]
        ev_rows = [[refs([k]) if k in records else h(k), f"v{v}"]
                   for k, v in sorted(sn.get("entry_versions", {}).items())]
        items.append(details(
            f"核对生效快照 v{sn['snapshot_version']}",
            f"<p>{text([sn.get('confirmed_at'), sn.get('channel'), sn['snapshot_sha256'][:12]])}</p>"
            + (table(["条目", "确认版本"], ev_rows) if ev_rows else ""),
        ))
    if report.get("premise_checks"):
        items.append(details("关键前提复核", table(["候选", "分级", "关键前提", "撤去前提后", "独立依据"], [
            [h(p["candidate_id"]), h(p["tier"]), refs(p["key_premise_ids"]),
             h(p["without_premise_outcome"]), text(p["independent_sources"]) or "无"]
            for p in report["premise_checks"]])))
    if report.get("invalidated_entries"):
        items.append(details("失效与更正记录", table(["条目", "原因", "受影响分支", "保留文献"], [
            [h(x["entry_id"]), h(x["reason"]), text(x.get("affected_routes", [])) or "无",
             text(x.get("retained_literature_ids", [])) or "无"]
            for x in report["invalidated_entries"]])))
    items.append(details("拆分依据", table(["问题", "线索", "拆分理由", "任务"], [
        [h(x["id"]), text(x["inputs"]), h(x["reason"]), h(x.get("task", "见分支"))] for x in data["questions"]])))
    for k, path in report["paths"].items():
        route = plan["routes"][k]
        body = (f'<p>主线索　{text(route["primary"])}　辅助　{text(route["assist"]) or "无"}</p>'
                f'<p>{text(route["tasks"])}</p><small>停止原因　{h(path["stop_reason"])}</small>'
                f'<small>缺口　{text(path["gaps"])}</small>')
        if path["queries"]:
            body += table(["日期与工具", "检索式", "结果"], [
                [text([q["date"], q["tool"]]), h(q["query"]), h(q["outcome"])] for q in path["queries"]])
        if path["sources"]:
            body += table(["来源", "资料", "摘记"], [
                [h(s["id"]), source_link(dict(source=s["title"], url=s.get("url"))),
                 refs([e["id"] for e in path["evidence"] if e["source_id"] == s["id"]])]
                for s in path["sources"]])
        if route.get("parents"):
            body = "<p>定向追查，自上游继承　" + text(route["parents"]) + "</p>" + body
        items.append(details(f'{k}　{"、".join(path["input_summary"])}　·　{path["status"]}', body))
    for i, batch in enumerate(plan.get("batches", []), 1):
        items.append(details(f"第 {i} 批追查决定", table(["状态","上游","触发","判断价值"], [
            [h(r["action"]), text(r["refs"]), h(r["reason"]), h(r["impact"])] for r in batch["items"]])))
    if spec.get("events"):
        items.append(details("检索与文件回执", table(["记录时刻", "分支与来源", "操作", "内容", "回执定位"], [
            [h(e.get("time", "未记录")), text([e["path"], e.get("source_id")]), EVENT[e["kind"]],
             h(e["detail"]), h(e["receipt"])] for e in spec["events"]])))
    else:
        items.append("<p>未附操作回执。来源清单不能证明下载或解析成功。</p>")
    return details("工作附录　·　输入、拆分、检索与取证", "".join(items))


def render(spec, records, candidates, report=None, plan=None):
    validate(spec, records, candidates, report)
    mode = "独立简析　·　仅据所附材料"
    if report:
        isolation = report["isolation"]["mode"]
        review = report.get("review_mode", report["review"]["status"])
        mode = "归档重读　·　" + {"isolated": "派发回执已核对", "degraded": "路径隔离受限",
                              "single_path": "单路径"}.get(isolation, isolation)
        mode += "　·　" + {"degraded": "复核受限", "not_started": "未执行复核", "unverified": "复核独立性未核实", "independent": "复核回执已核对"}.get(review, review)
    blocks = [f'<header><small>材料响应研究　 /　 {h(mode)}</small><h1>{h(spec["title"])}</h1>'
              f'<p>{h(spec["summary"])}</p></header>',
              f'<aside><b>优先核对</b><div>{h(spec["next"])}</div></aside>']

    def section(title, body):
        blocks.append(f'<section><h2>{title}</h2>{body}</section>')

    if spec.get("summary_refs"):
        rd.check_references(spec["summary_refs"], records, "摘要")
        blocks.insert(1, '<p class="sub">相关记录　' + refs(spec["summary_refs"]) + '</p>')
    if spec.get("stages"):
        section("各阶段能解释到哪里", stages(spec["stages"], candidates))
    if spec.get("interactions"):
        section("组分与环境的作用", lanes(spec["interactions"]))
    if spec.get("processes"):
        section("制法对照", table(["路线", "工序及适用范围"], [
            [h(route["route"]), "<ol>" + "".join(f'<li>{step(x)}</li>' for x in route["steps"]) + "</ol>"]
            for route in spec["processes"]]))
    if spec.get("series"):
        section("实测数据", "".join(plot(s) for s in spec["series"]))
    if spec.get("history"):
        section("技术演变", table(["日期", "变化", "关联依据"], [
            [h(x["date"]), h(x["change"]), h(x["basis"]) + refs(x["refs"])] for x in spec["history"]]))
    if report:
        tiers = {"priority": "优先", "conditional": "有条件", "insufficient": "证据不足", "excluded": "排除"}
        body = []
        for item in report["screening"]:
            k = item["candidate_id"]
            body.append([text([k, candidates[k]["label"]]), h(tiers.get(item["tier"], item["tier"])),
                         h(item["reason"]) + refs(item["evidence_ids"]),
                         h(item["counterargument"]), h(item.get("next_check", "未指定"))])
        blocks.append(details(f"归档原判断　·　全部 {len(candidates)} 项候选",
            '<p>以下保留原报告措辞与分级，未经本次重新验证。</p>' +
            table(["候选", "原分级", "理由及相关摘记", "反证", "核对方向"], body)))
    else:
        blocks.append(details("备选解释", table(["编号", "说明"],
                       [[h(k), h(row["label"])] for k, row in candidates.items()])))
    blocks.append(evidence(records))
    if report:
        blocks.append(work(report, plan, spec, records))
    layout = (rd.SCHEMA_ROOT / "views.html").read_text(encoding="utf-8")
    start, end = layout.split("@@BODY@@")
    return start.replace("@@TITLE@@", h(spec["title"])) + "\n".join(blocks) + end


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path)
    parser.add_argument("--spec", type=Path)
    parser.add_argument("--catalog", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    try:
        require(args.spec or args.run, "需要 --spec 或 --run")
        report = plan = None
        if args.run:
            report, plan, records, candidates = archive(args.run)
        if args.catalog:
            require(args.run and not args.spec and not args.out, "--catalog 只与 --run 合用")
            print(json.dumps(dict(records=list(records.values()),
                candidates=[dict(id=k, label=v["label"]) for k,v in candidates.items()]), ensure_ascii=False))
            return
        require(args.out and args.out.suffix.lower() == ".html", "请指定新的 --out 文件，扩展名为 .html")
        if args.spec:
            spec = rd.load_json(args.spec)
            rd.check_schema(spec, "views")
        else:
            spec = dict(title="归档研究摘要", summary=report["summary"],
                        next=" ".join(report["validation_directions"]) or "原轮次未指定")
        if not report:
            records = rd.index(spec.get("records", []), "记录")
            candidates = rd.index(spec.get("candidates", []), "候选")
        page = render(spec, records, candidates, report, plan)
        for i, row in enumerate(spec.get("stages", []), 1):
            if re.search(r"随后|继而|接着|之后又|先.{1,40}再|[，；。].{0,12}后[又再]?[^，；。]+|then |followed by ",
                         row["observed"], re.I):
                print(f"请复查第 {i} 行是否含多个连续状态。如有，请分行后重新生成。", file=sys.stderr)
        with args.out.open("x", encoding="utf-8") as output:
            output.write(page)
    except (ValueError, OSError, OverflowError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()

