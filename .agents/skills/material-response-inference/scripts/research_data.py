"""Build and validate the material-response inference candidate union."""

import argparse
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile
from urllib.parse import unquote, urlsplit, urlunsplit

from referencing import Registry, Resource
from jsonschema import Draft202012Validator, FormatChecker


SCHEMA_ROOT = Path(__file__).resolve().parent.parent / "assets"
CATEGORIES = {"sources": "S", "evidence": "E", "mechanisms": "M", "candidates": "C"}


def parse_json(value):
    def unique_fields(entries):
        record = {}
        for key, value in entries:
            require(key not in record, f"JSON 中存在重复字段 {key}")
            record[key] = value
        return record

    def invalid_constant(value):
        raise ValueError(f"无效 JSON 数值 {value}")

    return json.loads(value, object_pairs_hook=unique_fields, parse_constant=invalid_constant)


def load_json(path):
    return parse_json(path.read_text(encoding="utf-8"))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_schema(data, name):
    if name == "report" and isinstance(data, dict) and data.get("version") in (2, 3):
        name = "report-v" + str(data["version"])
    schema = load_json(SCHEMA_ROOT / f"{name}.schema.json")
    validate_schema(data, schema)


def validate_schema(data, schema):
    # Only bundled schemas. Never resolve report references over the network.
    registry = Registry()
    if schema.get("$id") == "https://mri.invalid/report-v3.schema.json":
        legacy = load_json(SCHEMA_ROOT / "report-v2.schema.json")
        registry = registry.with_resource("https://mri.invalid/report-v2.schema.json",
                                          Resource.from_contents(legacy))
    validator = Draft202012Validator(schema, registry=registry, format_checker=FormatChecker())
    error = next(validator.iter_errors(data), None)
    if error:
        raise ValueError(f"{error.json_path} {error.message}")


def index(records, label):
    result = {}
    for record in records:
        key = record["id"]
        require(key not in result, f"{label} 中存在重复 ID {key}")
        result[key] = record
    return result


def check_references(ids, records, label):
    missing = sorted(set(ids).difference(records))
    require(not missing, f"{label} 引用了未知或跨路径 ID {', '.join(missing)}")


def check_evidence_links(record, evidence, mechanisms=None, *, v2=False):
    for field, role in (("support_ids", "support"), ("counter_ids", "counter")):
        ids = record[field]
        check_references(ids, evidence, record["id"])
        for evidence_id in ids:
            item = evidence[evidence_id]
            allowed = (item["access"] not in {"metadata", "search_snippet"}
                       if v2 else item["role"] == role)
            require(allowed,
                    f"{record['id']} 的 {field} 与 {evidence_id} 的证据角色不符")
    if v2:
        support, counter = set(record["support_ids"]), set(record["counter_ids"])
        require(not support & counter, f"{record['id']} 同时将同一证据作为支持及反证")
        require(set(record["evidence_links"]) == support | counter,
                f"{record['id']} 缺少逐条证据关系及理由")
    if mechanisms is not None:
        check_references(record["mechanism_ids"], mechanisms, record["id"])


def path_indexes(report):
    v2 = report["version"] >= 2
    combined = {name: {} for name in CATEGORIES}
    for label, path in report["paths"].items():
        local = {}
        for name, prefix in CATEGORIES.items():
            records = index(path[name], f"路径 {label} {name}")
            for identifier in records:
                require(identifier.startswith(f"{label}-{prefix}"),
                        f"{identifier} 不属于路径 {label} 的 {name}")
            combined[name].update(records)
            local[name] = records
        for item in local["evidence"].values():
            check_references([item["source_id"]], local["sources"], item["id"])
            source = local["sources"][item["source_id"]]
            if source["kind"] == "patent" and item["access"] in {"full_text", "full_text_excerpt"}:
                require(item.get("section_type") in {
                    "claims", "description", "worked_example", "prophetic_example", "other",
                }, f"{item['id']} 的专利全文证据缺少段落类型")
        for item in local["mechanisms"].values():
            check_evidence_links(item, local["evidence"], v2=v2)
        for item in local["candidates"].values():
            check_evidence_links(item, local["evidence"], local["mechanisms"], v2=v2)
            if v2 and item["basis"] == "reported":
                linked = set(item["support_ids"])
                for mechanism_id in (item["mechanism_ids"] if report["version"] == 2 else []):
                    linked.update(local["mechanisms"][mechanism_id]["support_ids"])
                require(any(direct_report(local["evidence"][key], item["kind"]) for key in linked),
                        f"{item['id']} 标为 reported，但无直接报道的支持证据")
    return combined


