"""V2.2 local workflow. Research and scientific judgments remain with Codex."""
import argparse
import hashlib
import json
from pathlib import Path
import re

import research_data as rd
import project
import intake as intake_mod
import events as events_mod
import doc_render
from project import digest, once, replace_text
from research_data import check_schema, json_text, load_json, require


def parsed(file):
    raw = file.read_text(encoding="utf-8").strip()
    fence = re.fullmatch(r"```(?:json)?[ \t]*\n(.*)\n```", raw, re.S)
    value = rd.parse_json(fence[1] if fence else raw)
    require(isinstance(value, dict), f"{file.name} 须为单一 JSON 对象")
    return value


def read_plan(run):
    audit = run / "audit"
    info = load_json(audit / "plan.json")
    require(digest(info) == load_json(audit / "plan-sha256.json"), "计划摘要不符")
    state = info["state"]
    data = state["data"]
    require(info.get("policy", 1) in (1, 2, 3), "不支持的计划规则")
    planned = project.routes(data, legacy=info.get("policy", 1) == 1)
    if info.get("policy", 1) >= 2:
        for batch in info["batches"]:
            add_batch(planned["routes"], data, batch, audit)
    require(all(info[k] == v for k, v in planned.items()), "计划与允许输入不符")
    expected = {k: project.message(k, v, data["verification"]) for k, v in planned["routes"].items()}
    require(expected == info["messages"], "派发正文与规划版本不符")
    return info


def receipt(audit, key, message, *, current=False):
    record = load_json(audit / f"receipt-{key}.json")
    check_schema(record, "receipt")
    started = record["history"] != "not_started"
    require(record["message"] == (message if started else ""), f"{key} 实际派发与批准全文不符")
    verified = record["history"] == "none" and record["workspace"] == "verified" and record.get("trace") == f"events-{key}.json"
    if verified:
        events = load_json(audit / record["trace"])
        verified = (isinstance(events, dict) and events.get("exit") == 0
                    and isinstance(events.get("events"), list) and bool(events["events"])
                    and events["events"][-1].get("type") == "turn.completed"
                    and any(e.get("type") == "agent_message" for e in events["events"])
                    and all(e.get("type") in {"web_search","agent_message","reasoning","turn.completed"}
                            for e in events["events"]))
        if current:
            verified = verified and any(e["type"] == "web_search" for e in events["events"])
    return record, started, verified


def hashes(audit, keys):
    names = [f"{kind}-{key}.{suffix}" for key in keys for kind, suffix in (
        ("receipt", "json"), ("response", "txt"), ("events", "json"))
        if kind != "events" or (audit / f"events-{key}.json").exists()]
    return {name: hashlib.sha256((audit / name).read_bytes()).hexdigest() for name in names}


def archive(run, create=False):
    info = read_plan(run)
    audit = run / "audit"
    labels = info["routes"]
    for pattern, suffix in (("receipt-", ".json"), ("response-", ".txt")):
        for f in audit.glob(pattern + "*" + suffix):
            require(f.name[len(pattern):-len(suffix)] in {*labels, "review"}, "存在计划以外的派发或回复")
    paths, checks, changes = {}, {}, []
    schema = rd.load_json(rd.SCHEMA_ROOT / "report-v3.schema.json")
    path_schema = {k: schema[k] for k in ("$id","$defs")}
    path_schema["$ref"] = "#/$defs/path"
    for label, route in labels.items():
        rec, started, verified = receipt(audit, label, info["messages"][label], current=info.get("policy", 1) >= 2)
        path = parsed(audit / f"response-{label}.txt")
        rd.normalize_response(path, label, changes)
        rd.validate_schema(path, path_schema)
        require(path["input_summary"] == (route["input"] if started else []), f"{label} 输入回填不同")
        if not started:
            require(path["status"] in ("blocked", "skipped") and not any(
                path[k] for k in ("queries", *rd.CATEGORIES)), f"{label} 未启动却有研究内容")
        else:
            require(path["status"] != "skipped", f"{label} 已启动不能跳过")
        if path["status"] == "blocked":
            require(not any(path[k] for k in rd.CATEGORIES), f"{label} 有研究成果请标 partial")
        if path["sources"] or path["evidence"]:
            require(path["queries"], f"{label} 有来源却无检索记录")
        checks[label] = {"started": started, "verified": bool(verified), "status": path["status"],
                         "notes": rec["notes"]}
        paths[label] = path
    records = rd.path_indexes({"version":3, "paths":paths})
    for source in records["sources"].values():
        rd.source_keys(source, v2=True)
    active = [c for c in checks.values() if c["started"]]
    if info.get("policy", 1) >= 2:
        for batch in info["batches"]:
            for item in batch["items"]:
                rd.check_references(item["refs"], {**records["evidence"], **records["candidates"]}, "追查依据")
    mode = ("degraded" if len(active) != len(checks) or not all(c["verified"] for c in active)
            else "single_path" if len(active) == 1 else "isolated")
    manifest = dict(version=3, plan=digest(info), checks=checks, isolation=mode,
                    normalizations=changes, files=hashes(audit, labels))
    for label, path in paths.items():
        f = run / f"path-{label}.json"
        if create:
            once(f, path)
        require(load_json(f) == path, f"{label} 快照与回复不同")
        manifest["files"]["../" + f.name] = hashlib.sha256(f.read_bytes()).hexdigest()
    if create:
        once(audit / "manifest.json", manifest)
    require(load_json(audit / "manifest.json") == manifest, "归档与冻结清单不同")
    return info["state"], paths, manifest


def check_holdout(info, initial, final=None):
    hidden = {r["id"] for r in info["state"]["data"]["records"] if r["use"] == "holdout"}
    expected = {(i, k) for i, row in enumerate(initial["predictions"], 1)
                for k in row.get("holdout_ids", [])}
    require({k for _, k in expected} == hidden, "每条留出资料须在解封前绑定预测，未做预测请用 screening")
    if final is None:
        return
    current = final["predictions"]
    require(current[:len(initial["predictions"])] == initial["predictions"], "冻结预测不得改写或换序")
    require(not any(x.get("holdout_ids") for x in current[len(initial["predictions"]):]),
            "解封后不能追加留出绑定")
    actual = [(x["prediction"], x["record"]) for x in final.get("holdout_results", [])]
    require(set(actual) == expected and len(actual) == len(expected), "解封后逐项核对留出资料与冻结预测")


