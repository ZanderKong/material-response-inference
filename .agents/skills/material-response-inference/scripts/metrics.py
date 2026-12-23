#!/usr/bin/env python3
"""Local run-telemetry aggregator for material-response-inference.

Scans project runs (`report.json`, `events.jsonl`, `audit/receipt-*.json`, `audit/events-*.json`)
and outputs operational monitoring metrics (evidence-depth ratios, snippet warnings,
blind-review divergence rate, tool usage distribution, model-tier breakdown, and stage
wall-clock durations) for the workspace Monitoring tab.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

MODEL_HINT_RE = re.compile(
    r"(?:model|模型)\s*[:=：]\s*([A-Za-z0-9._/\-() ]{2,48})", re.IGNORECASE
)


def _load_json_safe(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _load_jsonl_safe(path):
    p = Path(path)
    if not p.exists():
        return []
    rows = []
    try:
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    except OSError:
        return []
    return rows


def discover_run_dirs(project_root, explicit_run=None):
    project_root = Path(project_root)
    runs = {}
    if explicit_run:
        rp = Path(explicit_run).resolve()
        if rp.exists():
            runs[rp.name] = rp
    if project_root.exists():
        for child in sorted(project_root.iterdir()):
            if child.is_dir() and not child.is_symlink():
                if any((child / marker).exists() for marker in ("report.json", "events.jsonl", "audit/plan.json")):
                    runs[child.name] = child.resolve()
        if any((project_root / marker).exists() for marker in ("report.json", "events.jsonl", "audit/plan.json")):
            runs["."] = project_root.resolve()
    return runs


def collect_run_metrics(run_dir, *, run_name=None):
    run_dir = Path(run_dir)
    name = run_name or run_dir.name
    report = _load_json_safe(run_dir / "report.json")
    events = _load_jsonl_safe(run_dir / "events.jsonl")
    audit_dir = run_dir / "audit"

    # 1. Evidence depth & search_snippet warning
    ev_levels = Counter()
    total_queries = 0
    total_sources = 0
    path_count = 0
    if report:
        paths = report.get("paths", {})
        path_count = len(paths)
        for pdata in paths.values():
            total_queries += len(pdata.get("queries", []))
            total_sources += len(pdata.get("sources", []))
            for ev in pdata.get("evidence", []):
                ev_levels[ev.get("access", "search_snippet")] += 1
        for corr in report.get("review", {}).get("evidence_corrections", []):
            old_acc = corr.get("previous_access")
            new_acc = corr.get("access")
            if old_acc and ev_levels[old_acc] > 0:
                ev_levels[old_acc] -= 1
            if new_acc:
                ev_levels[new_acc] += 1

    total_ev = sum(ev_levels.values())
    snippet_count = ev_levels.get("search_snippet", 0)
    snippet_ratio = round(snippet_count / total_ev, 4) if total_ev else 0.0
    snippet_warning = bool(total_ev >= 5 and snippet_ratio >= 0.7)

    # 2. Candidate tiers & blind review divergence
    screening = report.get("screening", []) if report else []
    tier_counts = Counter(s.get("tier", "insufficient") for s in screening)
    final_tiers = {s["candidate_id"]: s.get("tier") for s in screening if "candidate_id" in s}
    judgments = report.get("review", {}).get("judgments", []) if report else []
    diverged = 0
    judged = 0
    for j in judgments:
        cid = j.get("candidate_id")
        if cid in final_tiers:
            judged += 1
            if j.get("tier") != final_tiers[cid]:
                diverged += 1
    divergence_rate = round(diverged / judged, 4) if judged else 0.0

    # 3. Model tier distribution & tool usage from receipts and audit event traces
    model_counts = Counter()
    tool_counts = Counter()
    if audit_dir.exists():
        for rec_file in sorted(audit_dir.glob("receipt-*.json")):
            rec = _load_json_safe(rec_file)
            if not isinstance(rec, dict):
                continue
            model_name = rec.get("model")
            if not model_name:
                m = MODEL_HINT_RE.search(str(rec.get("notes", "")))
                model_name = m.group(1).strip() if m else "unrecorded"
            model_counts[model_name] += 1
        for ev_file in sorted(audit_dir.glob("events-*.json")):
            trace = _load_json_safe(ev_file)
            if isinstance(trace, dict) and isinstance(trace.get("events"), list):
                for item in trace["events"]:
                    et = item.get("type")
                    if et:
                        tool_counts[et] += 1

    # 4. Stage wall-clock durations from events.jsonl
    stage_timings = {}
    if events:
        ts_by_type = {}
        all_ts = []
        for ev in events:
            ts = ev.get("occurred_at")
            if isinstance(ts, (int, float)):
                all_ts.append(ts)
                etype = ev.get("type", "other")
                ts_by_type.setdefault(etype, []).append(ts)
            if ev.get("source"):
                tool_counts[f"event:{ev['source']}"] += 1
        if all_ts:
            stage_timings["total_wall_seconds"] = round((max(all_ts) - min(all_ts)) / 1000.0, 2)
        if "dispatched" in ts_by_type and "frozen" in ts_by_type:
            dur = (max(ts_by_type["frozen"]) - min(ts_by_type["dispatched"])) / 1000.0
            stage_timings["dispatch_to_freeze_seconds"] = round(max(0.0, dur), 2)

    snap = (report or {}).get("intake_snapshot") or {}
    return {
        "run": name,
        "has_report": report is not None,
        "snapshot_version": snap.get("snapshot_version"),
        "revision": (report or {}).get("revision"),
        "review_mode": (report or {}).get("review_mode"),
        "paths": path_count,
        "queries": total_queries,
        "sources": total_sources,
        "evidence_total": total_ev,
        "evidence_levels": dict(ev_levels),
        "snippet_ratio": snippet_ratio,
        "snippet_warning": snippet_warning,
        "candidates_total": len(screening),
        "tiers": dict(tier_counts),
        "blind_review": {
            "judged": judged,
            "diverged": diverged,
            "divergence_rate": divergence_rate,
        },
        "models": dict(model_counts),
        "tools": dict(tool_counts),
        "timings": stage_timings,
        "events_count": len(events),
    }


def collect_project_metrics(project_root, *, explicit_run=None):
    runs = discover_run_dirs(project_root, explicit_run=explicit_run)
    run_metrics = [
        collect_run_metrics(rpath, run_name=rname)
        for rname, rpath in runs.items()
    ]
    return {
        "project": str(Path(project_root).resolve()),
        "run_count": len(run_metrics),
        "runs": run_metrics,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project_dir", type=Path, help="项目目录或单个轮次目录")
    parser.add_argument("--run", type=Path, default=None, help="可选：额外指定轮次目录")
    args = parser.parse_args()
    res = collect_project_metrics(args.project_dir, explicit_run=args.run)
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