def direct_report(item, kind):
    section = item.get("section_type")
    if section == "prophetic_example":
        return False
    if kind in {"mechanism", "reaction"}:
        if section in {"claims", "description"} or item["basis"] == "product_documentation":
            return False
    return item["basis"] not in {"author_interpretation", "other"}


def canonical_url(source):
    url = source["url"]
    parts = urlsplit(url)
    hostname = parts.hostname or ""
    labels = hostname.rstrip(".").split(".")
    host_ok = ":" in hostname or all(
        re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?", label)
        for label in labels
    )
    require(parts.scheme in {"http", "https"} and host_ok
            and not re.search(r"\s", url) and not parts.username and parts.password is None,
            f"{source['id']} 的 URL 缺少有效主机或格式不合法")
    port = parts.port
    netloc = parts.netloc.lower()
    if (parts.scheme, port) in {("http", 80), ("https", 443)}:
        netloc = netloc.rsplit(":", 1)[0]
    return urlunsplit((parts.scheme, netloc, parts.path or "/", parts.query, ""))


def source_keys(source, *, v2=False):
    keys = set()
    if source.get("doi"):
        doi = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "",
                     source["doi"], flags=re.IGNORECASE)
        keys.add("doi:" + unquote(doi).lower())
    if source.get("publication"):
        publication = re.sub(r"[ /-]", "", source["publication"].upper())
        keys.add("publication:" + publication)
    if source.get("family"):
        keys.add("family:" + source["family"].lower())
    if source.get("url"):
        parts = urlsplit(canonical_url(source) if v2 else source["url"])
        if parts.hostname in {"doi.org", "dx.doi.org"}:
            doi = unquote(parts.path.lstrip("/")).lower()
            require(re.fullmatch(r"10\.\d{4,9}/\S+", doi), f"{source['id']} 的 DOI 链接不完整")
            doi_key = "doi:" + doi
            require(not any(key.startswith("doi:") and key != doi_key for key in keys),
                    f"{source['id']} 的 DOI 字段与链接不一致")
            keys.add(doi_key)
        elif not keys:
            url = urlunsplit((parts.scheme.lower(), parts.netloc.lower(),
                              parts.path or "/", parts.query, ""))
            keys.add("url:" + url)
    return keys


def article_urls(sources):
    by_url = defaultdict(list)
    for key, source in sources.items():
        if source["kind"] != "paper" or "url" not in source:
            continue
        url = canonical_url(source)
        parts = urlsplit(url)
        if parts.path != "/" and parts.hostname not in {"doi.org", "dx.doi.org"}:
            by_url[url].append(key)
    return by_url


def group_sources(sources, study_links, *, v2=False, warnings=None):
    parent = {key: key for key in sources}

    def root(key):
        while key != parent[key]:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    def attach(left, right):
        first, second = sorted((root(left), root(right)))
        parent[second] = first

    source_by_key = {}
    keys_by_id = {}
    for source_id, source in sources.items():
        keys = source_keys(source, v2=v2)
        keys_by_id[source_id] = keys
        for key in keys:
            if v2 and key.startswith("url:") and source["kind"] == "paper":
                continue
            attach(source_id, source_by_key.setdefault(key, source_id))
    if v2:
        component_dois = defaultdict(set)
        for identifier, keys in keys_by_id.items():
            component_dois[root(identifier)].update(k for k in keys if k.startswith("doi:"))
        for url, ids in sorted(article_urls(sources).items()):
            dois = set().union(*(component_dois[root(identifier)] for identifier in ids))
            if len(dois) <= 1:
                for identifier in ids[1:]:
                    attach(ids[0], identifier)
                component_dois[root(ids[0])].update(dois)
            elif warnings is not None:
                warnings.append(f"文章 URL 对应不同 DOI，保留原始来源待复核：{', '.join(sorted(ids))}")
    for link in study_links:
        first, *others = link["source_ids"]
        check_references(link["source_ids"], sources, "同一研究")
        for other in others:
            attach(first, other)

    groups = defaultdict(list)
    for identifier in sorted(sources):
        groups[root(identifier)].append(identifier)
    return [
        {"id": "W-" + key, "source_ids": ids,
         "keys": sorted(set().union(*(keys_by_id[source_id] for source_id in ids)))}
        for key, ids in sorted(groups.items())
    ]


def fused_record(plan, records, origin):
    members = sorted(plan["members"])
    linked_fields = ("mechanism_ids", "support_ids", "counter_ids")
    return {
        "id": plan["id"], "label": plan["label"], "kind": records[0]["kind"],
        "origin": origin, "reason": plan["reason"], "members": members,
        **{key: sorted({value for record in records for value in record[key]})
           for key in linked_fields},
    }