def claim_index(report):
    """Keep original links, independent of order. Apply corrections before selecting support."""
    records = rd.path_indexes(report)
    review = report.get("review", {})
    changes = {(x["target_id"], x["evidence_id"]): x["role"]
               for x in review.get("evidence_link_corrections", [])}
    levels = {x["evidence_id"]: x["access"] for x in review.get("evidence_corrections", [])}
    result = {}
    for c in report["fused_candidates"]:
        roles = {"support": set(), "counter": set()}
        targets = [records["candidates"][m] for m in c["members"]] if c["origin"] == "candidate_union" else [c]
        for t in targets:
            for role in roles:
                for k in t[role + "_ids"]:
                    ev = records["evidence"][k]
                    if levels.get(k, ev["access"]) in ("metadata", "search_snippet"):
                        continue
                    active = changes.get((c["id"], k), changes.get((t["id"], k), role))
                    if active in roles:
                        roles[active].add(k)
        result[c["id"]] = {k: sorted(values) for k, values in roles.items()}
    return result


def check_citations(report):
    links = claim_index(report)
    for row in report["screening"]:
        if row["tier"] in ("priority", "excluded"):
            k = row["candidate_id"]
            cited = set(row["evidence_ids"])
            missing = (set(links[k]["support"]) | set(links[k]["counter"])) - cited
            require(not missing, f"{k} 决策项缺少原命题的有效依据或反证 {sorted(missing)}，请勿按编号截取")


def add_batch(routes, data, batch, audit):
    """Rebuild dependent paths only from earlier frozen records, never from peer replies."""
    require(batch["files"] == hashes(audit, routes), "上游派发、事件或原始回复发生变动")
    require(isinstance(batch["items"], list) and batch["items"], "请登记待查、保留或暂停的线索")
    available = set()
    for parent in routes:
        original = parsed(audit / f"response-{parent}.txt")
        available.update(x["id"] for key in ("evidence", "candidates") for x in original[key])
    seen = set()
    for row in batch["items"]:
        required = {"action", "refs", "reason", "impact"}
        require(required <= row.keys() <= required | {"public", "reopen"}, "追查字段不符")
        require(row["action"] in ("pursue", "park", "stop"), "未知追查状态")
        require(all(isinstance(row[k], str) and row[k].strip() for k in ("reason", "impact")),
                "需要触发理由与对判断的影响")
        require(type(row["refs"]) is list and all(isinstance(x, str) for x in row["refs"]),
                "追查依据需要编号数组")
        rd.check_references(row["refs"], available, "追查只能引用前批已冻结资料")
        if row["action"] != "pursue":
            require("public" not in row, "暂停或暂存不产生派发消息")
            continue
        phrase = row.get("public")
        require(row["refs"] and isinstance(phrase, str) and phrase.strip(), "追查需要触发证据与脱敏公开问题")
        require(phrase.strip() not in seen, "同一批的追查问题重复")
        repeated = any(x.get("mode") == "targeted" and x["input"] == [phrase] for x in routes.values())
        if repeated:
            require(isinstance(row.get("reopen"), str) and row["reopen"].strip(), "重开同一问题须说明新触发")
        seen.add(phrase.strip())
        for record in data["records"]:
            for field in ("text", "public"):
                value = record.get(field, "")
                if len(value) >= 4:
                    require(value not in phrase, "派生检索只能传必要公开线索，不得带入原样品记录")
        label = f"P{len(routes)+1}"
        routes[label] = dict(focus="other", questions=[], primary=[], assist=[], input=[phrase],
                             tasks=[], mode="targeted", statuses=["inference"], parents=row["refs"])


def invalidations_path(run):
    return Path(run) / "audit" / "invalidations.json"


def load_invalidations(run):
    path = invalidations_path(run)
    return load_json(path) if path.exists() else []


def compute_impact(run, changed_entry_ids, *, reason=""):
    """Trace entry -> routes -> evidence/candidates -> downstream branches -> screening/conclusions."""
    run = Path(run)
    info = read_plan(run)
    changed = set(changed_entry_ids)
    routes = info["routes"]
    affected_routes = set()
    for label, route in routes.items():
        if changed.intersection(route.get("primary", []) + route.get("assist", [])):
            affected_routes.add(label)

    # Collect archived evidence/candidates/sources per route
    affected_evidence = set()
    affected_candidates = set()
    retained_literature = set()
    route_items = {}
    for label in routes:
        path_file = run / f"path-{label}.json"
        if path_file.exists():
            pdata = load_json(path_file)
        elif (run / "audit" / f"response-{label}.txt").exists():
            try:
                pdata = parsed(run / "audit" / f"response-{label}.txt")
            except (ValueError, OSError):
                pdata = None
        else:
            pdata = None
        if not pdata:
            continue
        ev_ids = {x["id"] for x in pdata.get("evidence", [])}
        cand_ids = {x["id"] for x in pdata.get("candidates", [])}
        src_ids = {x["id"] for x in pdata.get("sources", [])}
        route_items[label] = (ev_ids, cand_ids)
        retained_literature.update(src_ids)

    # Propagate through targeted downstream branches
    while True:
        for label in list(affected_routes):
            ev_ids, cand_ids = route_items.get(label, (set(), set()))
            affected_evidence |= ev_ids
            affected_candidates |= cand_ids
        added = False
        for label, route in routes.items():
            if label in affected_routes:
                continue
            parents = set(route.get("parents", []))
            if parents.intersection(affected_evidence | affected_candidates):
                affected_routes.add(label)
                added = True
        if not added:
            break

    unaffected_routes = [label for label in routes if label not in affected_routes]
    affected_screening = []
    for candidate_file in (run / "report.json", run / "audit" / "initial.json"):
        if candidate_file.exists():
            rep = load_json(candidate_file)
            fused_by_id = {c["id"]: c for c in rep.get("fused_candidates", [])}
            for s in rep.get("screening", []):
                cid = s["candidate_id"]
                members = set(fused_by_id.get(cid, {}).get("members", []))
                if (changed.intersection(s.get("fact_ids", []) + s.get("observation_ids", []))
                        or affected_evidence.intersection(s.get("evidence_ids", []))
                        or affected_candidates.intersection(members)):
                    affected_screening.append({"candidate_id": cid, "tier": s["tier"]})
            break

    return {
        "changed_entries": sorted(changed),
        "reason": reason,
        "affected_routes": sorted(affected_routes),
        "unaffected_routes": sorted(unaffected_routes),
        "affected_evidence": sorted(affected_evidence),
        "affected_candidates": sorted(affected_candidates),
        "affected_screening": affected_screening,
        "retained_literature_ids": sorted(retained_literature),
    }


def invalidate(run, entry_ids, reason):
    """Record entry invalidation for a run without mutating sealed archives."""
    from datetime import datetime, timezone
    run = Path(run)
    require(isinstance(entry_ids, list) and entry_ids, "需要指定至少一条失效条目 ID")
    require(isinstance(reason, str) and reason.strip(), "失效记录需要说明原因")
    impact = compute_impact(run, entry_ids, reason=reason)
    records = load_invalidations(run)
    ts = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    for eid in sorted(set(entry_ids)):
        records.append({
            "entry_id": eid,
            "reason": reason,
            "invalidated_at": ts,
            "affected_routes": impact["affected_routes"],
            "affected_candidates": impact["affected_candidates"],
            "retained_literature_ids": impact["retained_literature_ids"],
        })
    replace_text(invalidations_path(run), json_text(records))
    return {"invalidated": sorted(set(entry_ids)), "impact": impact, "total_invalidations": len(records)}


