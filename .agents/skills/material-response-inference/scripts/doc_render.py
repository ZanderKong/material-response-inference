#!/usr/bin/env python3
"""Deterministic journal-monograph HTML + PDF renderer for material-response-inference.

Renders a validated run's `report.json` (plus optional `doc_blocks.json` structured
figures/tables) into a single-file offline `brief.html` and optional headless-Chrome
`brief.pdf`. Scientific findings and evidence boundaries stay in the brief; operational
telemetry (model tiers, query counts, wall-clock timings) lives in `metrics.py`.
"""
import argparse
from collections import Counter
import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
CSS_PATH = ASSETS_DIR / "brief-journal.css"

TONE_COLORS = {
    "accent": "#1e4d45",
    "teal": "#1e4d45",
    "blue": "#1d4ed8",
    "amber": "#b45309",
    "red": "#b42318",
    "muted": "#64748b",
}

ACCESS_LABELS = {
    "full_text": ("全文核验", "#1e4d45"),
    "section": ("关键章节", "#2563eb"),
    "abstract": ("摘要级", "#b45309"),
    "metadata": ("题录元数据", "#94a3b8"),
    "search_snippet": ("检索片段", "#cbd5e1"),
}

ENUM_SPLIT_RE = re.compile(
    r"(?:(?<=^)|(?<=[；;。：\n\s]))"
    r"(?:（([0-9一二三四五六七八九十]{1,2})）|\(([0-9]{1,2})\)|([①②③④⑤⑥⑦⑧⑨⑩]))"
)


def esc(value):
    return html.escape(str(value if value is not None else ""))


def format_prose_html(text, *, lead=False):
    """Render prose paragraphs, automatically splitting dense enumerated sequences into clean list items."""
    raw = str(text or "").strip()
    if not raw:
        return ""
    matches = list(ENUM_SPLIT_RE.finditer(raw))
    if len(matches) < 2:
        cls = ' class="lead"' if lead else ""
        return f"<p{cls}>{esc(raw)}</p>"

    parts = []
    prefix = raw[: matches[0].start()].strip(" ；;：:")
    if prefix:
        cls = ' class="lead"' if lead else ""
        parts.append(f"<p{cls}>{esc(prefix)}</p>")

    items = []
    for idx, match in enumerate(matches):
        token = match.group(1) or match.group(2) or match.group(3) or str(idx + 1)
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(raw)
        body = raw[start:end].strip(" ；;")
        if body:
            label = token if token in "①②③④⑤⑥⑦⑧⑨⑩" else f"({token})"
            items.append(
                f'<li><span class="enum-num">{esc(label)}</span><span>{esc(body)}</span></li>'
            )
    if items:
        parts.append(f'<ol class="enum-list">{"".join(items)}</ol>')
    return "".join(parts)


def tier_badge(tier):
    mapping = {
        "priority": ("优先验证", "t-priority"),
        "conditional": ("条件待核", "t-conditional"),
        "insufficient": ("依据不足", "t-muted"),
        "excluded": ("已排除", "t-muted"),
    }
    label, cls = mapping.get(tier, (tier or "—", "t-muted"))
    return f'<span class="tier {cls}">{esc(label)}</span>'


def render_callout(block):
    tone = "safety" if block.get("tone") == "safety" else "info"
    title = block.get("title", "")
    body = block.get("body", "")
    head = f"<strong>{esc(title)}：</strong>" if title else ""
    return f'<div class="callout {tone}">{head}{esc(body)}</div>'


def render_layers(block):
    rows = []
    for idx, item in enumerate(block.get("items", []), 1):
        code = item.get("index") or f"{idx:02d}"
        rows.append(
            f"<dt><span>{esc(code)}</span>{esc(item.get('title', ''))}</dt>"
            f"<dd>{format_prose_html(item.get('body', ''))}</dd>"
        )
    return f'<dl class="layers">{"".join(rows)}</dl>'