def derive_union(report, warnings=None):
    v2 = report["version"] >= 2
    if report["version"] < 3 and report["isolation"]["mode"] == "single_path":
        require(report["paths"]["B"]["status"] == "skipped", "single_path 模式需要记录 B 路径跳过")
    if report["isolation"]["mode"] == "isolated":
        require(all(path["status"] != "skipped" for path in report["paths"].values()),
                "已跳过的路径不能标记为双路隔离执行")

    indexes = path_indexes(report)
    candidates = indexes["candidates"]
    plan = report["fusion_plan"]
    separated = set()
    for relation in plan["relations"]:
        endpoints = [relation["from_id"], relation["to_id"]]
        check_references(endpoints, candidates, "候选关联")
        require(endpoints[0] != endpoints[1], f"{endpoints[0]} 不应与自身建立候选关联")
        if v2 and relation["type"] in {"competing", "different_mechanism", "incompatible"}:
            separated.add(frozenset(endpoints))
    fused = []
    grouped = set()
    for group in plan["groups"]:
        members = group["members"]
        check_references(members, candidates, group["id"])
        require(not grouped.intersection(members), f"{group['id']} 重复合并了原始候选")
        records = [candidates[key] for key in members]
        require(len({item["kind"] for item in records}) == 1, f"{group['id']} 的候选类型不同")
        require(not any(pair <= set(members) for pair in separated),
                f"{group['id']} 合并了需要分别筛选的候选")
        fused.append(fused_record(group, records, "candidate_union"))
        grouped.update(members)

    for identifier in candidates.keys() - grouped:
        item = candidates[identifier]
        singleton = {"id": f"F-{identifier}", "label": item["label"],
                     "members": [identifier], "reason": "保留原始候选"}
        fused.append(fused_record(singleton, [item], "candidate_union"))

    for item in plan["combinations"]:
        check_references(item["members"], candidates, item["id"])
        check_evidence_links(item, indexes["evidence"], indexes["mechanisms"], v2=v2)
        combination = {**item, "reason": item["reasoning"]}
        fused.append(fused_record(combination, [item], "fusion_inference"))

    for item in report.get("review_hypotheses", []):
        check_evidence_links(item, indexes["evidence"], indexes["mechanisms"], v2=True)
        hypothesis = {**item, "reason": item["reasoning"], "members": []}
        fused.append(fused_record(hypothesis, [item], "review_hypothesis"))

    fused = sorted(fused, key=lambda item: item["id"])
    index(fused, "融合结果")
    return {
        "source_groups": group_sources(indexes["sources"], plan["study_links"],
                                       v2=v2, warnings=warnings),
        "fused_candidates": fused,
    }


def validate_report(report, *, for_review=False):
    warnings = []
    check_schema(report, "report")
    derived = derive_union(report, warnings)
    for field, items in derived.items():
        expected = index(items, field)
        require(index(report[field], field) == expected, f"{field} 与原记录及融合计划不一致")
    candidate_ids = {item["id"] for item in derived["fused_candidates"]}
    facts = index(report["facts"], "已知信息")
    observations = index(report["observations"], "观测")
    evidence = {item["id"]: item for path in report["paths"].values() for item in path["evidence"]}
    assessed = set()
    for item in report["screening"]:
        key = item["candidate_id"]
        require(key not in assessed, f"{key} 重复筛选")
        assessed.add(key)
        check_references(item["fact_ids"], facts, key)
        check_references(item["observation_ids"], observations, key)
        check_references(item["evidence_ids"], evidence, key)
        if item["tier"] == "excluded":
            require(any(facts[fact_id]["status"] == "confirmed" for fact_id in item["fact_ids"]),
                    f"{key} 的硬性排除缺少已确认事实")
        if report["version"] >= 2:
            check_assessment(item, facts, report["version"])
            if item["tier"] in {"priority", "excluded"}:
                require(all(evidence[reference]["access"] not in {"metadata", "search_snippet"}
                            for reference in item["evidence_ids"]),
                        f"{key} 使用检索线索作为优先验证或硬性排除的依据")
    require(assessed == candidate_ids,
            f"筛选覆盖有误，缺少 {sorted(candidate_ids - assessed)}，多出 {sorted(assessed - candidate_ids)}")
    if report["version"] >= 2:
        check_comparisons(report)
        if report["version"] == 3:
            check_predictions(report, candidate_ids, evidence, for_review)
        if not for_review:
            check_review(report, evidence)
    return warnings