def check_premises_and_invalidations(run, info, report):
    """Enforce V2.3 invalidation isolation, non-exclusion on unconfirmed absence, and premise checks."""
    invals = load_invalidations(run)
    inv_entry_ids = {x["entry_id"] for x in invals}
    inv_candidates = set()
    inv_routes = set()
    for x in invals:
        inv_candidates.update(x.get("affected_candidates", []))
        inv_routes.update(x.get("affected_routes", []))

    rec_by_id = {r["id"]: r for r in info["state"]["data"]["records"]}
    fused_by_id = {c["id"]: c for c in report["fused_candidates"]}
    priorities = [s for s in report["screening"] if s["tier"] == "priority"]
    premise_map = {p["candidate_id"]: p for p in report.get("premise_checks", [])}

    for s in report["screening"]:
        cid = s["candidate_id"]
        tier = s["tier"]
        cited_sample = set(s.get("fact_ids", []) + s.get("observation_ids", []))
        # 1. Invalidated sample records cannot support priority or excluded tiers.
        if tier in ("priority", "excluded"):
            bad_entries = sorted(cited_sample & inv_entry_ids)
            require(not bad_entries,
                    f"{cid} 的 {tier} 分级引用了已失效条目 {bad_entries}，失效依据不得支撑当前分级")
            members = set(fused_by_id.get(cid, {}).get("members", []))
            if members and members <= inv_candidates:
                require(False, f"{cid} 的全部成员来自已失效分支，不得维持 {tier} 分级")

        # 2. Hard exclusion cannot rely on not_reported / unknown / uncertain or subjective color-only records.
        if tier == "excluded" and s.get("conflict"):
            fid = s["conflict"]["fact_id"]
            if fid in rec_by_id:
                rec = rec_by_id[fid]
                require(rec["status"] not in ("not_reported", "unknown", "uncertain", "user_hypothesis"),
                        f"{cid} 不能仅凭状态为 {rec['status']} 的 {fid} 硬排除")

        # 3. Single-premise / unconfirmed premise check for unique priority or hard exclusion.
        uncertain_cited = [
            k for k in cited_sample
            if k in rec_by_id and rec_by_id[k]["status"] != "confirmed"
        ]
        needs_premise_check = (
            (tier == "priority" and len(priorities) == 1 and (uncertain_cited or len(cited_sample) <= 1))
            or (tier == "excluded" and bool(uncertain_cited))
        )
        if needs_premise_check and info.get("policy", 1) >= 3:
            check = premise_map.get(cid)
            require(check is not None,
                    f"{cid}（{tier}）依赖单一或未确认前提 {uncertain_cited or sorted(cited_sample)}，须在 premise_checks 中说明撤去该前提后的结果与独立依据")
            require(not check.get("single_premise_only") and len(check.get("independent_sources", [])) >= 1,
                    f"{cid} 缺少独立依据支撑 {tier}，请降级为 conditional/insufficient（允许无优先项）")


def extend(run, payload, destination):
    """Build a separate cumulative round. Archived parents remain byte-for-byte intact."""
    import shutil
    info = read_plan(run)
    require(info.get("policy", 1) >= 2, "旧计划只读，需用新版建立首批")
    archive(run)
    require(not (run / "audit/initial.json").exists(), "请在初筛与留出解封之前追查")
    require(run.resolve() not in destination.resolve().parents, "请在原轮次目录之外建立新批次")
    require(not destination.exists(), "追查使用新目录")
    require(set(payload) == {"items","gains"}, "追查清单需要 items 和 gains")
    gains = payload["gains"]
    require(isinstance(gains, list) and all(k in ("mechanism", "counter", "test", "route", "boundary")
                                             for k in gains), "未知决策增量")
    # V2.3 invalidation gate: block pursuing new branches from invalidated upstream evidence/candidates.
    invals = load_invalidations(run)
    if invals:
        inv_impact = compute_impact(run, [x["entry_id"] for x in invals])
        blocked_refs = set(inv_impact["affected_evidence"]) | set(inv_impact["affected_candidates"])
        for row in payload["items"]:
            if row.get("action") == "pursue":
                bad = sorted(set(row.get("refs", [])) & blocked_refs)
                require(not bad, f"追查拦截：上游依据 {bad} 依赖已失效条目，请先核对更新后再追查")
    before = list(info["routes"])
    batch = {"items": payload["items"], "gains":gains, "files": hashes(run/"audit", before)}
    add_batch(info["routes"], info["state"]["data"], batch, run/"audit")
    info["batches"].append(batch)
    new = {k: project.message(k, r, info["state"]["data"]["verification"])
           for k, r in info["routes"].items() if k not in before}
    info["messages"].update(new)
    audit = destination / "audit"
    audit.mkdir(parents=True, exist_ok=False)
    for filename in batch["files"]:
        shutil.copyfile(run/"audit"/filename, audit/filename)
    if invalidations_path(run).exists():
        shutil.copyfile(invalidations_path(run), audit / "invalidations.json")
    once(audit/"plan.json", info)
    once(audit/"plan-sha256.json", digest(info))
    read_plan(destination)
    if not new:
        archive(destination, True)
    recent = info["batches"][-2:]
    # Gains are the coordinator’s judgment, not a hard limit.
    remind = len(recent) == 2 and all(not b["gains"] for b in recent)
    return dict(inherited=before, dispatch=list(new), batch=len(info["batches"]), review_pause=remind,
                pending=sum(x["action"] == "park" for x in batch["items"]))



def context(state, reveal=False):
    data = state["data"]
    facts, observations = [], []
    for row in data["records"]:
        if row["use"] == "planning" or (row["use"] == "holdout" and not reveal):
            continue
        common = {k: row[k] for k in ("id","conditions","method") if k in row}
        common["local_reference"] = row["source"]
        text = f"[{row['sample']}] {row['text']}（{row['status']}）"
        if "value" in row:
            text += f" {row['value']} {row.get('unit', '单位未知')}"
        for field in ("uncertainty", "audit"):
            if field in row:
                text += " · " + row[field]
        if row["kind"] in ("observed","target"):
            observations.append(dict(common, kind=row["kind"], description=text))
        else:
            status = row["status"] if row["status"] in ("confirmed","unknown","user_hypothesis","not_detected") else "uncertain"
            if "detection_limit" in row:
                common["detection_limit"] = row["detection_limit"]
            facts.append(dict(common, category=row["kind"], status=status, statement=text))
    return dict(goal=data["goal"], facts=facts, observations=observations, revision=state["revision"])


