"""V2.3 intake verification, authorization boundaries, version locking, and reread approvals."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path
import re
import secrets

import project
import research_data as rd
from research_data import check_schema, json_text, load_json, require


SAFE_EXT = re.compile(r"^\.[A-Za-z0-9]{1,10}$")
MEDIA_BY_EXT = {
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".webp": "image", ".gif": "image", ".svg": "image",
    ".pdf": "pdf",
    ".csv": "table", ".tsv": "table", ".xlsx": "table", ".xls": "table",
    ".txt": "text", ".md": "text", ".json": "text",
}
UPGRADE_WORDS = ("已确认", "确认含有", "确定为", "只检出", "证实为")
NEGATED_CLAIM = re.compile(r"(?:尚未|不能|无法|未能|未|不)(?:确认含有|确定为|证实为|只检出)")


class ConflictError(ValueError):
    """Raised when optimistic concurrency version check fails."""
    def __init__(self, message, diff):
        super().__init__(message)
        self.diff = diff


def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def sha256_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


@contextmanager
def project_lock(root):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    lock_path = root / ".project.lock"
    with lock_path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def intake_dir(root):
    return Path(root) / "intake"


def draft_path(root):
    return intake_dir(root) / "draft.json"


def rereads_path(root):
    return intake_dir(root) / "rereads.json"


def snapshots_dir(root):
    return intake_dir(root) / "snapshots"


def files_dir(root):
    return intake_dir(root) / "files"


def has_intake(root):
    return draft_path(root).exists()


def _check_public_boundary(entry, public_text):
    require(isinstance(public_text, str) and public_text.strip(),
            f"{entry['id']} 允许检索时须提供公开表述")
    if entry["status"] != "confirmed":
        claim = NEGATED_CLAIM.sub("", public_text)
        require(not any(word in claim for word in UPGRADE_WORDS),
                f"{entry['id']} 公开文本可能强化不确定信息，请保留原有边界")


def validate_draft(draft):
    check_schema(draft, "intake")
    artifacts = rd.index(draft["artifacts"], "原件")
    entries = rd.index(draft["entries"], "资料条目")
    rd.index(draft["questions"], "研究问题")
    rd.index(draft["requests"], "补充建议")
    for art in artifacts.values():
        if art.get("sample"):
            require(art["sample"] in draft["samples"], f"{art['id']} 未知样品 {art['sample']}")
        rd.index(art["regions"], f"{art['id']} 覆盖区域")
    for eid, entry in entries.items():
        require(entry["sample"] in draft["samples"], f"{eid} 未知样品 {entry['sample']}")
        if entry.get("artifact_id"):
            require(entry["artifact_id"] in artifacts, f"{eid} 引用了未知原件 {entry['artifact_id']}")
        rd.check_references(entry.get("related", []), entries, eid)
        require(eid not in entry.get("related", []), f"{eid} 自引用")
        require((entry["status"] == "target") == (entry["kind"] == "target"), f"{eid} 目标与实测混用")
    for did, dec in draft["decisions"].items():
        require(did == dec["entry_id"], f"决定键 {did} 与 entry_id 不符")
        require(did in entries, f"决定引用了未知条目 {did}")
        if dec["disposition"] == "unused" or dec["use"] == "unused":
            require(dec["audience"] == "local_only" and not dec.get("public"),
                    f"{did} 暂不使用时不得设置公开权限或公开表述")
        elif dec["use"] in ("search", "assist"):
            require(dec["audience"] in ("public_search", "external_review"),
                    f"{did} 用于检索或辅助时须显式授权公开范围")
            require(entries[did]["sample_attribution"] != "not_belongs",
                    f"{did} 已否认属于目标样品，不能作为目标样品检索输入")
            _check_public_boundary(entries[did], dec.get("public", ""))
        else:
            require(dec["audience"] == "local_only" and not dec.get("public"),
                    f"{did} 为仅本地用途 {dec['use']}，不得设置公开权限或公开表述")


def load_draft(root):
    path = draft_path(root)
    require(path.exists(), "项目尚未初始化 V2.3 资料核对草稿")
    draft = load_json(path)
    validate_draft(draft)
    return draft


def _diff_draft(current_draft, expected_version):
    return {
        "expected_draft_version": expected_version,
        "actual_draft_version": current_draft["draft_version"],
        "confirmed_snapshot": current_draft.get("confirmed_snapshot"),
        "updated_at": current_draft.get("updated_at"),
        "entry_versions": {e["id"]: e["version"] for e in current_draft["entries"]},
    }


def _write_draft(root, draft, expected_version=None):
    path = draft_path(root)
    if path.exists():
        existing = load_json(path)
        if expected_version is not None and existing["draft_version"] != expected_version:
            raise ConflictError(
                f"草稿版本冲突：期望 {expected_version}，当前 {existing['draft_version']}",
                _diff_draft(existing, expected_version),
            )
        draft["draft_version"] = existing["draft_version"] + 1
    else:
        draft["draft_version"] = 1
    draft["updated_at"] = now_iso()
    validate_draft(draft)
    intake_dir(root).mkdir(parents=True, exist_ok=True)
    project.replace_text(path, json_text(draft))
    return draft


def init_draft(root, payload):
    """Initialize a new V2.3 intake draft."""
    root = Path(root)
    with project_lock(root):
        require(not draft_path(root).exists(), "草稿已存在，请通过更新接口修改")
        require(isinstance(payload, dict), "需要草稿初始化对象")
        draft = {
            "draft_version": 1,
            "goal": payload["goal"],
            "scope": payload.get("scope", "balanced"),
            "verification": payload.get("verification", "balanced"),
            "samples": payload["samples"],
            "artifacts": [],
            "entries": [],
            "decisions": {},
            "questions": payload.get("questions", []),
            "requests": payload.get("requests", []),
            "confirmed_snapshot": None,
            "confirmed_draft_version": None,
        }
        return _write_draft(root, draft)


def update_settings(root, payload, *, expected_version=None):
    """Update goal, scope, verification, samples, questions, or requests in draft."""
    root = Path(root)
    with project_lock(root):
        draft = load_draft(root)
        for key in ("goal", "scope", "verification", "samples", "questions", "requests"):
            if key in payload:
                draft[key] = payload[key]
        return _write_draft(root, draft, expected_version=expected_version)


def import_artifact(
    root,
    *,
    source_path=None,
    content_bytes=None,
    name=None,
    media_type=None,
    sample=None,
    summary="",
    regions=None,
    unreadable_note="",
    channel="cli",
    expected_version=None,
):
    """Import an original file or text note into intake/files with content hashing and versioning."""
    root = Path(root)
    if source_path is not None:
        src = Path(source_path)
        require(src.exists() and src.is_file(), f"找不到原件文件 {src}")
        raw = src.read_bytes()
        orig_name = name or src.name
    else:
        require(content_bytes is not None, "需要提供 source_path 或 content_bytes")
        raw = content_bytes if isinstance(content_bytes, (bytes, bytearray)) else str(content_bytes).encode("utf-8")
        orig_name = name or "note.txt"
    clean_name = Path(orig_name).name
    require(clean_name and clean_name not in (".", ".."), "无效原件文件名")
    ext = Path(clean_name).suffix.lower()
    if ext and not SAFE_EXT.fullmatch(ext):
        ext = ".bin"
    detected_media = media_type or MEDIA_BY_EXT.get(ext, "other")
    digest_hex = sha256_bytes(raw)

    with project_lock(root):
        draft = load_draft(root)
        if sample is not None:
            require(sample in draft["samples"], f"未知样品 {sample}")
        existing = next((a for a in draft["artifacts"] if a["name"] == clean_name), None)
        if existing and existing["sha256"] == digest_hex:
            return {"artifact": existing, "status": "unchanged", "draft_version": draft["draft_version"]}

        if existing:
            art_id = existing["id"]
            version = existing["version"] + 1
            # Content changed: bump linked entry versions so stale confirmations cannot survive.
            for entry in draft["entries"]:
                if entry.get("artifact_id") == art_id:
                    entry["version"] += 1
        else:
            existing_ids = {a["id"] for a in draft["artifacts"]}
            idx = len(existing_ids) + 1
            while f"A{idx}" in existing_ids:
                idx += 1
            art_id = f"A{idx}"
            version = 1

        fdir = files_dir(root)
        fdir.mkdir(parents=True, exist_ok=True)
        rel_name = f"{art_id}_v{version}{ext or '.bin'}"
        dest = (fdir / rel_name).resolve()
        require(dest.is_relative_to(fdir.resolve()), "非法存储路径")
        dest.write_bytes(raw)

        reg_list = regions
        if reg_list is None:
            if unreadable_note:
                reg_list = [{"id": "R1", "label": "全文/全图", "status": "unreadable", "note": unreadable_note}]
            else:
                reg_list = [{"id": "R1", "label": "主体区域", "status": "uncovered"}]

        artifact = {
            "id": art_id,
            "name": clean_name,
            "media_type": detected_media,
            "sha256": digest_hex,
            "version": version,
            "stored_path": f"intake/files/{rel_name}",
            "size_bytes": len(raw),
            "summary": summary,
            "regions": reg_list,
            "imported_at": now_iso(),
            "channel": channel,
        }
        if sample:
            artifact["sample"] = sample
        if unreadable_note:
            artifact["unreadable_note"] = unreadable_note

        if existing:
            draft["artifacts"] = [artifact if a["id"] == art_id else a for a in draft["artifacts"]]
        else:
            draft["artifacts"].append(artifact)
        saved = _write_draft(root, draft, expected_version=expected_version)
        return {
            "artifact": artifact,
            "status": "updated_version" if existing else "imported",
            "draft_version": saved["draft_version"],
        }


def update_artifact_regions(root, artifact_id, regions, *, expected_version=None):
    """Update coverage checklist for an artifact."""
    root = Path(root)
    with project_lock(root):
        draft = load_draft(root)
        found = False
        for art in draft["artifacts"]:
            if art["id"] == artifact_id:
                art["regions"] = regions
                found = True
                break
        require(found, f"未知原件 {artifact_id}")
        saved = _write_draft(root, draft, expected_version=expected_version)
        return {"artifact_id": artifact_id, "draft_version": saved["draft_version"]}


def upsert_entry(root, payload, *, expected_version=None):
    """Add or revise an intake entry. Any semantic edit bumps entry.version and invalidates prior decision."""
    root = Path(root)
    with project_lock(root):
        draft = load_draft(root)
        entries_by_id = {e["id"]: e for e in draft["entries"]}
        eid = payload.get("id")
        if not eid:
            idx = len(entries_by_id) + 1
            while f"E{idx}" in entries_by_id:
                idx += 1
            eid = f"E{idx}"

        old = entries_by_id.get(eid)
        version = old["version"] + 1 if old else 1
        entry = {
            "id": eid,
            "version": version,
            "sample": payload["sample"],
            "kind": payload["kind"],
            "original_text": payload["original_text"],
            "status": payload.get("status", "uncertain"),
            "sample_attribution": payload.get("sample_attribution", "belongs"),
            "source": payload["source"],
        }
        for optional in (
            "artifact_id", "locator", "ai_transcription", "interpretation", "basis_ids",
            "doubts", "user_revision", "method", "value", "unit", "conditions",
            "uncertainty", "detection_limit", "related", "audit", "source_entries", "reread_grant_id",
        ):
            if optional in payload and payload[optional] is not None:
                entry[optional] = payload[optional]

        if old:
            draft["entries"] = [entry if e["id"] == eid else e for e in draft["entries"]]
        else:
            draft["entries"].append(entry)
            draft["decisions"][eid] = {
                "entry_id": eid,
                "entry_version": version,
                "disposition": "pending",
                "use": "planning",
                "audience": "local_only",
                "confirmed_by": "none",
            }
        saved = _write_draft(root, draft, expected_version=expected_version)
        return {"entry": entry, "draft_version": saved["draft_version"]}


def split_entry(root, entry_id, new_entries, *, expected_version=None):
    """Split one entry into multiple entries while preserving full source_entries lineage."""
    root = Path(root)
    require(isinstance(new_entries, list) and len(new_entries) >= 2, "拆分至少产生 2 条新条目")
    with project_lock(root):
        draft = load_draft(root)
        by_id = rd.index(draft["entries"], "资料条目")
        require(entry_id in by_id, f"未知条目 {entry_id}")
        parent = by_id[entry_id]
        # Mark original entry as unused so history is preserved, and create children referencing it.
        draft["decisions"][entry_id] = {
            "entry_id": entry_id,
            "entry_version": parent["version"],
            "disposition": "unused",
            "use": "unused",
            "audience": "local_only",
            "confirmed_by": "cli",
            "confirmed_at": now_iso(),
            "note": f"已拆分为 {len(new_entries)} 条",
        }
        created = []
        existing_ids = set(by_id)
        for item in new_entries:
            cid = item.get("id")
            if not cid:
                idx = len(existing_ids) + 1
                while f"E{idx}" in existing_ids:
                    idx += 1
                cid = f"E{idx}"
            existing_ids.add(cid)
            child = {
                "id": cid,
                "version": 1,
                "sample": item.get("sample", parent["sample"]),
                "kind": item.get("kind", parent["kind"]),
                "original_text": item.get("original_text", parent["original_text"]),
                "status": item.get("status", parent["status"]),
                "sample_attribution": item.get("sample_attribution", parent["sample_attribution"]),
                "source": item.get("source", parent["source"]),
                "source_entries": list(dict.fromkeys([*parent.get("source_entries", []), entry_id])),
            }
            for opt in ("artifact_id", "locator", "ai_transcription", "interpretation", "doubts", "user_revision",
                        "method", "value", "unit", "conditions", "uncertainty", "detection_limit"):
                if opt in item:
                    child[opt] = item[opt]
                elif opt in parent:
                    child[opt] = deepcopy(parent[opt])
            draft["entries"].append(child)
            draft["decisions"][cid] = {
                "entry_id": cid,
                "entry_version": 1,
                "disposition": "pending",
                "use": "planning",
                "audience": "local_only",
                "confirmed_by": "none",
            }
            created.append(cid)
        saved = _write_draft(root, draft, expected_version=expected_version)
        return {"split_from": entry_id, "created": created, "draft_version": saved["draft_version"]}


def decide(root, payload, *, expected_version=None):
    """Record a single entry's verification & authorization decision without altering scientific status."""
    root = Path(root)
    with project_lock(root):
        draft = load_draft(root)
        entries = rd.index(draft["entries"], "资料条目")
        eid = payload["entry_id"]
        require(eid in entries, f"未知条目 {eid}")
        entry = entries[eid]
        if "entry_version" in payload:
            require(payload["entry_version"] == entry["version"],
                    f"{eid} 条目已更新至版本 {entry['version']}，拒绝过期决定（提交版本 {payload['entry_version']}）")

        disposition = payload["disposition"]
        use = payload.get("use", "unused" if disposition == "unused" else "planning")
        audience = payload.get("audience", "local_only")
        decision = {
            "entry_id": eid,
            "entry_version": entry["version"],
            "disposition": disposition,
            "use": use,
            "audience": audience,
            "confirmed_by": payload.get("confirmed_by", "cli"),
            "confirmed_at": now_iso(),
        }
        if payload.get("public"):
            decision["public"] = payload["public"]
        if payload.get("note"):
            decision["note"] = payload["note"]
        if payload.get("batch_id"):
            decision["batch_id"] = payload["batch_id"]
        if payload.get("acknowledged_risks"):
            decision["acknowledged_risks"] = payload["acknowledged_risks"]

        draft["decisions"][eid] = decision
        saved = _write_draft(root, draft, expected_version=expected_version)
        return {"decision": decision, "draft_version": saved["draft_version"]}