def check_predictions(report, ids, evidence, for_review):
    predicted = set()
    for row in report["predictions"]:
        key = row["candidate_id"]
        check_references([key, *row["rivals"]], ids, "预测")
        require(key not in row["rivals"], f"{key} 不能与自身竞争")
        if not for_review:  # workflow.prepare checks hidden IDs against the private plan
            check_references(row.get("holdout_ids", []), set(f["id"] for f in
                             report["facts"] + report["observations"]), "保留验证")
        predicted.add(key)
    candidates = index(report["fused_candidates"], "融合候选")
    mechanisms = path_indexes(report)["mechanisms"]
    original = {x["id"] for x in candidates.values() if x["origin"] != "review_hypothesis"}
    corrections = {} if for_review else {
        c["evidence_id"]: c["access"] for c in report.get("review", {}).get("evidence_corrections", [])}
    for row in report["screening"]:
        key = row["candidate_id"]
        require(key in candidates, f"筛选引用未知候选 {key}")
        candidate = candidates[key]
        linked = set(candidate["support_ids"] + candidate["counter_ids"])
        for mid in candidate["mechanism_ids"]:
            linked.update(mechanisms[mid]["support_ids"] + mechanisms[mid]["counter_ids"])
        require(set(row["evidence_ids"]) <= linked or row.get("derivation"),
                f"{key} 引用原命题以外的证据，需要解释关联")
        if row["tier"] == "priority":
            require(key in predicted, f"{key} 缺少可区分的预测")
        if row["tier"] == "excluded":
            require(key in original and (for_review or report.get("review", {}).get("status") == "independent"),
                    f"{key} 未经独立复核不能硬排除")
        for ref in row["evidence_ids"]:
            require(corrections.get(ref, evidence[ref]["access"]) not in ("metadata", "search_snippet"),
                    f"{key} 仍引用仅为线索的 {ref}")


def check_assessment(item, facts, version):
    key = item["candidate_id"]
    if item["tier"] == "priority":
        if version == 3:
            require(item["observation_ids"] or item["fact_ids"], f"{key} 缺少与样品的关联")
            require(item["evidence_ids"] or item.get("derivation")
                    or any(facts[i]["status"] == "confirmed" for i in item["fact_ids"]),
                    f"{key} 未知量不能独立支持优先项，需证据、确认事实或明确推导")
            require(item.get("next_check"), f"{key} 缺少验证方向")
            return
        require(item["observation_ids"] and (item["fact_ids"] or item["evidence_ids"])
                and item.get("next_check"), f"{key} 优先验证缺少观测、依据或验证方向")
    if item["tier"] == "excluded":
        conflict = item.get("conflict")
        require(conflict and conflict["fact_id"] in item["fact_ids"]
                and facts[conflict["fact_id"]]["status"] == "confirmed",
                f"{key} 的硬性排除缺少针对明确成立条件的确认事实和冲突理由")


def check_comparisons(report):
    owner = {member: candidate["id"] for candidate in report["fused_candidates"]
             if candidate["origin"] == "candidate_union" for member in candidate["members"]}
    screening = {item["candidate_id"]: item for item in report["screening"]}
    for relation in report["fusion_plan"]["relations"]:
        if relation["type"] != "competing":
            continue
        left, right = [screening[owner[relation[field]]] for field in ("from_id", "to_id")]
        if left["tier"] != right["tier"]:
            require(left.get("comparison") and right.get("comparison"),
                    f"{left['candidate_id']} 和 {right['candidate_id']} 分级不同，缺少比较依据")


def check_review(report, evidence):
    require("review" in report, "V2 最终报告缺少 review")
    review = report["review"]
    original_ids = {item["id"] for item in report["fused_candidates"]
                    if item["origin"] != "review_hypothesis"}
    all_ids = {item["id"] for item in report["fused_candidates"]}
    judgment_ids = [item["candidate_id"] for item in review["judgments"]]
    if report.get("review_mode") == "not_started":
        require(review["status"] == "degraded" and not judgment_ids, "未派发不得标为独立复核或填写逐项判断")
    else:
        require(set(judgment_ids) == original_ids and len(judgment_ids) == len(original_ids),
                "复核判断必须逐项覆盖复核前的融合候选")
    findings = index(review["findings"], "科研复核问题")
    check_references([row["candidate_id"] for row in findings.values() if "candidate_id" in row],
                     all_ids, "科研复核")
    resolved = {row.get("candidate_id") for row in findings.values()}
    final = {item["candidate_id"]: item["tier"] for item in report["screening"]}
    for item in review["judgments"]:
        key = item["candidate_id"]
        require(item["tier"] == final[key] or key in resolved, f"{key} 缺少复核分歧处理说明")
        require(final[key] != "excluded" or item["tier"] == "excluded",
                f"{key} 的硬排除存在复核分歧，应退回待验证")
    corrections = review.get("evidence_corrections", [])
    ranking = {"metadata": 0, "search_snippet": 0, "abstract": 1,
               "full_text_excerpt": 2, "full_text": 3}
    seen = set()
    screening = {item["candidate_id"]: item for item in report["screening"]}
    for item in corrections:
        key = item["evidence_id"]
        require(key in evidence and key not in seen, f"{key} 的复核证据修正对象缺失或重复")
        seen.add(key)
        require(ranking[item["access"]] < ranking[evidence[key]["access"]],
                f"{key} 的访问层级修正只能降低原始查阅范围")
    invalid = {row["evidence_id"] for row in corrections
               if row["access"] in {"metadata", "search_snippet"}}
    for item in screening.values():
        if item["tier"] in {"priority", "excluded"}:
            require(not invalid.intersection(item["evidence_ids"]),
                    f"{item['candidate_id']} 仍使用已降级为线索的证据作最终依据")
    check_link_corrections(report, review, screening)