def render_academic_table(block):
    title = block.get("title", "")
    columns = block.get("columns", [])
    rows = block.get("rows", [])
    note = block.get("note", "")

    ths = []
    for col in columns:
        cls = ' class="num"' if col.get("numeric") else ""
        ths.append(f"<th{cls}>{esc(col.get('label', col.get('key', '')))}</th>")

    trs = []
    for row in rows:
        tds = []
        for col in columns:
            key = col.get("key", "")
            val = row.get(key, "")
            classes = []
            if col.get("numeric"):
                classes.append("num")
            if col.get("mono"):
                classes.append("mono-id")
            if col.get("emphasis"):
                classes.append("col-title")
            cls_attr = f' class="{" ".join(classes)}"' if classes else ""
            tds.append(f"<td{cls_attr}>{esc(val)}</td>")
        trs.append(f"<tr>{''.join(tds)}</tr>")

    title_html = f'<div class="tbl-title">{esc(title)}</div>' if title else ""
    note_html = f'<div class="tbl-note">{esc(note)}</div>' if note else ""
    return (
        f'<div class="tbl-block">{title_html}'
        f'<table class="academic"><thead><tr>{"".join(ths)}</tr></thead>'
        f'<tbody>{"".join(trs)}</tbody></table>{note_html}</div>'
    )


def render_small_multiples_spectrum(block, fig_idx):
    x_min, x_max = block.get("x_range", [0, 200])
    if x_max <= x_min:
        x_max = x_min + 100
    x_ticks = block.get("x_ticks") or [
        round(x_min + (x_max - x_min) * i / 5) for i in range(6)
    ]
    windows = block.get("windows", [])
    stats = block.get("stats", [])
    panels = block.get("panels", [])

    w, h = 760, 126
    pad_l, pad_r, pad_t, pad_b = 38, 16, 22, 22
    plot_w = w - pad_l - pad_r
    plot_h = h - pad_t - pad_b

    def x_pos(val):
        return pad_l + (float(val) - x_min) / (x_max - x_min) * plot_w

    def y_pos(pct):
        return pad_t + plot_h * (1.0 - float(pct) / 112.0)

    stats_html = ""
    if stats:
        cards = []
        for st in stats:
            tone_cls = f"c-{st.get('tone', 'teal')}"
            cards.append(
                f'<div><div class="fstat-label">{esc(st.get("label", ""))}</div>'
                f'<div class="fstat-val {tone_cls}">{esc(st.get("value", ""))}</div>'
                f'<div class="fstat-sub">{esc(st.get("sub", ""))}</div></div>'
            )
        stats_html = f'<div class="fig-stats">{"".join(cards)}</div>'

    panel_htmls = []
    for panel in panels:
        color = panel.get("color", "#1d4ed8")
        lines = []
        for pct in (0, 50, 100):
            yy = y_pos(pct)
            stroke = "#9ca3af" if pct == 0 else "#f1f0ec"
            lines.append(
                f'<line x1="{pad_l}" y1="{yy:.1f}" x2="{w - pad_r}" y2="{yy:.1f}" '
                f'stroke="{stroke}" stroke-width="0.9"/>'
            )
            lines.append(
                f'<text x="{pad_l - 7}" y="{yy + 3.2:.1f}" text-anchor="end" '
                f'font-size="9.5" fill="#9ca3af">{pct}%</text>'
            )

        if windows:
            lines.append('<g class="diag-band">')
            for win in windows:
                x1, x2 = x_pos(win["start"]), x_pos(win["end"])
                lines.append(
                    f'<rect x="{x1:.1f}" y="{pad_t}" width="{max(2.0, x2 - x1):.1f}" '
                    f'height="{plot_h}" fill="#fde8e7" opacity="0.72"/>'
                )
                if win.get("label"):
                    lines.append(
                        f'<text x="{(x1 + x2) / 2:.1f}" y="{pad_t - 6}" text-anchor="middle" '
                        f'font-size="9" font-weight="600" fill="#b42318">{esc(win["label"])}</text>'
                    )
            lines.append("</g>")

        y0 = y_pos(0)
        for pk in panel.get("peaks", []):
            xx = x_pos(pk["x"])
            yy = y_pos(pk["y"])
            is_diag = bool(pk.get("diagnostic"))
            st = "#c92a2a" if is_diag else color
            sw = 2.1 if is_diag or float(pk["y"]) >= 95 else 1.25
            lines.append(
                f'<line x1="{xx:.1f}" y1="{y0:.1f}" x2="{xx:.1f}" y2="{yy:.1f}" '
                f'stroke="{st}" stroke-width="{sw}" stroke-linecap="round"/>'
            )
            if pk.get("label"):
                ly = max(pad_t + 10, yy - 5)
                fill = "#b42318" if is_diag else "#374151"
                fw = "600" if is_diag else "400"
                lines.append(
                    f'<text x="{xx:.1f}" y="{ly:.1f}" text-anchor="middle" '
                    f'font-size="9.5" font-weight="{fw}" fill="{fill}">{esc(pk["label"])}</text>'
                )

        for tick in x_ticks:
            xx = x_pos(tick)
            lines.append(
                f'<line x1="{xx:.1f}" y1="{y0:.1f}" x2="{xx:.1f}" y2="{y0 + 3.5:.1f}" '
                f'stroke="#9ca3af" stroke-width="0.9"/>'
            )
            lines.append(
                f'<text x="{xx:.1f}" y="{y0 + 14:.1f}" text-anchor="middle" '
                f'font-size="9.5" fill="#7c8480">{esc(tick)}</text>'
            )

        svg = (
            f'<svg viewBox="0 0 {w} {h}" width="100%" role="img" '
            f'aria-label="{esc(panel.get("title", ""))}">{"".join(lines)}</svg>'
        )
        role_cls = f"role-{panel.get('role_tone', 'muted')}"
        summary_html = (
            f'<div class="sm-vals">{esc(panel.get("summary", ""))}</div>'
            if panel.get("summary")
            else ""
        )
        panel_htmls.append(
            f'<div class="sm-row"><div class="sm-head"><div class="sm-left">'
            f'<span class="sm-name">{esc(panel.get("title", ""))}</span>'
            f'<span class="sm-sub">{esc(panel.get("subtitle", ""))}</span>'
            f'<span class="sm-role {role_cls}">{esc(panel.get("role", ""))}</span>'
            f"</div>{summary_html}</div>{svg}</div>"
        )

    fig_id = f"fig-spec-{fig_idx}"
    toggle_btn = (
        f'<button class="toggle-text" onclick="toggleDiag(\'{fig_id}\')">切换诊断窗口</button>'
        if windows
        else ""
    )
    bar_html = (
        f'<div class="fig-bar"><div class="legend-items">'
        f'<span><i class="leg-dot" style="background:#fde8e7;border:1px solid #f5b5b0"></i>诊断窗口</span>'
        f"</div>{toggle_btn}</div>"
        if windows
        else ""
    )
    cap_html = f"<figcaption>{esc(block['caption'])}</figcaption>" if block.get("caption") else ""
    src_html = f'<div class="fig-src">{esc(block["source"])}</div>' if block.get("source") else ""
    return (
        f'<figure class="fig" id="{fig_id}">'
        f'<div class="fig-hed">{esc(block.get("title", ""))}</div>'
        f"{stats_html}{bar_html}{''.join(panel_htmls)}{cap_html}{src_html}</figure>"
    )