def bulk_decide(
    root,
    items,
    *,
    batch_id=None,
    allow_public_expansion=False,
    acknowledge_risks=False,
    confirmed_by="cli",
    expected_version=None,
):
    """Apply bulk decisions with per-item records and strict guardrails for conflicts/naming/public scope."""
    root = Path(root)
    require(isinstance(items, list) and items, "批量操作需要至少一条决定")
    bid = batch_id or f"B-{secrets.token_hex(4)}"
    with project_lock(root):
        draft = load_draft(root)
        entries = rd.index(draft["entries"], "资料条目")
        results = []
        for item in items:
            eid = item["entry_id"]
            require(eid in entries, f"未知条目 {eid}")
            entry = entries[eid]
            if "entry_version" in item:
                require(item["entry_version"] == entry["version"],
                        f"批量项 {eid} 版本过期：当前 {entry['version']}，提交 {item['entry_version']}")
            risks = []
            if entry["sample_attribution"] == "cross_sample_conflict":
                risks.append("cross_sample_conflict")
            if entry["status"] == "conflicting":
                risks.append("conflicting_status")
            if entry["kind"] == "substance":
                risks.append("key_substance_naming")
            if risks and not acknowledge_risks:
                raise ValueError(
                    f"批量操作拦截 {eid}：含高风险项 {', '.join(risks)}，须单独核对或显式确认风险"
                )
            prev = draft["decisions"].get(eid, {})
            new_audience = item.get("audience", "local_only")
            prev_audience = prev.get("audience", "local_only")
            expanding = (prev_audience == "local_only" and new_audience != "local_only") or (
                prev_audience == "public_search" and new_audience == "external_review"
            )
            if expanding and not allow_public_expansion:
                raise ValueError(
                    f"批量操作拦截 {eid}：新增或扩大公开权限（{prev_audience} → {new_audience}）不能默认勾选"
                )
            disposition = item["disposition"]
            use = item.get("use", "unused" if disposition == "unused" else "planning")
            dec = {
                "entry_id": eid,
                "entry_version": entry["version"],
                "disposition": disposition,
                "use": use,
                "audience": new_audience,
                "confirmed_by": item.get("confirmed_by", confirmed_by),
                "confirmed_at": now_iso(),
                "batch_id": bid,
            }
            if item.get("public"):
                dec["public"] = item["public"]
            if item.get("note"):
                dec["note"] = item["note"]
            if risks:
                dec["acknowledged_risks"] = risks
            draft["decisions"][eid] = dec
            results.append({"entry_id": eid, "disposition": disposition, "use": use, "audience": new_audience})
        saved = _write_draft(root, draft, expected_version=expected_version)
        return {"batch_id": bid, "count": len(results), "results": results, "draft_version": saved["draft_version"]}