def check_link_corrections(report, review, screening):
    targets = {row["id"]: row for row in report["fused_candidates"]}
    targets.update({row["id"]: row for path in report["paths"].values()
                    for category in ("candidates", "mechanisms") for row in path[category]})
    seen = set()
    for item in review.get("evidence_link_corrections", []):
        target_id, evidence_id = item["target_id"], item["evidence_id"]
        require((target_id, evidence_id) not in seen, f"{target_id} 的证据关系修正重复")
        seen.add((target_id, evidence_id))
        require(target_id in targets, f"{target_id} 的证据关系修正对象不存在")
        target = targets[target_id]
        require(evidence_id in target["support_ids"] + target["counter_ids"],
                f"{evidence_id} 不是 {target_id} 的原始证据关系")
        if item["role"] == "irrelevant" and report["version"] == 3:
            for fused in report["fused_candidates"]:
                if (target_id in fused["members"] or target_id in fused["mechanism_ids"]):
                    require(evidence_id not in screening[fused["id"]]["evidence_ids"],
                            f"{fused['id']} 仍使用成员或机理的无关证据 {evidence_id}")
        if item["role"] == "irrelevant" and target_id in screening:
            require(evidence_id not in screening[target_id]["evidence_ids"],
                    f"{target_id} 的最终筛选仍引用被判定无关的 {evidence_id}")


def check_path(path, label):
    definitions = load_json(SCHEMA_ROOT / "report-v2.schema.json")["$defs"]
    validate_schema(path, {"$defs": definitions, "$ref": "#/$defs/path"})
    records = path_indexes({"version": 2, "paths": {label: path}})
    for item in records["sources"].values():
        source_keys(item, v2=True)


def read_dispatch(directory, label, suffix=""):
    dispatch = load_json(directory / f"audit/dispatch-{label}{suffix}.json")
    check_schema(dispatch, "dispatch")
    require(dispatch["path"] == label, f"派发记录的路径与文件名不符：{label}{suffix}")
    require(not dispatch["isolated"] or dispatch["history"] == "none",
            f"{label}{suffix} 的隔离声明与历史继承记录冲突")
    return dispatch


def normalize_response(path, label, changes):
    if not isinstance(path, dict):
        return
    if path.get("id") == label:
        del path["id"]
        changes.append(f"{label}：移除与文件名一致的顶层路径 ID")
    normalize_link_rows(path, changes)
    sources = path.get("sources")
    if not isinstance(sources, list):
        return
    for source in sources:
        if not isinstance(source, dict):
            continue
        identifier = source.get("id", label)
        accessed = source.get("accessed")
        if (isinstance(accessed, str) and re.search(r"[^0-9\s-]", accessed)
                and not re.match(r"\d{4}-\d{2}-\d{2}", accessed) and "access_notes" not in source):
            source["access_notes"] = source.pop("accessed")
            changes.append(f"{identifier}：将查阅说明从 accessed 移至 access_notes")
        publication = source.get("publication")
        if (source.get("kind") == "paper" and isinstance(publication, str)
                and publication.lower().startswith("arxiv:")
                and source.get("url") and "catalog_id" not in source):
            source["catalog_id"] = source.pop("publication")
            changes.append(f"{identifier}：将 arXiv 编号从 publication 移至 catalog_id")
        family = source.get("family")
        if (source.get("kind") == "patent" and isinstance(family, str)
                and re.fullmatch(r"Google Patents:[A-Za-z0-9._-]+", family, re.IGNORECASE)):
            source["family"] = "google-patents:" + family.split(":", 1)[1]
            changes.append(f"{identifier}：规范 Google Patents 同族命名空间")