def render_stage_flow(block, fig_idx):
    w = int(block.get("width", 800))
    h = int(block.get("height", 280))
    nodes = block.get("nodes", [])
    edges = block.get("edges", [])
    node_map = {n["id"]: n for n in nodes if "id" in n}

    defs = []
    for tone_key, color in TONE_COLORS.items():
        defs.append(
            f'<marker id="arr-{fig_idx}-{tone_key}" viewBox="0 0 10 10" refX="8" refY="5" '
            f'markerWidth="6" markerHeight="6" orient="auto-start-reverse">'
            f'<path d="M 0 1.2 L 10 5 L 0 8.8 z" fill="{color}"/></marker>'
        )

    node_svgs = []
    for idx, n in enumerate(nodes):
        gid = f"sw-{fig_idx}-{idx}"
        fills = n.get("fill") or ["#faf8f3", "#ece7dc", "#d8d1c3"]
        c0 = fills[0]
        c1 = fills[1] if len(fills) > 1 else c0
        c2 = fills[2] if len(fills) > 2 else c1
        defs.append(
            f'<radialGradient id="{gid}" cx="38%" cy="35%" r="65%">'
            f'<stop offset="0%" stop-color="{esc(c0)}"/>'
            f'<stop offset="68%" stop-color="{esc(c1)}"/>'
            f'<stop offset="100%" stop-color="{esc(c2)}"/>'
            f"</radialGradient>"
        )
        cx, cy, r = float(n.get("x", 80)), float(n.get("y", 140)), float(n.get("r", 30))
        stroke = n.get("stroke", "#d8d2c5")
        node_svgs.append(
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="url(#{gid})" '
            f'stroke="{esc(stroke)}" stroke-width="1"/>'
        )
        if n.get("title"):
            node_svgs.append(
                f'<text x="{cx:.1f}" y="{cy - r - 10:.1f}" text-anchor="middle" '
                f'font-size="11.5" font-weight="600" fill="#141817">{esc(n["title"])}</text>'
            )
        if n.get("sub"):
            node_svgs.append(
                f'<text x="{cx:.1f}" y="{cy + r + 16:.1f}" text-anchor="middle" '
                f'font-size="10.2" fill="#6b7280">{esc(n["sub"])}</text>'
            )

    edge_svgs = []
    for e in edges:
        src = node_map.get(e.get("from"))
        dst = node_map.get(e.get("to"))
        if not src or not dst:
            continue
        x1, y1, r1 = float(src["x"]), float(src["y"]), float(src.get("r", 30))
        x2, y2, r2 = float(dst["x"]), float(dst["y"]), float(dst.get("r", 30))
        dx, dy = x2 - x1, y2 - y1
        dist = max((dx * dx + dy * dy) ** 0.5, 1.0)
        sx, sy = x1 + dx / dist * (r1 + 5), y1 + dy / dist * (r1 + 5)
        ex, ey = x2 - dx / dist * (r2 + 7), y2 - dy / dist * (r2 + 7)
        curve = float(e.get("curve", 0))
        mx, my = (sx + ex) / 2 - dy / dist * curve, (sy + ey) / 2 + dx / dist * curve
        tone = e.get("tone", "accent")
        if tone not in TONE_COLORS:
            tone = "accent"
        color = TONE_COLORS[tone]
        dash = ' stroke-dasharray="4.5,4"' if e.get("style") == "dashed" else ""
        edge_svgs.append(
            f'<path d="M {sx:.1f} {sy:.1f} Q {mx:.1f} {my:.1f} {ex:.1f} {ey:.1f}" '
            f'fill="none" stroke="{color}" stroke-width="1.7"{dash} '
            f'marker-end="url(#arr-{fig_idx}-{tone})"/>'
        )
        lx, ly = (sx + 2 * mx + ex) / 4, (sy + 2 * my + ey) / 4
        if e.get("label"):
            edge_svgs.append(
                f'<text x="{lx:.1f}" y="{ly - 6:.1f}" text-anchor="middle" '
                f'font-size="10.8" font-weight="600" fill="{color}">{esc(e["label"])}</text>'
            )
        if e.get("sub"):
            edge_svgs.append(
                f'<text x="{lx:.1f}" y="{ly + 9:.1f}" text-anchor="middle" '
                f'font-size="9.8" fill="#6b7280">{esc(e["sub"])}</text>'
            )

    svg = (
        f'<svg viewBox="0 0 {w} {h}" width="100%" role="img" '
        f'aria-label="{esc(block.get("title", ""))}">'
        f"<defs>{''.join(defs)}</defs>{''.join(edge_svgs)}{''.join(node_svgs)}</svg>"
    )
    cap = f"<figcaption>{esc(block['caption'])}</figcaption>" if block.get("caption") else ""
    return (
        f'<figure class="fig"><div class="fig-hed">{esc(block.get("title", ""))}</div>'
        f"{svg}{cap}</figure>"
    )