def fuse(run, fusion):
    state, paths, manifest = archive(run)
    isolation = {"mode":manifest["isolation"], "details":"按实际派发、历史和环境回执计算，见 audit/manifest.json"}
    info = read_plan(run)
    if info.get("policy", 1) >= 2:
        isolation["details"] = "回执仅核验派发与可见事件，未证明系统级隔离。定向追查与上游有依赖。"
    report = dict(version=3, paths=paths, isolation=isolation, **context(state), fusion_plan=fusion,
                  source_groups=[], fused_candidates=[], screening=[], predictions=[],
                  validation_directions=[], summary="待初筛")
    if info.get("intake_snapshot"):
        report["intake_snapshot"] = info["intake_snapshot"]
    invals = load_invalidations(run)
    if invals:
        report["invalidated_entries"] = invals
    rd.check_schema(report, "report")
    warnings = []
    report.update(rd.derive_union(report, warnings))
    rd.print_warnings(warnings)
    return report


def review_packet(initial, *, version=2):
    blind = rd.prepare_review(initial)
    # Local filenames can reveal the original route or sample. Do not send them.
    samples = {}
    for item in blind["packet"]["observations"] + blind["packet"]["facts"]:
        item.pop("local_reference", None)
        if version >= 2:
            field = "description" if "description" in item else "statement"
            def alias(match):
                return "[" + samples.setdefault(match[1], f"样品{len(samples)+1}") + "]"
            item[field] = re.sub(r"^\[([a-zA-Z][a-zA-Z0-9_]*)\]", alias, item[field])
    blind["sample_map"] = {v:k for k,v in samples.items()}
    return blind


def review_message(packet):
    return ("仅用以下匿名材料和公开网页独立复核，禁止读取本地文件、记忆和其他会话。仅按公开来源标题、标识符和通用术语检索，禁止外发样品信息与内部数据。"
            "逐项比较成立条件、反证、证据方向和工艺顺序，补查影响结论的原文。"
            "只返回 JSON 对象，details 字符串含实际查阅、来源定位和限制，judgments 数组每项"
            "{candidate_id,tier,reason}，tier 为 priority/conditional/insufficient/excluded。"
            "issues 字符串数组记录遗漏、证据纠错和查阅层级。不得猜测来源路径。\n"
            + json.dumps(packet, ensure_ascii=False, sort_keys=True))


def prepare(run, initial, create=False):
    audit = run / "audit"
    base = fuse(run, initial["fusion_plan"])
    require(not initial.get("review") and not initial.get("review_hypotheses"), "初筛不能附带复核")
    for k in base.keys() - {"screening", "summary", "predictions", "validation_directions", "premise_checks"}:
        require(initial[k] == base[k], f"初筛改变冻结内容 {k}")
    checkpoint_file = audit / "initial-sha256.json"
    version = load_json(checkpoint_file).get("packet_version", 1) if checkpoint_file.exists() else 2
    require(version in (1,2), "未知复核格式")
    plan_info = read_plan(run)
    if plan_info.get("policy", 1) >= 2:
        require("review_mode" not in initial and "holdout_results" not in initial, "初筛不可预填复核或留出结果")
        check_holdout(plan_info, initial)
        check_citations(initial)
    if plan_info.get("policy", 1) >= 3:
        check_premises_and_invalidations(run, plan_info, initial)
    blind = review_packet(initial, version=version)
    if plan_info.get("policy", 1) >= 2:
        # Mask repeated bracketed sample IDs in prose, not public study IDs or URLs.
        aliases = {f"[{original}]": f"[{alias}]" for alias,original in blind["sample_map"].items()}
        def mask(value):
            if isinstance(value, str) and not value.startswith(("https://","http://")):
                for old, new in aliases.items():
                    value = value.replace(old, new)
            elif isinstance(value, dict):
                return {k:mask(v) for k,v in value.items()}
            elif isinstance(value, list):
                return [mask(v) for v in value]
            return value
        blind["packet"] = mask(blind["packet"])
    msg = review_message(blind["packet"])
    for row in read_plan(run)["state"]["data"]["records"]:
        if row["use"] == "holdout" and len(row["text"]) >= 4:
            require(row["text"] not in msg, f"复核正文含留出信息 {row['id']}")
    checkpoint = {"initial":digest(initial), "request":digest(msg), "map":digest(blind["candidate_map"])}
    if version >= 2:
        checkpoint["packet_version"] = version
    if create:
        once(audit / "initial.json", initial)
        once(audit / "initial-sha256.json", checkpoint)
        if not (audit / "review-message.txt").exists():
            replace_text(audit / "review-message.txt", msg)
    require(load_json(audit / "initial.json") == initial and load_json(audit / "initial-sha256.json") == checkpoint
            and (audit / "review-message.txt").read_text(encoding="utf-8") == msg, "复核输入或初筛摘要不符")
    return blind


def reviewed(run):
    audit = run / "audit"
    result = load_json(audit / "initial.json")
    blind = prepare(run, result)
    plan_info = read_plan(run)
    record, started, independent = receipt(audit, "review", review_message(blind["packet"]),
                                             current=plan_info.get("policy", 1) >= 2)
    raw = parsed(audit / "response-review.txt")
    require(isinstance(raw["details"], str) and raw["details"].strip() and
            isinstance(raw["issues"],list) and all(isinstance(i,str) and i.strip() for i in raw["issues"]),
            "复核详情或问题清单格式错误")
    require(isinstance(raw["judgments"], list), "盲审缺少逐项判断")
    mapped = []
    for row in raw["judgments"]:
        key = row["candidate_id"]
        require(key in blind["candidate_map"], "复核必须返回匿名候选编号")
        mapped.append({**row, "candidate_id":blind["candidate_map"][key]})
    if plan_info.get("policy", 1) >= 2:
        mode = "independent" if independent else "unverified" if started else "not_started"
        result["review_mode"] = mode
        if not started:
            require(not mapped and not raw["issues"], "未派发复核不得生成审查意见")
    if started or "review_mode" not in result:
        require(sorted(x["candidate_id"] for x in mapped) == sorted(blind["candidate_map"].values()),
                "匿名判断没有覆盖完整候选")
    result["review"] = {"status":"independent" if independent else "degraded",
                        "details":record["notes"] + " · " + raw["details"], "judgments":mapped,
                        "findings":[dict(id=f"I{i}",issue=s,resolution="待处理") for i,s in enumerate(raw["issues"],1)]}
    check_schema(result["review"], "review")
    result.update(context(read_plan(run)["state"], reveal=True))
    return result