def normalize_link_rows(path, changes):
    for field in ("mechanisms", "candidates"):
        values = path.get(field)
        if not isinstance(values, list):
            continue
        for item in values:
            if not isinstance(item, dict) or not isinstance(item.get("evidence_links"), list):
                continue
            rows = item["evidence_links"]
            if not all(isinstance(row, dict)
                       and row.keys() == {"evidence_id", "relation", "reason"}
                       and all(isinstance(value, str) for value in row.values()) for row in rows):
                continue
            if not all(isinstance(item.get(key), list) and
                       all(isinstance(value, str) for value in item[key])
                       for key in ("support_ids", "counter_ids")):
                continue
            expected = {(key, role) for role in ("support", "counter") for key in item[f"{role}_ids"]}
            actual = {(row["evidence_id"], row["relation"]) for row in rows}
            if len(actual) == len(rows) and actual == expected:
                item["evidence_links"] = {row["evidence_id"]: row["reason"] for row in rows}
                changes.append(f"{item.get('id', field)}：转换证据关联表，保留关系和理由")


def read_response(directory, label, changes=None):
    file = directory / f"audit/response-{label}.txt"
    raw = file.read_text(encoding="utf-8").strip()
    fence = re.fullmatch(r"```(?:json)?[ \t]*\r?\n(.*)\r?\n```", raw, flags=re.DOTALL)
    try:
        path = parse_json(fence[1] if fence else raw)
        normalize_response(path, label, changes if changes is not None else [])
        check_path(path, label)
    except ValueError as error:
        raise ValueError(f"{file.name}：{error}") from error
    return path


def archive_contents(directory):
    paths, dispatches, retries = {}, {}, {}
    files = []
    changes = []
    for label in "AB":
        dispatch = read_dispatch(directory, label)
        path = read_response(directory, label, changes)
        paths[label], dispatches[label] = path, dispatch
        require(path["input_summary"] == dispatch["input"],
                f"路径 {label} 的实际输入与派发记录不一致")
        require(all(value in dispatch["message"] for value in dispatch["input"]),
                f"路径 {label} 的派发消息缺少声明的输入")
        require(dispatch["message"].strip() or path["status"] in {"blocked", "skipped"},
                f"路径 {label} 缺少实际派发消息")
        if path["status"] == "skipped":
            require(label == "B" and dispatch["history"] == "not_started",
                    "只有未启动的 B 路径可记为 skipped")
        if dispatch["history"] == "not_started":
            require(path["status"] in {"blocked", "skipped"},
                    f"路径 {label} 未启动，不能标为 {path['status']}")
        prior = []
        for suffix in ("", "-1", "-2"):
            pair = [f"audit/dispatch-{label}{suffix}.json", f"audit/response-{label}{suffix}.txt"]
            if suffix and not any((directory / name).exists() for name in pair):
                continue
            if suffix:
                earlier = read_dispatch(directory, label, suffix)
                require(earlier["input"] == dispatch["input"]
                        and earlier["message"] == dispatch["message"]
                        and earlier["budget"] == dispatch["budget"],
                        f"路径 {label}{suffix} 的重试未沿用原派发消息、输入及预算")
                prior.append(suffix)
            files.extend(pair)
        require("-2" not in prior or prior == ["-1", "-2"] and path["status"] == "blocked",
                f"路径 {label} 最多重试一次，归档的第二次回复仅用于最终阻塞")
        retries[label] = int(bool(prior))
    if paths["B"]["status"] == "skipped":
        isolation = "single_path"
    elif all(dispatch["isolated"] for dispatch in dispatches.values()):
        isolation = "isolated"
    else:
        isolation = "degraded"
    manifest = {"version": 2, "isolation": isolation, "retries": retries}
    if changes:
        manifest["normalizations"] = changes
    return paths, files, manifest


def json_text(value):
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def make_manifest(directory, files, manifest):
    return {**manifest, "files": {
        name: hashlib.sha256((directory / name).read_bytes()).hexdigest()
        for name in sorted(files)
    }}


def verify_archive(directory):
    manifest = load_json(directory / "audit/manifest.json")
    require(isinstance(manifest, dict) and isinstance(manifest.get("files"), dict), "无效的冻结清单")
    # Check a fixed allowlist before joining any stored file names with the delivery directory.
    allowed = {"path-A.json", "path-B.json"} | {
        f"audit/{kind}-{label}{suffix}.{extension}"
        for label in "AB" for suffix in ("", "-1", "-2")
        for kind, extension in (("dispatch", "json"), ("response", "txt"))
    }
    require(set(manifest["files"]) <= allowed, "冻结清单含有未知文件")
    for name, expected in manifest["files"].items():
        actual = hashlib.sha256((directory / name).read_bytes()).hexdigest()
        require(actual == expected, f"{name} 与冻结摘要不符")
    paths, files, expected_manifest = archive_contents(directory)
    for label, path in paths.items():
        name = f"path-{label}.json"
        require(load_json(directory / name) == path, f"{name} 与原始回复不一致")
        files.append(name)
    require(make_manifest(directory, files, expected_manifest) == manifest, "冻结清单与本目录不一致")
    return paths, manifest


