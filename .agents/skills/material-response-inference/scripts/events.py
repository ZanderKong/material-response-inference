"""M3: Append-only research event log and deterministic rebuildable snapshot."""
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import re
import secrets
import time

import project
import research_data as rd
from research_data import json_text, load_json, require


EVENT_TYPES = (
    "dispatched", "started", "update", "archived", "frozen",
    "blocked", "paused", "resumed", "invalidated", "reopened",
    "completed", "error",
)
LANE_KINDS = ("coord", "search", "follow", "review", "fusion")
EVENT_SOURCES = ("workflow", "host_adapter", "model")
PATH_RE = re.compile(r"^[A-Za-z0-9_-]{1,50}$")
USAGE_KEYS = ("calls", "search_hits", "read", "downloaded", "archived")


def now_ms():
    return int(time.time() * 1000)


def ms_to_iso(ms):
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).astimezone().isoformat(timespec="seconds")


@contextmanager
def _events_lock(run):
    run = Path(run)
    run.mkdir(parents=True, exist_ok=True)
    lock_path = run / ".events.lock"
    with lock_path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def events_log_path(run):
    return Path(run) / "events.jsonl"


def snapshot_path(run):
    return Path(run) / "events-snapshot.json"


def get_run_id(run):
    run = Path(run)
    rid_file = run / "audit" / "run-id.txt"
    if rid_file.exists():
        val = rid_file.read_text(encoding="utf-8").strip()
        if val:
            return val
    rid = f"run-{secrets.token_hex(6)}"
    rid_file.parent.mkdir(parents=True, exist_ok=True)
    project.replace_text(rid_file, rid + "\n")
    return rid


def _validate_event_input(ev):
    require(isinstance(ev, dict), "事件须为 JSON 对象")
    eid = ev.get("event_id")
    require(isinstance(eid, str) and eid.strip(), "事件缺少非空 event_id")
    path = ev.get("path")
    require(isinstance(path, str) and PATH_RE.fullmatch(path), f"无效分支标识 {path}")
    etype = ev.get("type")
    require(etype in EVENT_TYPES, f"不支持的事件类型 {etype}")
    kind = ev.get("kind", "coord" if path == "coord" else "review" if path == "review" else "fusion" if path == "fusion" else "search")
    require(kind in LANE_KINDS, f"不支持的泳道类型 {kind}")
    source = ev.get("source", "model")
    require(source in EVENT_SOURCES, f"不支持的写入来源 {source}")
    occ = ev.get("occurred_at")
    if occ is not None:
        require(type(occ) is int and 1 <= occ <= 8640000000000000, "occurred_at 须为毫秒时间戳或 null")
    parents = ev.get("parents", [])
    require(isinstance(parents, list) and all(isinstance(x, str) and x.strip() for x in parents),
            "parents 须为字符串数组")
    refs = ev.get("refs", [])
    require(isinstance(refs, list) and all(isinstance(x, str) and x.strip() for x in refs),
            "refs 须为字符串数组")
    usage = ev.get("usage")
    clean_usage = None
    if usage is not None:
        require(isinstance(usage, dict), "usage 须为对象")
        meter = usage.get("meter")
        require(isinstance(meter, str) and meter.strip(), "usage 须标明 meter 计数来源")
        clean_usage = {"meter": meter.strip()}
        for k in USAGE_KEYS:
            if k in usage and usage[k] is not None:
                require(type(usage[k]) is int and usage[k] >= 0, f"usage.{k} 须为非负整数")
                clean_usage[k] = usage[k]

    clean = {
        "event_id": eid.strip(),
        "path": path,
        "kind": kind,
        "type": etype,
        "occurred_at": occ,
        "input_version": ev.get("input_version"),
        "parents": list(dict.fromkeys(parents)),
        "refs": list(dict.fromkeys(refs)),
        "source": source,
        "detail": str(ev.get("detail", "")).strip(),
    }
    if ev.get("title"):
        clean["title"] = str(ev["title"]).strip()[:40]
    if clean_usage is not None:
        clean["usage"] = clean_usage
    return clean


def _canonical_payload(record):
    """Fields that define event identity (excluding transport seq/received_at)."""
    return {k: v for k, v in record.items() if k not in ("seq", "received_at", "run_id")}