def pending_summary(root):
    """Return full checklist of entries, stale/pending items, uncovered regions, and public disclosure preview."""
    draft = load_draft(root)
    pending_entries = []
    stale_entries = []
    decided_entries = []
    public_preview = []
    for entry in draft["entries"]:
        eid = entry["id"]
        dec = draft["decisions"].get(eid)
        if not dec or dec["disposition"] == "pending":
            pending_entries.append(eid)
        elif dec["entry_version"] != entry["version"]:
            stale_entries.append({"entry_id": eid, "entry_version": entry["version"],
                                  "decided_version": dec["entry_version"]})
        else:
            decided_entries.append(eid)
            if dec["use"] in ("search", "assist") and dec["disposition"] != "unused":
                public_preview.append({
                    "entry_id": eid,
                    "entry_version": entry["version"],
                    "use": dec["use"],
                    "audience": dec["audience"],
                    "status": entry["status"],
                    "public": dec.get("public", ""),
                })
    uncovered_regions = []
    unreadable_regions = []
    for art in draft["artifacts"]:
        for reg in art["regions"]:
            item = {"artifact_id": art["id"], "artifact_name": art["name"], "region_id": reg["id"],
                    "label": reg["label"], "note": reg.get("note", "")}
            if reg["status"] == "uncovered":
                uncovered_regions.append(item)
            elif reg["status"] == "unreadable":
                unreadable_regions.append(item)
    ready = not pending_entries and not stale_entries and not uncovered_regions
    return {
        "draft_version": draft["draft_version"],
        "confirmed_snapshot": draft.get("confirmed_snapshot"),
        "confirmed_draft_version": draft.get("confirmed_draft_version"),
        "ready_to_confirm": ready,
        "local_only_if_confirmed": not any(p["use"] == "search" for p in public_preview),
        "pending_entries": pending_entries,
        "stale_entries": stale_entries,
        "decided_entries": decided_entries,
        "uncovered_regions": uncovered_regions,
        "unreadable_regions": unreadable_regions,
        "public_preview": public_preview,
    }