def create_json_once(path, value):
    # Publish a complete file in one operation while preserving any existing snapshot.
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as temporary:
        scratch = Path(temporary.name)
        try:
            temporary.write(json_text(value))
            temporary.flush()
            os.link(scratch, path)
        finally:
            scratch.unlink()


def freeze(directory):
    manifest_file = directory / "audit/manifest.json"
    if manifest_file.exists():
        return verify_archive(directory)[1]
    paths, files, manifest = archive_contents(directory)
    for label, path in paths.items():
        name = f"path-{label}.json"
        file = directory / name
        try:
            create_json_once(file, path)
        except FileExistsError:
            require(load_json(file) == path, f"{name} 与原始回复不一致")
        files.append(name)
    manifest = make_manifest(directory, files, manifest)
    try:
        create_json_once(manifest_file, manifest)
    except FileExistsError:
        return verify_archive(directory)[1]
    return manifest


def check_markdown(markdown, screening):
    expected = {row["candidate_id"]: row["tier"] for row in screening}
    actual = {}
    for match in re.finditer(r"^\|\s*`?([\w.-]+)`?\s*\|\s*`?([^|`]+)`?\s*\|",
                             markdown, re.MULTILINE):
        identifier, tier = match[1], match[2].strip()
        if identifier not in expected and tier not in {"priority", "conditional", "insufficient", "excluded"}:
            continue
        require(identifier not in actual, f"Markdown 重复列出候选 {identifier}")
        actual[identifier] = tier
    require(actual == expected, "Markdown 候选 ID 或筛选分级与 JSON 不一致")


def validate_delivery(directory):
    report = load_json(directory / "report.json")
    if isinstance(report, dict) and report.get("version") == 3:
        from workflow import verify
        return verify(directory)
    paths, manifest = verify_archive(directory)
    require(isinstance(report, dict) and report.get("version") == 2, "目录交付仅支持 V2 报告")
    require(report.get("paths") == paths, "报告内嵌路径与冻结记录不一致")
    warnings = validate_report(report)
    require(report["isolation"]["mode"] == manifest["isolation"], "报告隔离模式与冻结记录不一致")
    review = load_json(directory / "review.json")
    check_schema(review, "review")
    require(review == report["review"], "review.json 与报告复核记录不一致")
    check_markdown((directory / "report.md").read_text(encoding="utf-8"), report["screening"])
    return warnings