def append_events(run, events_input):
    """Append one or a batch of events under coordinator lock and update events-snapshot.json."""
    run = Path(run)
    batch = events_input if isinstance(events_input, list) else [events_input]
    require(batch, "事件列表不能为空")
    cleaned = [_validate_event_input(e) for e in batch]

    with _events_lock(run):
        rid = get_run_id(run)
        log = events_log_path(run)
        last_seq = 0
        if log.exists():
            for line in log.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                    if isinstance(rec, dict) and isinstance(rec.get("seq"), int):
                        last_seq = max(last_seq, rec["seq"])
                except json.JSONDecodeError:
                    continue

        written = []
        with log.open("a", encoding="utf-8") as f:
            for item in cleaned:
                last_seq += 1
                rec = {
                    "run_id": rid,
                    "seq": last_seq,
                    "received_at": now_ms(),
                    **item,
                }
                f.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
                written.append(rec)
        snap = rebuild_snapshot(run, write=True)
        return {"written": len(written), "run_id": rid, "last_seq": last_seq, "snapshot": snap}


def rebuild_snapshot(run, *, write=True):
    """Deterministically reconstruct events-snapshot.json from events.jsonl."""
    run = Path(run)
    log = events_log_path(run)
    rid = get_run_id(run) if (run / "audit" / "run-id.txt").exists() else None
    lanes = {}
    edges = []
    edge_seen = set()
    anomalies = []
    seen_ids = {}
    valid_events = 0
    deduplicated = 0
    last_received_at = None
    last_occurred_at = None
    last_seq = 0

    raw_lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    for idx, line in enumerate(raw_lines, 1):
        if not line.strip():
            continue
        try:
            rec = rd.parse_json(line)
            require(isinstance(rec, dict) and "event_id" in rec and "path" in rec and "type" in rec, "字段不完整")
        except (ValueError, json.JSONDecodeError) as exc:
            kind = "truncated_tail" if idx == len(raw_lines) else "bad_line"
            anomalies.append({"kind": kind, "line": idx, "detail": str(exc)})
            continue

        if rid is None and rec.get("run_id"):
            rid = rec["run_id"]
        seq = rec.get("seq")
        if isinstance(seq, int):
            last_seq = max(last_seq, seq)
        rcv = rec.get("received_at")
        if isinstance(rcv, int):
            last_received_at = rcv if last_received_at is None else max(last_received_at, rcv)

        eid = rec["event_id"]
        canon = _canonical_payload(rec)
        if eid in seen_ids:
            if seen_ids[eid] == canon:
                deduplicated += 1
                continue
            anomalies.append({"kind": "duplicate_id_conflict", "event_id": eid, "line": idx,
                              "detail": f"重复 event_id {eid} 内容冲突"})
            continue
        seen_ids[eid] = canon
        valid_events += 1

        occ = rec.get("occurred_at")
        if isinstance(occ, int):
            last_occurred_at = occ if last_occurred_at is None else max(last_occurred_at, occ)

        path = rec["path"]
        lane = lanes.get(path)
        if lane is None:
            lane = {
                "id": path,
                "title": rec.get("title") or path,
                "kind": rec.get("kind", "search"),
                "status": "unknown",
                "dispatched": False,
                "started": False,
                "completed": False,
                "needs_review": False,
                "open_interval": False,
                "intervals": [],
                "parents": [],
                "refs": [],
                "input_version": rec.get("input_version"),
                "meters": {},
                "last_occurred_at": None,
                "last_received_at": None,
                "last_detail": "",
                "event_count": 0,
                "events": [],
            }
            lanes[path] = lane
        if rec.get("title"):
            lane["title"] = rec["title"]
        if rec.get("input_version") is not None:
            lane["input_version"] = rec["input_version"]
        lane["event_count"] += 1
        lane["last_received_at"] = rcv if lane["last_received_at"] is None else max(lane["last_received_at"], rcv or 0)
        if rec.get("detail"):
            lane["last_detail"] = rec["detail"]

        # Lineage (explicit parents only; never inferred from time)
        for p in rec.get("parents", []):
            if p not in lane["parents"]:
                lane["parents"].append(p)
            ek = (p, path)
            if ek not in edge_seen:
                edge_seen.add(ek)
                edges.append({"from": p, "to": path, "event_id": eid, "reason": rec.get("detail", "")})
        for r in rec.get("refs", []):
            if r not in lane["refs"]:
                lane["refs"].append(r)

        # Out-of-order check
        if occ is not None and lane["last_occurred_at"] is not None and occ < lane["last_occurred_at"]:
            lane["needs_review"] = True
            anomalies.append({"kind": "out_of_order", "path": path, "event_id": eid,
                              "detail": f"{path} 时间乱序：{occ} < {lane['last_occurred_at']}"})
        if occ is not None:
            lane["last_occurred_at"] = occ if lane["last_occurred_at"] is None else max(lane["last_occurred_at"], occ)

        # State transitions (dispatched != started; never fabricate completion)
        etype = rec["type"]
        if etype == "dispatched":
            lane["dispatched"] = True
            if lane["status"] == "unknown":
                lane["status"] = "dispatched"
        elif etype in ("started", "resumed", "reopened"):
            lane["started"] = True
            lane["completed"] = False
            lane["status"] = "running"
            if occ is not None:
                if lane["open_interval"]:
                    lane["needs_review"] = True
                    anomalies.append({"kind": "duplicate_start", "path": path, "event_id": eid,
                                      "detail": f"{path} 未结束前重复开始"})
                else:
                    lane["intervals"].append([occ, occ])
                    lane["open_interval"] = True
        elif etype == "update":
            if lane["status"] in ("unknown", "dispatched"):
                lane["status"] = "running"
            if occ is not None:
                if lane["open_interval"]:
                    lane["intervals"][-1][1] = max(lane["intervals"][-1][1], occ)
                else:
                    lane["needs_review"] = True
                    anomalies.append({"kind": "missing_start", "path": path, "event_id": eid,
                                      "detail": f"{path} 收到 update 但缺少 started 事件"})
                    lane["intervals"].append([occ, occ])
        elif etype in ("paused", "blocked", "error", "invalidated"):
            lane["status"] = etype
            if occ is not None and lane["open_interval"]:
                lane["intervals"][-1][1] = max(lane["intervals"][-1][1], occ)
            lane["open_interval"] = False
        elif etype in ("completed", "archived", "frozen"):
            if etype == "completed":
                lane["completed"] = True
            lane["status"] = etype
            if occ is not None:
                if lane["open_interval"]:
                    lane["intervals"][-1][1] = max(lane["intervals"][-1][1], occ)
                elif not lane["intervals"]:
                    lane["intervals"].append([occ, occ])
            lane["open_interval"] = False

        # Usage tracking per meter (deltas computed only within same meter!)
        usage = rec.get("usage")
        if usage:
            meter = usage["meter"]
            mstate = lane["meters"].setdefault(meter, {"meter": meter, "last": {}, "totals": {}, "anomalies": 0})
            for k in USAGE_KEYS:
                if k not in usage:
                    continue
                val = usage[k]
                prev = mstate["last"].get(k)
                if prev is not None and val < prev:
                    mstate["anomalies"] += 1
                    lane["needs_review"] = True
                    anomalies.append({"kind": "meter_regression", "path": path, "meter": meter,
                                      "event_id": eid, "detail": f"{path}/{meter} {k} 回退 {val} < {prev}"})
                mstate["last"][k] = val
                mstate["totals"][k] = max(mstate["totals"].get(k, 0), val)

        lane["events"].append({
            "seq": seq,
            "event_id": eid,
            "type": etype,
            "occurred_at": occ,
            "received_at": rcv,
            "source": rec.get("source"),
            "detail": rec.get("detail", ""),
        })

    # Aggregate totals per meter across lanes (never mixing meters)
    meter_totals = {}
    for lane in lanes.values():
        for meter, mstate in lane["meters"].items():
            agg = meter_totals.setdefault(meter, {k: 0 for k in USAGE_KEYS})
            for k, v in mstate["totals"].items():
                agg[k] += v

    # Keep lane list deterministically sorted
    ordered_lanes = [lanes[k] for k in sorted(lanes)]
    snap = {
        "schema": "mri-events-snapshot-v2.3",
        "run_id": rid,
        "last_seq": last_seq,
        "valid_events": valid_events,
        "deduplicated": deduplicated,
        "last_occurred_at": last_occurred_at,
        "last_occurred_iso": ms_to_iso(last_occurred_at),
        "last_received_at": last_received_at,
        "last_received_iso": ms_to_iso(last_received_at),
        "has_timestamps": last_occurred_at is not None,
        "lanes": ordered_lanes,
        "edges": edges,
        "meter_totals": meter_totals,
        "anomalies": anomalies,
    }
    if write:
        run.mkdir(parents=True, exist_ok=True)
        project.replace_text(snapshot_path(run), json_text(snap))
    return snap


def load_snapshot(run):
    """Load events-snapshot.json, automatically rebuilding from events.jsonl if missing or corrupted."""
    run = Path(run)
    sp = snapshot_path(run)
    if sp.exists():
        try:
            snap = load_json(sp)
            if isinstance(snap, dict) and snap.get("schema") == "mri-events-snapshot-v2.3":
                return snap
        except (ValueError, OSError):
            pass
    return rebuild_snapshot(run, write=True)