def _entry_to_record(entry, dec):
    text = entry.get("user_revision") or entry.get("ai_transcription") or entry["original_text"]
    rec = {
        "id": entry["id"],
        "sample": entry["sample"],
        "kind": entry["kind"],
        "text": text,
        "status": entry["status"],
        "source": entry["source"] + (f" ({entry['locator']})" if entry.get("locator") else ""),
        "use": dec["use"],
    }
    if dec["use"] in ("search", "assist"):
        rec["public"] = dec["public"]
    for opt in ("method", "value", "unit", "conditions", "uncertainty", "detection_limit", "related", "audit"):
        if opt in entry and entry[opt] is not None:
            rec[opt] = deepcopy(entry[opt])
    return rec


def confirm_snapshot(root, *, channel="cli", confirmed_by="cli", expected_draft_version=None):
    """Lock an effective snapshot after checking every entry and coverage region."""
    root = Path(root)
    with project_lock(root):
        draft = load_draft(root)
        if expected_draft_version is not None and draft["draft_version"] != expected_draft_version:
            raise ConflictError(
                f"确认版本已过期：期望草稿版本 {expected_draft_version}，当前 {draft['draft_version']}",
                _diff_draft(draft, expected_draft_version),
            )
        summary = pending_summary(root)
        require(not summary["pending_entries"],
                f"存在未处置条目，拒绝生效：{', '.join(summary['pending_entries'])}")
        require(not summary["stale_entries"],
                f"存在内容已变但未重新确认的条目：{', '.join(x['entry_id'] for x in summary['stale_entries'])}")
        require(not summary["uncovered_regions"],
                f"原件覆盖清单存在未处理区域：{', '.join(x['artifact_id'] + ':' + x['region_id'] for x in summary['uncovered_regions'])}")

        active_records = []
        entry_versions = {}
        retracted = []
        active_ids = set()
        for entry in draft["entries"]:
            eid = entry["id"]
            dec = draft["decisions"][eid]
            if dec["disposition"] == "unused" or dec["use"] == "unused":
                retracted.append(eid)
                continue
            active_ids.add(eid)
            entry_versions[eid] = entry["version"]
            active_records.append(_entry_to_record(entry, dec))

        require(active_records, "至少保留一条有效资料才能生成生效快照")
        # Strip related references pointing to unused entries
        for rec in active_records:
            if "related" in rec:
                kept = [r for r in rec["related"] if r in active_ids]
                if kept:
                    rec["related"] = kept
                else:
                    rec.pop("related", None)

        local_only = not any(r["use"] == "search" for r in active_records)
        rec_use = {r["id"]: r["use"] for r in active_records}
        active_questions = [
            {k: v for k, v in q.items() if k != "enabled"}
            for q in draft["questions"]
            if q.get("enabled", True)
            and all(rec_use.get(k) == "search" for k in q["inputs"])
            and all(rec_use.get(k) in ("search", "assist") for k in q.get("assist", []))
        ]
        active_requests = [
            r for r in draft["requests"]
            if all(k in active_ids for k in r["records"])
        ]

        sdir = snapshots_dir(root)
        sdir.mkdir(parents=True, exist_ok=True)
        existing_snaps = sorted(int(p.stem) for p in sdir.glob("*.json") if p.stem.isdigit())
        snap_ver = (existing_snaps[-1] + 1) if existing_snaps else 1
        confirmed_at = now_iso()

        snapshot_body = {
            "snapshot_version": snap_ver,
            "draft_version": draft["draft_version"],
            "confirmed_at": confirmed_at,
            "channel": channel,
            "confirmed_by": confirmed_by,
            "local_only": local_only,
            "goal": draft["goal"],
            "scope": draft["scope"],
            "verification": draft["verification"],
            "samples": draft["samples"],
            "artifacts": deepcopy(draft["artifacts"]),
            "entries": deepcopy(draft["entries"]),
            "decisions": deepcopy(draft["decisions"]),
            "entry_versions": entry_versions,
            "retracted_entries": retracted,
            "public_summary": summary["public_preview"],
            "questions": active_questions,
            "requests": active_requests,
        }
        snap_sha = project.digest(snapshot_body)
        snapshot = {**snapshot_body, "snapshot_sha256": snap_sha}
        project.once(sdir / f"{snap_ver}.json", snapshot)

        proj_payload = {
            "goal": draft["goal"],
            "scope": draft["scope"],
            "verification": draft["verification"],
            "samples": draft["samples"],
            "records": active_records,
            "questions": active_questions,
            "requests": active_requests,
            "intake_meta": {
                "snapshot_version": snap_ver,
                "snapshot_sha256": snap_sha,
                "draft_version": draft["draft_version"],
                "confirmed_at": confirmed_at,
                "channel": channel,
                "local_only": local_only,
                "entry_versions": entry_versions,
                "retracted_entries": retracted,
            },
        }
        proj_state = project.save(root, proj_payload)

        draft["confirmed_snapshot"] = snap_ver
        draft["confirmed_draft_version"] = draft["draft_version"]
        draft["updated_at"] = confirmed_at
        project.replace_text(draft_path(root), json_text(draft))
        return {
            "snapshot_version": snap_ver,
            "snapshot_sha256": snap_sha,
            "project_revision": proj_state["revision"],
            "local_only": local_only,
            "active_entries": len(active_records),
            "retracted_entries": retracted,
            "public_count": len(summary["public_preview"]),
            "confirmed_at": confirmed_at,
            "channel": channel,
        }