def render_grouped_bar(block):
    items = block.get("items", [])
    unit = block.get("unit", "")
    max_val = max([float(it.get("value", 0)) for it in items] or [1.0])
    if max_val <= 0:
        max_val = 1.0
    row_h = 34
    w = 760
    h = max(60, len(items) * row_h + 18)
    label_w = 210
    bar_max_w = 420

    parts = []
    for idx, it in enumerate(items):
        y = 12 + idx * row_h
        val = float(it.get("value", 0))
        bw = max(2.0, (val / max_val) * bar_max_w)
        color = TONE_COLORS.get(it.get("tone", "accent"), "#1e4d45")
        parts.append(
            f'<text x="{label_w - 10}" y="{y + 15}" text-anchor="end" '
            f'font-size="12" fill="#161b19">{esc(it.get("label", ""))}</text>'
        )
        parts.append(
            f'<rect x="{label_w}" y="{y + 4}" width="{bw:.1f}" height="14" rx="2" fill="{color}"/>'
        )
        val_txt = f"{val:g}{unit}"
        note = f" · {it['note']}" if it.get("note") else ""
        parts.append(
            f'<text x="{label_w + bw + 8:.1f}" y="{y + 15}" font-size="11.5" '
            f'font-family="ui-monospace, Menlo, monospace" fill="#3d4643">{esc(val_txt + note)}</text>'
        )
    svg = (
        f'<svg viewBox="0 0 {w} {h}" width="100%" role="img" '
        f'aria-label="{esc(block.get("title", ""))}">{"".join(parts)}</svg>'
    )
    cap = f"<figcaption>{esc(block['caption'])}</figcaption>" if block.get("caption") else ""
    return (
        f'<figure class="fig"><div class="fig-hed">{esc(block.get("title", ""))}</div>'
        f"{svg}{cap}</figure>"
    )