def final_checks(run, report):
    rd.check_schema(report, "report")
    base = reviewed(run)
    require(report.get("review_mode") == base.get("review_mode"), "复核模式与回执不符")
    plan_info = read_plan(run)
    if "review_mode" in base:
        check_holdout(plan_info, base, report)
        check_citations(report)
    if plan_info.get("policy", 1) >= 3:
        check_premises_and_invalidations(run, plan_info, report)
    for k in base.keys() - {"review","fused_candidates","screening","summary","predictions","validation_directions","limitations","premise_checks","invalidated_entries"}:
        require(report[k] == base[k], f"最终报告改变已查验字段 {k}")
    for k in ("status","details","judgments"):
        require(report["review"][k] == base["review"][k], f"复核 {k} 与回执不符")
    findings = rd.index(report["review"]["findings"], "复核问题")
    require(all(f["resolution"].strip() != "待处理" for f in findings.values()), "仍有待处理的复核问题")
    for issue in base["review"]["findings"]:
        row = findings.get(issue["id"], {})
        require(row.get("issue") == issue["issue"] and row["resolution"] != "待处理", "遗漏复核问题或处置")
    previous = {s["candidate_id"]:s["tier"] for s in base["screening"]}
    resolved = {r.get("candidate_id") for r in findings.values()}
    for item in report["screening"]:
        key = item["candidate_id"]
        if base.get("review_mode") in ("not_started", "unverified"):
            require(item["tier"] != "priority" or previous.get(key) == "priority",
                    "未经核实的复核不能新增优先项，请另开一轮核实新证据")
        require(previous.get(key, item["tier"]) == item["tier"] or key in resolved,
                f"{key} 相对初筛改判，缺少复核记录")
    require(report["summary"] != "待初筛" and report["validation_directions"], "缺少最终摘要或验证方向")
    for row in base["predictions"]:
        require(row in report["predictions"], "不能事后改写已冻结预测")
    holdouts = {r["id"] for r in read_plan(run)["state"]["data"]["records"] if r["use"]=="holdout"}
    for prediction in report["predictions"]:
        require(set(prediction.get("holdout_ids", [])) <= holdouts, "留出预测引用了非留出资料")
    if holdouts and "review_mode" not in base:
        require(all(any(re.search(r"(?<![A-Za-z0-9_])" + re.escape(k) + r"(?![A-Za-z0-9_])",
                                  f["issue"]) for f in findings.values()) for k in holdouts),
                "保留验证项必须逐项记录解封后的判断和影响")
    return rd.validate_report(report)


def render(report, info):
    def cell(value):
        return str(value).replace("|","\\|").replace("\n"," ")
    lines = ["# 材料逆向研究", "", report["summary"], "", "## 研究输入", report["goal"]]
    for row in report["observations"] + report["facts"]:
        lines.append(f"- {row['id']} · {row.get('description', row.get('statement'))} · {row['local_reference']}")
    data = info["state"]["data"]
    levels = {"quick":"快速", "balanced":"均衡", "deep":"深度"}
    lines.extend(["", f"搜索范围 {levels[data['scope']]} · 查证深度 {levels[data['verification']]}"])
    lines += ["- " + warning for warning in info["state"]["alerts"]]
    if info["deferred"]:
        lines.append("本轮暂缓的问题 " + "、".join(info["deferred"]))
    lines.extend(["","## 分路调查" if info.get("policy", 1) >= 2 else "## 独立调查",f"隔离状态 {report['isolation']['mode']} · 资料版本 {report['revision']}"])
    for key, path in report["paths"].items():
        route = info["routes"][key]
        if info.get("policy", 1) >= 2:
            title = "定向追查" if route["mode"] == "targeted" else "独立探索"
            lines.append(f"- [{key}](path-{key}.json) · {title} · 主输入 {'、'.join(route['primary']) or '无'} · "
                         f"辅助 {'、'.join(route['assist']) or '无'} · 上游 {'、'.join(route.get('parents', [])) or '无'} · "
                         f"{path['status']} · {path['usage']} · {path['stop_reason']}")
            lines.extend(f"  - {x}" for x in path["gaps"])
            continue
        lines.append(f"- [{key}](path-{key}.json) · 主输入 {route['primary']} · 辅助 {route['assist']} · "
                     f"{path['status']} · {path['usage']} · {path['stop_reason']} · {'、'.join(path['gaps'])}")
    records = rd.path_indexes(report)
    lines.extend(["","## 作用机理"])
    for k, m in records["mechanisms"].items():
        lines.append(f"- {k} · {m['description']} · " + " · ".join(
            m["conditions"] + m["uncertainties"] + m["support_ids"] + m["counter_ids"]))
    lines.extend(["","## 候选与组合"])
    candidates = rd.index(report["fused_candidates"], "候选")
    for k, item in candidates.items():
        lines.append(f"- {k} · {item['label']} · {item['origin']} · {', '.join(item['members'])} · {item['reason']}")
    for r in report["fusion_plan"]["relations"]:
        lines.append(f"- {r['from_id']} ↔ {r['to_id']} · {r['type']} · {r['reason']}")
    lines.extend(["","## 最终筛选","","| ID | 分级 | 候选 | 判断与证据 | 反证与局限 | 下一步 |",
                  "|---|---|---|---|---|---|"])
    for s in report["screening"]:
        k = s["candidate_id"]
        refs = s["fact_ids"] + s["observation_ids"] + s["evidence_ids"]
        reason = " ".join(dict.fromkeys(filter(None, [s["reason"], s.get("derivation"), s.get("comparison"),
                                                      ", ".join(refs)])))
        lines.append("| " + " | ".join(map(cell,[k,s["tier"],candidates[k]["label"],reason,
                                                   s["counterargument"],s.get("next_check","")]))+" |")
    lines.extend(["","## 关键证据与原文"])
    review = report["review"]
    corrected = {c["evidence_id"]:c["access"] for c in review.get("evidence_corrections", [])}
    for key, e in records["evidence"].items():
        src = records["sources"][e["source_id"]]
        link = src.get("url")
        if not link and src.get("doi"):
            link = "https://doi.org/" + next(x[4:] for x in rd.source_keys(src,v2=True) if x.startswith("doi:"))
        if not link:
            link = "https://patents.google.com/patent/" + re.sub("[ /-]","",src["publication"])
        lines.append(f"- [{key} · {src['title']}](<{link}>) · {e['locator']} · "
                     f"{corrected.get(key,e['access'])} · {e['basis']} · {e['statement']} "
                     + " ".join(e["conditions"] + e["limitations"]))
    lines.extend(["","## 复核与分歧",review["status"] + " · " + review["details"]])
    for row in review["findings"]:
        lines.append(f"- {row.get('candidate_id','')} {row['issue']} → {row['resolution']}")
    for row in review.get("evidence_link_corrections", []) + review.get("evidence_corrections", []):
        lines.append(f"- {row.get('target_id','')} {row['evidence_id']} → {row.get('role',row.get('access'))} · {row['reason']}")
    lines.extend(["","## 区分性预测与补充建议"])
    for r in report["predictions"]:
        lines.append(f"- {r['candidate_id']} 对比 {', '.join(r['rivals']) or '其他解释'} · {r['observable']} · "
                     f"预期 {r['expected']} · 替代结果 {r['alternative']} · 无法区分 {r['inconclusive']}")
    for item in data["requests"]:
        if item["status"] == "open":
            lines.append(f"- 可选补充 · {item['request']} · {item['impact']} · {item.get('cost','成本未知')}")
    lines += ["- " + s for s in report["validation_directions"] + report.get("limitations", [])]
    if info.get("policy", 1) >= 2:
        names = {"not_started":"未执行", "unverified":"已回复，独立性未核实", "independent":"通过复核回执检查"}
        status = names[report["review_mode"]]
        priorities = [s for s in report["screening"] if s["tier"] == "priority"]
        snap_note = ""
        if report.get("intake_snapshot"):
            sn = report["intake_snapshot"]
            snap_note = f" · 生效快照 v{sn['snapshot_version']}（{sn.get('channel', 'cli')}）"
        top = ["", f"来源组 {len(report['source_groups'])} · 证据 {len(records['evidence'])} · 候选 {len(candidates)} · 优先验证 {len(priorities)} · 复核{status}{snap_note}",
               report["isolation"]["details"], "", "## 建议先核对"]
        top.extend([f"- {candidates[s['candidate_id']]['label']} · {s['next_check']}" for s in priorities]
                   or ["本轮无优先项。"])
        top += ["", "## 样品与测试边界"]
        top.extend(f"- {k} · {v}" for k,v in data["samples"].items())
        for row in data["records"]:
            if row["use"] == "planning":
                continue
            fields = [row.get("method"), *row.get("conditions", []), row.get("detection_limit"), row.get("uncertainty")]
            top.append(f"- {row['id']} · {row['sample']} · " + " · ".join(x for x in fields if x))
        lines[3:3] = top
        lines.extend(["","## 原命题的有效支持与反证"])
        for k, group in claim_index(report).items():
            lines.append(f"- {k} · 支持 {'、'.join(group['support']) or '未列'} · 反证 {'、'.join(group['counter']) or '未列'}")
        for i, batch in enumerate(info["batches"], 1):
            lines += ["", f"## 第 {i} 批追查决定"]
            lines.extend(f"- {r['action']} · {'、'.join(r['refs'])} · {r['reason']} · {r['impact']}"
                         for r in batch["items"])
        for x in report.get("holdout_results", []):
            lines.append(f"- 解封 {x['record']} · 预测 {x['prediction']} · {x['result']} · {x['reason']}")
        if report.get("premise_checks"):
            lines += ["", "## 关键前提复核"]
            for p in report["premise_checks"]:
                lines.append(f"- {p['candidate_id']}（{p['tier']}）· 前提 {'、'.join(p['key_premise_ids'])} · "
                             f"撤去后 {p['without_premise_outcome']} · 独立依据 {'、'.join(p['independent_sources']) or '无'}")
        if report.get("invalidated_entries"):
            lines += ["", "## 失效与更正记录"]
            for inv in report["invalidated_entries"]:
                lines.append(f"- {inv['entry_id']} · {inv['reason']} · 受影响分支 {'、'.join(inv.get('affected_routes', [])) or '无'}")
    return "\n".join(lines + ["","[完整数据](report.json) · [复核](review.json) · [复核编号对照](audit/review-index.json) · [计划与资料](audit/plan.json)", ""])