def load_snapshot(root, version=None):
    sdir = snapshots_dir(root)
    if version is None:
        draft = load_draft(root)
        version = draft.get("confirmed_snapshot")
        require(version is not None, "当前草稿尚未确认生效，请先确认有效版本")
    snap = load_json(sdir / f"{version}.json")
    body = {k: v for k, v in snap.items() if k != "snapshot_sha256"}
    require(project.digest(body) == snap["snapshot_sha256"], f"生效快照 v{version} 摘要不符")
    return snap


def export_draft(root):
    """Export review draft for offline file-mode inspection/editing (cannot auto-start research)."""
    draft = load_draft(root)
    return {
        "format": "mri-intake-draft-v2.3",
        "exported_at": now_iso(),
        "read_only_notice": "离线导出草稿仅供讨论与离线修订，导回后须显式确认才能生效。",
        "draft": draft,
        "summary": pending_summary(root),
    }


def import_draft_file(root, exported, *, expected_version=None):
    """Import an offline-edited draft back into intake/draft.json without auto-confirming."""
    require(isinstance(exported, dict) and exported.get("format") == "mri-intake-draft-v2.3",
            "无效的离线核对草稿格式")
    incoming = deepcopy(exported["draft"])
    incoming["confirmed_snapshot"] = None
    incoming["confirmed_draft_version"] = None
    root = Path(root)
    with project_lock(root):
        if draft_path(root).exists():
            current_draft = load_draft(root)
            incoming["confirmed_snapshot"] = current_draft.get("confirmed_snapshot")
            incoming["confirmed_draft_version"] = current_draft.get("confirmed_draft_version")
        return _write_draft(root, incoming, expected_version=expected_version)