def render_evidence_bar(block):
    items = [it for it in block.get("items", []) if int(it.get("count", 0)) > 0]
    total = sum(int(it["count"]) for it in items)
    if total <= 0:
        return ""
    w, h = 760, 56
    bar_x, bar_y, bar_w, bar_h = 0, 8, 760, 14
    rects = []
    cursor = bar_x
    legend = []
    for it in items:
        cnt = int(it["count"])
        seg_w = (cnt / total) * bar_w
        color = it.get("color") or TONE_COLORS.get(it.get("tone", "accent"), "#1e4d45")
        rects.append(
            f'<rect x="{cursor:.1f}" y="{bar_y}" width="{max(1.5, seg_w):.1f}" '
            f'height="{bar_h}" fill="{esc(color)}"/>'
        )
        cursor += seg_w
        pct = cnt / total * 100.0
        legend.append(
            f'<span><i class="leg-dot" style="background:{esc(color)}"></i>'
            f'{esc(it.get("label", ""))} <b>{cnt}</b> ({pct:.0f}%)</span>'
        )
    svg = f'<svg viewBox="0 0 {w} 28" width="100%" role="img" aria-label="证据深度构成">{"".join(rects)}</svg>'
    title_html = f'<div class="fig-hed">{esc(block.get("title", "证据深度构成"))}</div>'
    cap = f"<figcaption>{esc(block['caption'])}</figcaption>" if block.get("caption") else ""
    return (
        f'<figure class="fig">{title_html}{svg}'
        f'<div class="fig-bar" style="margin-top:8px;margin-bottom:0">'
        f'<div class="legend-items">{"".join(legend)}</div></div>{cap}</figure>'
    )


def render_custom_block(block, fig_idx):
    btype = block.get("type")
    if btype == "layers":
        return render_layers(block)
    if btype == "academic-table":
        return render_academic_table(block)
    if btype == "small-multiples-spectrum":
        return render_small_multiples_spectrum(block, fig_idx)
    if btype == "stage-flow":
        return render_stage_flow(block, fig_idx)
    if btype == "grouped-bar":
        return render_grouped_bar(block)
    if btype == "evidence-bar":
        return render_evidence_bar(block)
    if btype == "callout":
        return render_callout(block)
    if btype == "prose":
        return format_prose_html(block.get("body", ""))
    return ""


def collect_scientific_stats(report):
    """Collect strictly scientific metadata for the brief header (no operational telemetry)."""
    evidence_levels = Counter()
    source_ids = set()
    total_evidence = 0
    for pdata in report.get("paths", {}).values():
        for src in pdata.get("sources", []):
            key = src.get("url") or src.get("doi") or src.get("id")
            if key:
                source_ids.add(key)
        for ev in pdata.get("evidence", []):
            total_evidence += 1
            evidence_levels[ev.get("access", "search_snippet")] += 1

    # Apply review evidence_corrections if present
    for corr in report.get("review", {}).get("evidence_corrections", []):
        old_acc = corr.get("previous_access")
        new_acc = corr.get("access")
        if old_acc and evidence_levels[old_acc] > 0:
            evidence_levels[old_acc] -= 1
        if new_acc:
            evidence_levels[new_acc] += 1

    screening = report.get("screening", [])
    tier_counts = Counter(s.get("tier", "insufficient") for s in screening)
    snap = report.get("intake_snapshot") or {}
    snap_label = f"v{snap['snapshot_version']}" if snap.get("snapshot_version") else f"r{report.get('revision', 1)}"

    deep_count = evidence_levels.get("full_text", 0) + evidence_levels.get("section", 0)
    if total_evidence:
        depth_summary = f"深读 {deep_count}/{total_evidence}"
    else:
        depth_summary = "0 条"

    return {
        "snapshot": snap_label,
        "source_groups": len(source_ids),
        "total_evidence": total_evidence,
        "evidence_levels": dict(evidence_levels),
        "depth_summary": depth_summary,
        "total_candidates": len(screening),
        "priority_count": tier_counts.get("priority", 0),
        "conditional_count": tier_counts.get("conditional", 0),
    }