def render_brief(report, info):
    def cell(value):
        return str(value).replace("|", "\\|").replace("\n", " ")
    records = rd.path_indexes(report)
    candidates = rd.index(report["fused_candidates"], "候选")
    data = info["state"]["data"]
    by_tier = {t: [s for s in report["screening"] if s["tier"] == t]
               for t in ("priority", "conditional", "insufficient", "excluded")}
    names = {"not_started": "未执行", "unverified": "已回复，独立性未核实", "independent": "通过复核回执检查"}
    status = names.get(report.get("review_mode", "not_started"), report.get("review_mode", "未知"))
    snap_note = ""
    if report.get("intake_snapshot"):
        sn = report["intake_snapshot"]
        snap_note = f" · 生效快照 v{sn['snapshot_version']}（{sn.get('channel', 'cli')}）"
    lines = [
        "# 材料逆向研发决策简报",
        "",
        report["summary"],
        "",
        (f"来源组 {len(report['source_groups'])} · 证据 {len(records['evidence'])} · "
         f"候选 {len(candidates)}（优先 {len(by_tier['priority'])} / 条件 {len(by_tier['conditional'])} / "
         f"不足 {len(by_tier['insufficient'])} / 排除 {len(by_tier['excluded'])}）· "
         f"复核{status} · 隔离 {report['isolation']['mode']}{snap_note}"),
        "",
        "## 建议先核对",
    ]
    lines.extend([f"- **{s['candidate_id']}** · {candidates[s['candidate_id']]['label']} · {s.get('next_check', '')}"
                  for s in by_tier["priority"]] or ["- 本轮无优先项，先核查下方条件成立项与缺口。"])
    lines.extend([
        "",
        "## 核心候选与竞争判断",
        "",
        "| ID | 分级 | 候选 | 核心判断与竞争对比 | 主要反证与局限 | 下一步 |",
        "|---|---|---|---|---|---|",
    ])
    focused = by_tier["priority"] + by_tier["conditional"]
    for s in focused:
        k = s["candidate_id"]
        reason = " ".join(dict.fromkeys(filter(None, [s["reason"], s.get("comparison")])))
        lines.append("| " + " | ".join(map(cell, [
            k, s["tier"], candidates[k]["label"], reason, s["counterargument"], s.get("next_check", "")
        ])) + " |")
    if not focused:
        lines.append("| — | — | 无优先或条件成立候选 | 见完整报告 | — | — |")
    archived_parts = []
    if by_tier["insufficient"]:
        ids = "、".join(s["candidate_id"] for s in by_tier["insufficient"])
        archived_parts.append(f"依据不足 {len(by_tier['insufficient'])} 项（{ids}）")
    if by_tier["excluded"]:
        ids = "、".join(s["candidate_id"] for s in by_tier["excluded"])
        archived_parts.append(f"已排除 {len(by_tier['excluded'])} 项（{ids}）")
    if archived_parts:
        lines.extend(["", f"> 已归档非核心候选：{'；'.join(archived_parts)}，详见 [完整审计报告](report.md)。"])
    lines.extend(["", "## 区分性预测与验证路线"])
    for r in report["predictions"]:
        lines.append(f"- **{r['candidate_id']}** 对比 {', '.join(r['rivals']) or '其他解释'} · {r['observable']} · "
                     f"预期：{r['expected']} · 替代：{r['alternative']} · 无法区分：{r['inconclusive']}")
    if report["validation_directions"]:
        lines.extend(["", "### 优先验证行动"])
        lines.extend(f"- {s}" for s in report["validation_directions"])
    open_reqs = [item for item in data["requests"] if item["status"] == "open"]
    if open_reqs:
        lines.extend(["", "### 可选低成本补充"])
        lines.extend(f"- {item['request']} · {item['impact']}（成本：{item.get('cost', '未知')}）" for item in open_reqs)
    review = report["review"]
    lines.extend(["", "## 复核要点与关键边界", f"- 复核状态：{review['status']} · {report['isolation']['details']}"])
    for row in review.get("findings", []):
        cid = f"{row['candidate_id']} · " if row.get("candidate_id") else ""
        lines.append(f"- {cid}{row['issue']} → {row['resolution']}")
    for p in report.get("premise_checks", []):
        lines.append(f"- 前提复核 {p['candidate_id']}（{p['tier']}）· 前提 {'、'.join(p['key_premise_ids'])} · "
                     f"撤去后 {p['without_premise_outcome']}")
    for inv in report.get("invalidated_entries", []):
        lines.append(f"- 条目失效 {inv['entry_id']} · {inv['reason']}")
    if report.get("limitations"):
        lines.extend(["", "### 主要局限"])
        lines.extend(f"- {s}" for s in report["limitations"])
    lines.extend(["", "[完整审计报告](report.md) · [完整数据](report.json) · [复核](review.json)", ""])
    return "\n".join(lines)