def import_legacy_project(root):
    """Explicitly import a V2.1/V2.2 current.json into a pending V2.3 draft without fabricating authorization."""
    root = Path(root)
    with project_lock(root):
        require(not draft_path(root).exists(), "已存在 V2.3 草稿，无需重复导入旧项目")
        state = project.current(root)
        data = state["data"]
        entries = []
        decisions = {}
        for row in data["records"]:
            entry = {
                "id": row["id"],
                "version": 1,
                "sample": row["sample"],
                "kind": row["kind"],
                "original_text": row["text"],
                "status": row["status"],
                "sample_attribution": "belongs",
                "source": row["source"],
            }
            for opt in ("method", "value", "unit", "conditions", "uncertainty", "detection_limit", "related", "audit"):
                if opt in row:
                    entry[opt] = deepcopy(row[opt])
            entries.append(entry)
            # Never fabricate historical authorization; start as pending & local_only.
            decisions[row["id"]] = {
                "entry_id": row["id"],
                "entry_version": 1,
                "disposition": "pending",
                "use": "planning",
                "audience": "local_only",
                "confirmed_by": "none",
                "note": f"从旧版项目 revision {state['revision']} 导入，请重新核对授权",
            }
        draft = {
            "draft_version": 1,
            "goal": data["goal"],
            "scope": data.get("scope", "balanced"),
            "verification": data.get("verification", "balanced"),
            "samples": deepcopy(data["samples"]),
            "artifacts": [],
            "entries": entries,
            "decisions": decisions,
            "questions": deepcopy(data.get("questions", [])),
            "requests": deepcopy(data.get("requests", [])),
            "confirmed_snapshot": None,
            "confirmed_draft_version": None,
        }
        return _write_draft(root, draft)