def prepare_review(report):
    require(report["version"] in (2, 3), "科研复核材料需要第 2 或 3 版报告")
    validate_report(report, for_review=True)
    require(not report.get("review_hypotheses"), "请在独立复核后追加新假设")
    records = path_indexes(report)
    candidates = sorted(report["fused_candidates"], key=lambda item: (
        hashlib.sha256(item["label"].encode()).hexdigest(), item["id"]
    ))
    candidate_map = {f"C{i}": item["id"] for i, item in enumerate(candidates, 1)}
    lookup = {original: neutral for neutral, original in candidate_map.items()}
    for item in candidates:
        if item["origin"] == "candidate_union":
            lookup.update({member: lookup[item["id"]] for member in item["members"]})
    studies = {}
    sources = records["sources"]
    groups = sorted(report["source_groups"], key=lambda group: sorted(
        sources[key]["title"] for key in group["source_ids"]))
    for i, group in enumerate(groups, 1):
        identifier = f"S{i}"
        entries = [sources[key] for key in group["source_ids"]]
        lookup.update({row["id"]: identifier for row in entries})
        locators = [{key: row[key] for key in ("title", "kind", "doi", "publication", "url")
                     if key in row} for row in entries]
        studies[identifier] = sorted({json.dumps(row, sort_keys=True, ensure_ascii=False)
                                      for row in locators})
        studies[identifier] = [json.loads(row) for row in studies[identifier]]
    evidence = {}
    signatures = {}
    ordered = sorted(records["evidence"].values(), key=lambda row: (
        lookup[row["source_id"]], row["locator"], row["statement"]))
    for row in ordered:
        claim = {key: row[key] for key in ("locator", "statement", "conditions", "limitations",
                                           "access", "basis", "section_type") if key in row}
        claim["source_id"] = lookup[row["source_id"]]
        signature = json.dumps(claim, sort_keys=True, ensure_ascii=False)
        identifier = signatures.setdefault(signature, f"E{len(evidence) + 1}")
        evidence[identifier] = claim
        lookup[row["id"]] = identifier
    mechanisms = sorted(records["mechanisms"].values(), key=lambda row: row["description"])
    lookup.update({row["id"]: f"M{i}" for i, row in enumerate(mechanisms, 1)})
    pattern = re.compile(r"(?<![A-Za-z0-9_.-])(?:" + "|".join(
        re.escape(key) for key in sorted(lookup, key=len, reverse=True)) + r")(?![A-Za-z0-9_.-])") if lookup else None

    def clean(value):
        if isinstance(value, dict):
            result = {}
            for key, item in value.items():
                neutral = clean(key)
                cleaned = clean(item)
                if neutral in result and result[neutral] != cleaned and isinstance(cleaned, str):
                    cleaned = " / ".join(sorted({result[neutral], cleaned}))
                result[neutral] = cleaned
            return result
        if isinstance(value, list):
            result = []
            for item in value:
                cleaned = clean(item)
                if cleaned not in result:
                    result.append(cleaned)
            return result
        if isinstance(value, str) and pattern:
            if value.startswith(("http://", "https://")):
                return value
            masked = pattern.sub(lambda match: lookup[match[0]], value)
            return re.sub(r"(?:路径\s*(?:[AB]|P[0-9]+)(?![a-zA-Z0-9_-])|(?<![a-zA-Z0-9_-])(?:[AB]|P[0-9]+)\s*路(?:径)?)", "检索记录", masked)
        return value

    combinations = {row["id"]: row for row in report["fusion_plan"]["combinations"]}
    packet_rows = []
    for item in candidates:
        items = [combinations[item["id"]]] if item["id"] in combinations else [
            records["candidates"][member] for member in item["members"]
        ]
        descriptions = [clean({key: row[key] for key in (
            "reasoning", "basis", "conditions", "uncertainties", "details",
            "support_ids", "counter_ids", "evidence_links") if key in row}) for row in items]
        unique = {json.dumps(row, sort_keys=True, ensure_ascii=False) for row in descriptions}
        packet_rows.append({"id": lookup[item["id"]], "label": clean(item["label"]),
                            "kind": item["kind"], "mechanism_ids": sorted(clean(item["mechanism_ids"])),
                            "descriptions": [json.loads(row) for row in sorted(unique)]})
        if item["origin"] == "fusion_inference":
            packet_rows[-1]["component_ids"] = sorted({lookup[m] for m in item["members"]})
    packet = {
        "goal": clean(report["goal"]), "facts": clean(report["facts"]),
        "observations": clean(report["observations"]), "candidates": packet_rows,
        "studies": studies, "evidence": clean(evidence), "mechanisms": clean(mechanisms),
        "relations": clean(report["fusion_plan"]["relations"]),
    }
    packet["relations"] = [r for r in packet["relations"] if r["from_id"] != r["to_id"]]
    # Return mappings outside packet so callers can hand only the masked data to reviewers.
    return {"packet": packet, "candidate_map": candidate_map,
            "study_map": {i: sorted(k for k in sources if lookup[k] == i) for i in studies},
            "mechanism_map": {lookup[m["id"]]:m["id"] for m in mechanisms}, "evidence_map": {
        identifier: sorted(key for key in records["evidence"] if lookup[key] == identifier)
        for identifier in evidence
    }}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=(
        "fuse", "validate", "validate-input", "freeze", "validate-delivery", "prepare-review"))
    parser.add_argument("file", type=Path)
    parser.add_argument("--delivery", type=Path, help="fuse 使用的已冻结交付目录")
    args = parser.parse_args()
    try:
        require(not args.delivery or args.command == "fuse", "仅 fuse 接受 --delivery")
        if args.command == "freeze":
            print(json_text(freeze(args.file)), end="")
            return 0
        if args.command == "validate-delivery":
            print_warnings(validate_delivery(args.file))
            print("V%d 交付目录通过校验" % load_json(args.file / "report.json")["version"])
            return 0
        data = load_json(args.file)
        require(isinstance(data, dict), "根节点应为 JSON 对象")
        if args.command == "fuse":
            data = {"source_groups": [], "fused_candidates": [], **data}
            if args.delivery:
                require(data.get("version") == 2, "--delivery 仅支持 V2 报告")
                paths, manifest = verify_archive(args.delivery)
                require("paths" not in data or data["paths"] == paths, "草稿路径与冻结记录不一致")
                require(data.get("isolation", {}).get("mode") == manifest["isolation"],
                        "草稿隔离模式与冻结记录不一致")
                data["paths"] = paths
            check_schema(data, "report")
            require(not data["screening"], "融合草稿中的 screening 必须为空")
            warnings = []
            data.update(derive_union(data, warnings))
            print_warnings(warnings)
            print(json_text(data), end="")
        elif args.command == "validate-input":
            check_schema(data, "input")
            index(data.get("facts", []), "已知信息")
            index(data["observations"], "观测")
            print("输入通过校验")
        elif args.command == "prepare-review":
            print(json_text(prepare_review(data)), end="")
        else:
            print_warnings(validate_report(data))
            print("报告通过校验")
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


def print_warnings(warnings):
    for warning in warnings:
        print(f"科研复核提示：{warning}", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