def publish(run, report, create=False):
    if create:
        require(read_plan(run).get("policy", 1) >= 2, "旧版仅可重验，不能用旧规则签发新报告")
        report.update(rd.derive_union(report))
    warnings = final_checks(run, report)
    info = read_plan(run)
    text = render(report, info)
    brief_text = render_brief(report, info)
    rd.check_markdown(text, report["screening"])
    blind = prepare(run, load_json(run/"audit/initial.json"))
    mapping = {k:v for k,v in blind.items() if k != "packet"}
    seal = {"report":digest(report), "mapping":digest(mapping), "review_files":hashes(run/"audit", ["review"]),
            "markdown":digest(text)}
    if create:
        once(run/"audit/review-index.json",mapping)
        once(run/"report.json",report)
        once(run/"review.json",report["review"])
        if not (run/"report.md").exists():
            replace_text(run/"report.md",text)
        if not (run/"brief.md").exists():
            replace_text(run/"brief.md",brief_text)
        if not (run/"brief.html").exists():
            doc_render.render_run_brief(run)
        once(run/"audit/final-sha256.json",seal)
    require(load_json(run/"audit/review-index.json")==mapping and load_json(run/"report.json")==report and load_json(run/"review.json")==report["review"] and
            load_json(run/"audit/final-sha256.json")==seal and (run/"report.md").read_text(encoding="utf-8")==text and
            (not (run/"brief.md").exists() or (run/"brief.md").read_text(encoding="utf-8")==brief_text),
            "交付正文、复核或原始文件与校验记录不同")
    return warnings


def verify(run):
    return publish(run,load_json(run/"report.json"))