# --- M2: Original Artifact Reread Approval Lifecycle ---

def _load_rereads(root):
    path = rereads_path(root)
    return load_json(path) if path.exists() else {"requests": []}


def _save_rereads(root, data):
    intake_dir(root).mkdir(parents=True, exist_ok=True)
    project.replace_text(rereads_path(root), json_text(data))


def list_rereads(root):
    return _load_rereads(root)["requests"]


def request_reread(root, payload):
    """Submit a request to re-extract, measure, calculate, or reattribute an original artifact."""
    root = Path(root)
    with project_lock(root):
        draft = load_draft(root)
        artifacts = rd.index(draft["artifacts"], "原件")
        art_id = payload["artifact_id"]
        require(art_id in artifacts, f"未知原件 {art_id}")
        op = payload["operation"]
        require(op in ("reextract", "measure", "calculate", "reattribute"), f"不支持的重读操作 {op}")
        for field in ("scope", "reason", "impact"):
            require(isinstance(payload.get(field), str) and payload[field].strip(), f"重读申请缺少 {field}")
        store = _load_rereads(root)
        rid = f"RR{len(store['requests']) + 1}"
        item = {
            "id": rid,
            "artifact_id": art_id,
            "artifact_version": artifacts[art_id]["version"],
            "operation": op,
            "scope": payload["scope"],
            "reason": payload["reason"],
            "impact": payload["impact"],
            "skippable": bool(payload.get("skippable", True)),
            "affected_branches": payload.get("affected_branches", []),
            "status": "requested",
            "requested_at": now_iso(),
            "approved_scope": None,
            "grant_token": None,
            "decided_at": None,
            "decided_by": None,
            "consumed_at": None,
            "produced_entry_ids": [],
        }
        store["requests"].append(item)
        _save_rereads(root, store)
        return item