def render_brief_html(report, *, blocks=None, title=None):
    """Deterministically render `report.json` (+ optional `doc_blocks.json`) to standalone HTML."""
    blocks = blocks or {}
    css_text = CSS_PATH.read_text(encoding="utf-8") if CSS_PATH.exists() else ""
    stats = collect_scientific_stats(report)

    doc_title = (
        title
        or blocks.get("title")
        or report.get("title")
        or f"{report.get('project_name', '材料响应逆向研究')} · 研发决策简报"
    )
    kicker = blocks.get("kicker") or "Material Response Inference · Research Brief"

    cand_map = {c["id"]: c for c in report.get("fused_candidates", [])}
    blind_map = {
        j["candidate_id"]: j
        for j in report.get("review", {}).get("judgments", [])
        if isinstance(j, dict) and "candidate_id" in j
    }

    toc_links = []
    sections_html = []
    fig_counter = 0

    # Custom thematic sections from doc_blocks.json (rendered first when provided)
    for idx, sec in enumerate(blocks.get("sections", []), 1):
        sec_id = sec.get("id") or f"custom-{idx}"
        sec_title = sec.get("title") or f"专题 {idx}"
        toc_links.append((sec_id, sec_title))
        inner = []
        if sec.get("intro"):
            inner.append(format_prose_html(sec["intro"]))
        for blk in sec.get("blocks", []):
            fig_counter += 1
            inner.append(render_custom_block(blk, fig_counter))
        sections_html.append(
            f'<section id="{esc(sec_id)}"><h2>{esc(sec_title)}</h2>{"".join(inner)}</section>'
        )

    # Core section: Priority & Conditional competing candidates
    core_screening = [
        s for s in report.get("screening", [])
        if s.get("tier") in ("priority", "conditional")
    ]
    if core_screening:
        toc_links.append(("sec-candidates", "优先验证与竞争判断"))
        rows = []
        for s in core_screening:
            cid = s["candidate_id"]
            cand = cand_map.get(cid, {})
            bj = blind_map.get(cid, {})
            btier = bj.get("tier")
            bnote = (
                f'<div class="sub-tier">盲审：{tier_badge(btier)}</div>'
                if btier and btier != s.get("tier")
                else ""
            )
            rows.append(
                f'<tr>'
                f'<td class="col-id"><div class="mono-id">{esc(cid)}</div>{tier_badge(s.get("tier"))}{bnote}</td>'
                f'<td class="col-title">{esc(cand.get("label", cid))}</td>'
                f'<td>{format_prose_html(s.get("reason", ""))}</td>'
                f'<td>{esc(s.get("next_check", "—"))}</td>'
                f'</tr>'
            )
        sections_html.append(
            '<section id="sec-candidates"><h2>优先验证与竞争判断</h2>'
            '<div class="tbl-block"><table class="academic">'
            '<thead><tr><th>编号与等级</th><th>候选方案</th><th>判断依据</th><th>区分性下一步</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div></section>'
        )

    # Discriminating predictions & holdout verification
    predictions = report.get("predictions", [])
    holdout_results = report.get("holdout_results", [])
    if predictions:
        toc_links.append(("sec-predictions", "区分性预测与留出检验"))
        ho_map = {}
        for hr in holdout_results:
            ho_map.setdefault(hr.get("prediction"), []).append(
                f"{hr.get('record', '')}: {hr.get('result', '')}（{hr.get('reason', '')}）"
            )
        p_rows = []
        for idx, pred in enumerate(predictions, 1):
            p_text = pred.get("prediction") or pred.get("text") or pred.get("statement") or ""
            p_cand = ", ".join(pred.get("candidate_ids", [])) or pred.get("candidate_id", "—")
            p_ho = "；".join(ho_map.get(idx, [])) or "待实测"
            p_rows.append(
                f'<tr><td class="mono-id">#{idx}</td><td>{esc(p_cand)}</td>'
                f'<td>{esc(p_text)}</td><td>{esc(p_ho)}</td></tr>'
            )
        sections_html.append(
            '<section id="sec-predictions"><h2>区分性预测与留出检验</h2>'
            '<div class="tbl-block"><table class="academic">'
            '<thead><tr><th>序号</th><th>关联候选</th><th>可区分预测</th><th>留出/验证状态</th></tr></thead>'
            f'<tbody>{"".join(p_rows)}</tbody></table></div></section>'
        )

    # Independent blind review findings & resolutions
    findings = report.get("review", {}).get("findings", [])
    if findings:
        toc_links.append(("sec-review", "独立盲审与裁决"))
        f_rows = [
            f'<tr><td class="mono-id">{esc(f.get("id", ""))}</td>'
            f'<td>{esc(f.get("issue", ""))}</td>'
            f'<td>{esc(f.get("resolution", ""))}</td></tr>'
            for f in findings
        ]
        sections_html.append(
            '<section id="sec-review"><h2>独立盲审与裁决</h2>'
            '<div class="tbl-block"><table class="academic">'
            '<thead><tr><th>编号</th><th>盲审质疑</th><th>裁决与处置</th></tr></thead>'
            f'<tbody>{"".join(f_rows)}</tbody></table></div></section>'
        )

    # Prioritized lab validation directions
    val_dirs = report.get("validation_directions", [])
    if val_dirs:
        toc_links.append(("sec-validation", "实验室验证路线"))
        val_lis = "".join(f"<li>{esc(v)}</li>" for v in val_dirs)
        sections_html.append(
            f'<section id="sec-validation"><h2>实验室验证路线</h2>'
            f'<ol class="steps">{val_lis}</ol></section>'
        )

    # Limitations, premise checks & safety boundary
    limitations = report.get("limitations", [])
    premise_checks = report.get("premise_checks", [])
    safety_note = blocks.get("safety_note") or ""
    if limitations or premise_checks or safety_note:
        toc_links.append(("sec-boundaries", "前提核查与安全边界"))
        parts = []
        if safety_note:
            parts.append(render_callout({"tone": "safety", "title": "实验安全边界", "body": safety_note}))
        if premise_checks:
            pc_rows = [
                f'<tr><td class="mono-id">{esc(pc.get("candidate_id", "—"))}</td>'
                f'<td>{esc(pc.get("premise", ""))}</td>'
                f'<td>{esc(pc.get("if_removed", ""))}</td>'
                f'<td>{esc(pc.get("independent_basis", "—"))}</td></tr>'
                for pc in premise_checks
            ]
            parts.append(
                '<div class="tbl-block"><div class="tbl-title">关键前提敏感性核查</div>'
                '<table class="academic"><thead><tr><th>对象</th><th>依赖前提</th>'
                '<th>撤去前提后结论</th><th>独立核对依据</th></tr></thead>'
                f'<tbody>{"".join(pc_rows)}</tbody></table></div>'
            )
        if limitations:
            lim_lis = "".join(f"<li>{esc(item)}</li>" for item in limitations)
            parts.append(f'<h3>已知缺口与适用边界</h3><ul class="lims">{lim_lis}</ul>')
        sections_html.append(
            f'<section id="sec-boundaries"><h2>前提核查与安全边界</h2>{"".join(parts)}</section>'
        )

    # Collapsible appendix: full candidate index
    all_screening = report.get("screening", [])
    if all_screening:
        toc_links.append(("sec-appendix", "完整候选索引"))
        all_rows = []
        for s in all_screening:
            cid = s["candidate_id"]
            label = cand_map.get(cid, {}).get("label", cid)
            btier = blind_map.get(cid, {}).get("tier")
            all_rows.append(
                f'<tr><td class="mono-id">{esc(cid)}</td>'
                f'<td>{tier_badge(s.get("tier"))}</td>'
                f'<td>{tier_badge(btier) if btier else "—"}</td>'
                f'<td>{esc(label)}</td></tr>'
            )
        sections_html.append(
            '<section id="sec-appendix"><h2>附录</h2>'
            '<details class="app"><summary>全量融合候选索引（含依据不足与已排除项）</summary>'
            '<table class="academic"><thead><tr><th>编号</th><th>终判等级</th><th>盲审等级</th><th>候选名称</th></tr></thead>'
            f'<tbody>{"".join(all_rows)}</tbody></table></details></section>'
        )

    # Evidence-depth bar for header
    ev_bar_items = []
    for key, (label, color) in ACCESS_LABELS.items():
        cnt = stats["evidence_levels"].get(key, 0)
        if cnt > 0:
            ev_bar_items.append({"label": label, "count": cnt, "color": color})
    ev_bar_html = (
        render_evidence_bar({"title": "外部证据深度构成", "items": ev_bar_items})
        if ev_bar_items
        else ""
    )

    evidence_note = blocks.get("evidence_note") or ""
    ev_callout_html = (
        render_callout({"tone": "info", "title": "证据边界", "body": evidence_note})
        if evidence_note
        else ""
    )

    toc_html = "".join(f'<a href="#{esc(sid)}">{esc(stitle)}</a>' for sid, stitle in toc_links)

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(doc_title)}</title>
<style>
{css_text}
</style>
</head>
<body>
<div class="page">
  <nav class="toc" aria-label="目录">
    {toc_html}
    <div class="toc-ops">
      <button class="link-btn" onclick="toggleAll()">展开 / 收起附录</button>
      <button class="link-btn" onclick="window.print()">打印 / 导出 PDF</button>
    </div>
  </nav>

  <article>
    <header>
      <div class="kicker">{esc(kicker)}</div>
      <h1>{esc(doc_title)}</h1>
      <div class="meta-line">
        <span>快照<b>{esc(stats["snapshot"])}</b></span>
        <span>来源组<b>{stats["source_groups"]}</b></span>
        <span>证据深度<b>{esc(stats["depth_summary"])}</b></span>
        <span>候选<b>{stats["total_candidates"]}</b>（优先 {stats["priority_count"]} · 条件 {stats["conditional_count"]}）</span>
      </div>
      {format_prose_html(report.get("summary", ""), lead=True)}
      {ev_callout_html}
      {ev_bar_html}
    </header>
    {"".join(sections_html)}
  </article>