def progress(run, event):
    """Only non-scientific telemetry during independent retrieval."""
    keys = {"path","calls","new_sources","signal","severity"}
    require(isinstance(event,dict) and set(event)==keys, "进度字段不符")
    require(event["path"] in {*read_plan(run)["routes"], "review","fusion"}, "未知路径")
    require(event["signal"] in ("progress","duplicate","expansion","rate_limit","access","quota","delay",
                                "conflict","isolation","cost","private"), "未知预警")
    require(all(type(event[k]) is int and event[k] >= 0 for k in ("calls","new_sources","severity")),
            "使用量和严重程度须为非负整数")
    path = run / "progress.jsonl"
    old = [rd.parse_json(s) for s in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
    prior = max([r["severity"] for r in old if (r["path"],r["signal"]) ==
                 (event["path"],event["signal"])] or [-1])
    with path.open("a",encoding="utf-8") as f:
        f.write(json.dumps(event,ensure_ascii=False)+"\n")
    return {"notify": event["signal"]!="progress" and event["severity"] > prior, **event}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    # Core V2.2 + V2.3 commands
    specs = {
        "save": ("input",),
        "status": (),
        "plan": ("input",),
        "preview": (),
        "freeze": (),
        "fuse": ("input",),
        "review": ("input",),
        "reviewed": (),
        "finalize": ("input",),
        "validate": (),
        "brief": (),
        "brief-html": (),
        "progress": ("input",),
        "extend": ("input", "destination"),
        "citations": (),
        # M1: Intake verification & version locking
        "intake-init": ("input",),
        "intake-settings": ("input",),
        "intake-import": ("input",),
        "intake-entry": ("input",),
        "intake-split": ("input",),
        "intake-decide": ("input",),
        "intake-bulk": ("input",),
        "intake-pending": (),
        "intake-confirm": ("input",),
        "intake-snapshot": (),
        "intake-export": (),
        "intake-import-draft": ("input",),
        "intake-import-legacy": (),
        # M2: Reread approval & invalidation
        "reread-request": ("input",),
        "reread-decide": ("input",),
        "reread-consume": ("input",),
        "reread-list": (),
        "impact": ("input",),
        "invalidate": ("input",),
        # M3: Real event log & snapshot
        "event": ("input",),
        "events-rebuild": (),
        "events-snapshot": (),
    }
    for action, extras in specs.items():
        sub = commands.add_parser(action)
        sub.add_argument("directory", type=Path)
        for extra in extras:
            if extra == "input" and action in ("intake-confirm",):
                sub.add_argument("input", type=Path, nargs="?", default=None)
            else:
                sub.add_argument(extra, type=Path)
        if action == "brief-html":
            sub.add_argument("--blocks", type=Path, default=None)
            sub.add_argument("--pdf", action="store_true")
    args = parser.parse_args()
    action, root = args.action, args.directory
    try:
        has_json_input = hasattr(args, "input") and args.input is not None and action not in ("plan", "intake-import")
        payload = load_json(args.input) if has_json_input else None
        if action == "save":
            result = project.save(root, payload)
        elif action == "status":
            result = project.current(root)
        elif action == "preview":
            result = project.preview_routes(project.current(root)["data"])
        elif action == "plan":
            result = project.plan(root, args.input)
            plan_info = read_plan(args.input)
            if plan_info.get("policy", 1) >= 3:
                ts = events_mod.now_ms()
                snap_v = plan_info.get("intake_snapshot", {}).get("snapshot_version")
                ev_list = [
                    {
                        "event_id": f"plan-dispatch-{k}-v{snap_v}",
                        "path": k,
                        "kind": "follow" if r.get("parents") else "search",
                        "type": "dispatched",
                        "occurred_at": ts,
                        "input_version": snap_v,
                        "parents": r.get("parents", []),
                        "source": "workflow",
                        "detail": f"计划派发 {k}（{r['focus']}）",
                    }
                    for k, r in plan_info["routes"].items()
                ]
                events_mod.append_events(args.input, ev_list)
        elif action == "extend":
            result = extend(root, payload, args.destination)
            plan_info = read_plan(args.destination)
            if plan_info.get("policy", 1) >= 3 and result["dispatch"]:
                ts = events_mod.now_ms()
                snap_v = plan_info.get("intake_snapshot", {}).get("snapshot_version")
                ev_list = [
                    {
                        "event_id": f"extend-dispatch-{k}-b{result['batch']}",
                        "path": k,
                        "kind": "follow",
                        "type": "dispatched",
                        "occurred_at": ts,
                        "input_version": snap_v,
                        "parents": plan_info["routes"][k].get("parents", []),
                        "source": "workflow",
                        "detail": f"第 {result['batch']} 批定向追查派发 {k}",
                    }
                    for k in result["dispatch"]
                ]
                events_mod.append_events(args.destination, ev_list)
        elif action == "citations":
            result = claim_index(load_json(root))
        elif action == "freeze":
            result = archive(root, True)[2]
            if read_plan(root).get("policy", 1) >= 3:
                events_mod.append_events(root, {
                    "event_id": f"freeze-{result['plan'][:12]}",
                    "path": "coord",
                    "kind": "coord",
                    "type": "frozen",
                    "occurred_at": events_mod.now_ms(),
                    "source": "workflow",
                    "detail": f"归档冻结完成（隔离：{result['isolation']}）",
                })
        elif action == "fuse":
            result = fuse(root, payload)
        elif action == "review":
            result = prepare(root, payload, True)
        elif action == "reviewed":
            result = reviewed(root)
        elif action == "progress":
            result = progress(root, payload)
        elif action == "intake-init":
            result = intake_mod.init_draft(root, payload)
        elif action == "intake-settings":
            result = intake_mod.update_settings(root, payload, expected_version=payload.get("expected_version"))
        elif action == "intake-import":
            # Accepts either a JSON descriptor or a direct file path
            if args.input.suffix.lower() == ".json":
                desc = load_json(args.input)
                if isinstance(desc, dict) and ("source_path" in desc or "content_text" in desc or "name" in desc):
                    result = intake_mod.import_artifact(
                        root,
                        source_path=desc.get("source_path"),
                        content_bytes=desc.get("content_text").encode("utf-8") if desc.get("content_text") is not None else None,
                        name=desc.get("name"),
                        media_type=desc.get("media_type"),
                        sample=desc.get("sample"),
                        summary=desc.get("summary", ""),
                        regions=desc.get("regions"),
                        unreadable_note=desc.get("unreadable_note", ""),
                        channel=desc.get("channel", "cli"),
                        expected_version=desc.get("expected_version"),
                    )
                else:
                    result = intake_mod.import_artifact(root, source_path=args.input, channel="cli")
            else:
                result = intake_mod.import_artifact(root, source_path=args.input, channel="cli")
        elif action == "intake-entry":
            result = intake_mod.upsert_entry(root, payload, expected_version=payload.get("expected_version"))
        elif action == "intake-split":
            result = intake_mod.split_entry(root, payload["entry_id"], payload["entries"],
                                            expected_version=payload.get("expected_version"))
        elif action == "intake-decide":
            result = intake_mod.decide(root, payload, expected_version=payload.get("expected_version"))
        elif action == "intake-bulk":
            result = intake_mod.bulk_decide(
                root, payload["items"],
                batch_id=payload.get("batch_id"),
                allow_public_expansion=bool(payload.get("allow_public_expansion", False)),
                acknowledge_risks=bool(payload.get("acknowledge_risks", False)),
                confirmed_by=payload.get("confirmed_by", "cli"),
                expected_version=payload.get("expected_version"),
            )
        elif action == "intake-pending":
            result = intake_mod.pending_summary(root)
        elif action == "intake-confirm":
            opts = payload or {}
            result = intake_mod.confirm_snapshot(
                root,
                channel=opts.get("channel", "cli"),
                confirmed_by=opts.get("confirmed_by", "cli"),
                expected_draft_version=opts.get("expected_draft_version"),
            )
        elif action == "intake-snapshot":
            result = intake_mod.load_snapshot(root)
        elif action == "intake-export":
            result = intake_mod.export_draft(root)
        elif action == "intake-import-draft":
            result = intake_mod.import_draft_file(root, payload, expected_version=payload.get("expected_version"))
        elif action == "intake-import-legacy":
            result = intake_mod.import_legacy_project(root)
        elif action == "reread-request":
            result = intake_mod.request_reread(root, payload)
        elif action == "reread-decide":
            result = intake_mod.decide_reread(
                root, payload["id"], decision=payload["decision"],
                approved_scope=payload.get("approved_scope"),
                decided_by=payload.get("decided_by", "cli"),
            )
        elif action == "reread-consume":
            result = intake_mod.consume_reread(
                root, payload["id"], payload["grant_token"], payload["entry"],
                operation=payload.get("operation"), scope=payload.get("scope"),
                expected_version=payload.get("expected_version"),
            )
        elif action == "reread-list":
            result = intake_mod.list_rereads(root)
        elif action == "impact":
            result = compute_impact(root, payload["entry_ids"], reason=payload.get("reason", ""))
        elif action == "invalidate":
            result = invalidate(root, payload["entry_ids"], payload["reason"])
            if read_plan(root).get("policy", 1) >= 3 or events_mod.events_log_path(root).exists():
                events_mod.append_events(root, {
                    "event_id": f"inv-{'-'.join(result['invalidated'])}-{result['total_invalidations']}",
                    "path": "coord",
                    "kind": "coord",
                    "type": "invalidated",
                    "occurred_at": events_mod.now_ms(),
                    "refs": result["invalidated"],
                    "source": "workflow",
                    "detail": f"条目失效：{', '.join(result['invalidated'])} · {payload['reason']}",
                })
        elif action == "event":
            result = events_mod.append_events(root, payload)
        elif action == "events-rebuild":
            result = events_mod.rebuild_snapshot(root, write=True)
        elif action == "brief":
            brief_text = render_brief(load_json(root / "report.json"), read_plan(root))
            replace_text(root / "brief.md", brief_text)
            result = {"path": str(root / "brief.md"), "chars": len(brief_text)}
        elif action == "brief-html":
            result = doc_render.render_run_brief(root, blocks_path=args.blocks, export_pdf=args.pdf)
        elif action == "events-snapshot":
            result = events_mod.load_snapshot(root)
        else:
            result = {"warnings": publish(root, payload, True) if action == "finalize" else verify(root),
                      "validation": "passed"}
        print(json_text(result), end="")
    except (ValueError, OSError, KeyError, TypeError, AttributeError, IndexError) as exc:
        parser.exit(1, f"{action} 失败 · {exc}\n")


if __name__ == "__main__":
    main()