def decide_reread(root, reread_id, *, decision, approved_scope=None, decided_by="cli"):
    """Approve (with single-use scoped token) or decline a reread request."""
    require(decision in ("approved", "declined"), "重读审批结果须为 approved 或 declined")
    root = Path(root)
    with project_lock(root):
        store = _load_rereads(root)
        item = next((r for r in store["requests"] if r["id"] == reread_id), None)
        require(item is not None, f"未知重读申请 {reread_id}")
        require(item["status"] == "requested", f"重读申请 {reread_id} 状态为 {item['status']}，不可重复审批")
        item["status"] = decision
        item["decided_at"] = now_iso()
        item["decided_by"] = decided_by
        if decision == "approved":
            item["approved_scope"] = approved_scope or item["scope"]
            item["grant_token"] = f"grant-{reread_id}-{secrets.token_hex(6)}"
        _save_rereads(root, store)
        return item


def consume_reread(root, reread_id, grant_token, entry_payload, *, operation=None, scope=None, expected_version=None):
    """Consume a single-use approved reread grant to add a pending draft entry (must still be confirmed)."""
    root = Path(root)
    with project_lock(root):
        store = _load_rereads(root)
        item = next((r for r in store["requests"] if r["id"] == reread_id), None)
        require(item is not None, f"未知重读申请 {reread_id}")
        require(item["status"] == "approved", f"重读申请 {reread_id} 未获批准或已使用（当前 {item['status']}）")
        require(item["grant_token"] == grant_token, "重读授权凭据不匹配")
        if operation is not None:
            require(operation == item["operation"], f"重读操作越权：批准 {item['operation']}，尝试 {operation}")
        if scope is not None:
            require(scope == item["approved_scope"], f"重读范围越权：批准 {item['approved_scope']}，尝试 {scope}")
        require(entry_payload.get("artifact_id", item["artifact_id"]) == item["artifact_id"],
                "重读结果原件与批准原件不符")

        # Mark consumed before writing entry
        item["status"] = "consumed"
        item["consumed_at"] = now_iso()
        enriched = {**entry_payload, "artifact_id": item["artifact_id"], "reread_grant_id": reread_id}
        # Re-use unlocked internal helper via direct draft manipulation
        draft = load_draft(root)
        entries_by_id = {e["id"]: e for e in draft["entries"]}
        eid = enriched.get("id")
        if not eid:
            idx = len(entries_by_id) + 1
            while f"E{idx}" in entries_by_id:
                idx += 1
            eid = f"E{idx}"
        old = entries_by_id.get(eid)
        version = old["version"] + 1 if old else 1
        entry = {
            "id": eid,
            "version": version,
            "sample": enriched["sample"],
            "kind": enriched["kind"],
            "original_text": enriched["original_text"],
            "status": enriched.get("status", "uncertain"),
            "sample_attribution": enriched.get("sample_attribution", "belongs"),
            "source": enriched["source"],
            "artifact_id": item["artifact_id"],
            "reread_grant_id": reread_id,
        }
        for optional in (
            "locator", "ai_transcription", "interpretation", "basis_ids",
            "doubts", "user_revision", "method", "value", "unit", "conditions",
            "uncertainty", "detection_limit", "related", "audit", "source_entries",
        ):
            if optional in enriched and enriched[optional] is not None:
                entry[optional] = enriched[optional]
        if old:
            draft["entries"] = [entry if e["id"] == eid else e for e in draft["entries"]]
        else:
            draft["entries"].append(entry)
        # Always require re-confirmation for reread results!
        draft["decisions"][eid] = {
            "entry_id": eid,
            "entry_version": version,
            "disposition": "pending",
            "use": "planning",
            "audience": "local_only",
            "confirmed_by": "none",
            "note": f"来自重读 {reread_id}，须用户再次确认后方可使用",
        }
        saved = _write_draft(root, draft, expected_version=expected_version)
        item["produced_entry_ids"].append(eid)
        _save_rereads(root, store)
        return {"reread": item, "entry": entry, "draft_version": saved["draft_version"]}