</div>
<script>
function toggleDiag(id) {{
  var el = document.getElementById(id);
  if (el) el.classList.toggle('hide-diag');
}}
function toggleAll() {{
  var list = document.querySelectorAll('details.app');
  var anyClosed = Array.prototype.some.call(list, function(d) {{ return !d.open; }});
  Array.prototype.forEach.call(list, function(d) {{ d.open = anyClosed; }});
}}
</script>
</body>
</html>
"""


def find_chrome_binary():
    env_bin = os.environ.get("CHROME_BIN")
    if env_bin and Path(env_bin).exists():
        return Path(env_bin)
    candidates = [
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
        Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
    ]
    for path in candidates:
        if path.exists():
            return path
    for name in ("google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def export_pdf_from_html(html_path, pdf_path):
    chrome = find_chrome_binary()
    if not chrome:
        return {
            "pdf": None,
            "pdf_status": "skipped_no_browser",
            "hint": "未检测到本机 Chrome/Chromium，可在浏览器打开 brief.html 后使用打印导出 A4 PDF。",
        }
    html_res = Path(html_path).resolve()
    pdf_res = Path(pdf_path).resolve()
    cmd = [
        str(chrome),
        "--headless",
        "--disable-gpu",
        "--no-pdf-header-footer",
        f"--print-to-pdf={pdf_res}",
        html_res.as_uri(),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0 or not pdf_res.exists():
        return {
            "pdf": None,
            "pdf_status": "failed",
            "hint": (proc.stderr or proc.stdout or "无头浏览器导出失败").strip()[:300],
        }
    return {"pdf": str(pdf_res), "pdf_status": "exported", "bytes": pdf_res.stat().st_size}


def render_run_brief(run_dir, *, blocks_path=None, out_html=None, export_pdf=False):
    run_dir = Path(run_dir)
    report_path = run_dir / "report.json"
    if not report_path.exists():
        raise FileNotFoundError(f"未找到 {report_path}")
    report = json.loads(report_path.read_text(encoding="utf-8"))

    blocks = None
    bpath = Path(blocks_path) if blocks_path else (run_dir / "doc_blocks.json")
    if bpath.exists():
        blocks = json.loads(bpath.read_text(encoding="utf-8"))

    html_text = render_brief_html(report, blocks=blocks)
    target_html = Path(out_html) if out_html else (run_dir / "brief.html")
    target_html.parent.mkdir(parents=True, exist_ok=True)
    target_html.write_text(html_text, encoding="utf-8")

    result = {
        "html": str(target_html),
        "chars": len(html_text),
        "has_blocks": blocks is not None,
    }
    if export_pdf:
        pdf_res = export_pdf_from_html(target_html, target_html.with_suffix(".pdf"))
        result.update(pdf_res)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path, help="已校验的轮次目录（含 report.json）")
    parser.add_argument("--blocks", type=Path, default=None, help="可选：专题图录组件 doc_blocks.json")
    parser.add_argument("--out", type=Path, default=None, help="输出 HTML 路径，默认 <run_dir>/brief.html")
    parser.add_argument("--pdf", action="store_true", help="调用本机无头 Chrome/Chromium 导出同源 brief.pdf")
    args = parser.parse_args()
    res = render_run_brief(args.run_dir, blocks_path=args.blocks, out_html=args.out, export_pdf=args.pdf)
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
