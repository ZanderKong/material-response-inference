"""M4: Optional local-only HTTP server (127.0.0.1) and offline HTML exporter for V2.3 workspace."""
import argparse
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import re
import secrets
from urllib.parse import parse_qs, urlparse

import doc_render
import events as events_mod
import intake as intake_mod
import metrics as metrics_mod
import project
import research_data as rd
import tools_registry
import workflow


ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
SAFE_DELIVERABLE = re.compile(
    r"^(?:report\.md|report\.json|review\.json|brief\.md|brief\.html|brief\.pdf|research\.html|views\.html|path-P[1-9][0-9]*\.json)$"
)
SAFE_RUN_NAME = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
MAX_BODY_BYTES = 25 * 1024 * 1024  # 25 MB upload cap


def _resolve_within(base, target):
    base_res = Path(base).resolve()
    target_res = Path(target).resolve()
    if not target_res.is_relative_to(base_res):
        raise ValueError("路径越界或符号链接逃逸，已拒绝访问")
    return target_res


def _discover_runs(project_root, explicit_run=None):
    project_root = Path(project_root)
    runs = {}
    if explicit_run:
        rpath = Path(explicit_run).resolve()
        if rpath.exists():
            runs[rpath.name] = rpath
    for candidate in sorted(project_root.iterdir()) if project_root.exists() else []:
        if candidate.is_dir() and not candidate.is_symlink():
            if (candidate / "audit" / "plan.json").exists() or (candidate / "events.jsonl").exists():
                runs[candidate.name] = candidate.resolve()
    if (project_root / "audit" / "plan.json").exists() or (project_root / "events.jsonl").exists():
        runs["."] = project_root.resolve()
    return runs


def collect_run_details(run_dir):
    """Collect read-only run telemetry, branch details, invalidations, and deliverables."""
    run_dir = Path(run_dir)
    snap = events_mod.load_snapshot(run_dir)
    plan_info = None
    branches = {}
    if (run_dir / "audit" / "plan.json").exists():
        try:
            plan_info = workflow.read_plan(run_dir)
        except (ValueError, OSError):
            plan_info = rd.load_json(run_dir / "audit" / "plan.json")
    if plan_info:
        for label, route in plan_info.get("routes", {}).items():
            detail = {
                "id": label,
                "focus": route.get("focus"),
                "mode": route.get("mode", "discovery"),
                "primary": route.get("primary", []),
                "assist": route.get("assist", []),
                "parents": route.get("parents", []),
                "allowed_inputs": route.get("input", []),
                "tasks": route.get("tasks", []),
                "archived": False,
                "status": "pending",
                "queries": [],
                "sources": [],
                "candidates": [],
                "stop_reason": "",
                "gaps": [],
            }
            pfile = run_dir / f"path-{label}.json"
            if pfile.exists():
                try:
                    pdata = rd.load_json(pfile)
                    detail.update({
                        "archived": True,
                        "status": pdata.get("status", "unknown"),
                        "queries": pdata.get("queries", []),
                        "sources": [
                            {
                                "id": s.get("id"),
                                "title": s.get("title"),
                                "url": s.get("url"),
                                "kind": s.get("kind"),
                                "access_levels": sorted({
                                    e.get("access") for e in pdata.get("evidence", [])
                                    if e.get("source_id") == s.get("id")
                                }),
                            }
                            for s in pdata.get("sources", [])
                        ],
                        "candidates": [
                            {"id": c.get("id"), "label": c.get("label"), "basis": c.get("basis")}
                            for c in pdata.get("candidates", [])
                        ],
                        "stop_reason": pdata.get("stop_reason", ""),
                        "gaps": pdata.get("gaps", []),
                        "usage": pdata.get("usage", ""),
                    })
                except (ValueError, OSError):
                    pass
            branches[label] = detail
    invalidations = workflow.load_invalidations(run_dir)
    deliverables = [
        f.name for f in sorted(run_dir.iterdir())
        if f.is_file() and SAFE_DELIVERABLE.fullmatch(f.name)
    ] if run_dir.exists() else []
    report_summary = None
    if (run_dir / "report.json").exists():
        try:
            rep = rd.load_json(run_dir / "report.json")
            report_summary = {
                "summary": rep.get("summary"),
                "revision": rep.get("revision"),
                "review_mode": rep.get("review_mode"),
                "intake_snapshot": rep.get("intake_snapshot"),
                "premise_checks": rep.get("premise_checks", []),
                "invalidated_entries": rep.get("invalidated_entries", []),
                "priorities": [
                    {
                        "candidate_id": s["candidate_id"],
                        "reason": s["reason"],
                        "next_check": s.get("next_check", ""),
                        "fact_ids": s.get("fact_ids", []),
                        "observation_ids": s.get("observation_ids", []),
                        "evidence_ids": s.get("evidence_ids", []),
                    }
                    for s in rep.get("screening", []) if s.get("tier") == "priority"
                ],
            }
        except (ValueError, OSError):
            pass
    return {
        "snapshot": snap,
        "branches": branches,
        "invalidations": invalidations,
        "deliverables": deliverables,
        "report_summary": report_summary,
        "batches": plan_info.get("batches", []) if plan_info else [],
    }


def collect_workspace_state(project_root, explicit_run=None):
    project_root = Path(project_root)
    has_draft = intake_mod.has_intake(project_root)
    draft = intake_mod.load_draft(project_root) if has_draft else None
    pending = intake_mod.pending_summary(project_root) if has_draft else None
    rereads = intake_mod.list_rereads(project_root) if has_draft else []
    preview = None
    if (project_root / "current.json").exists():
        try:
            cur = project.current(project_root)
            preview = project.preview_routes(cur["data"])
        except (ValueError, OSError):
            preview = None
    runs = _discover_runs(project_root, explicit_run)
    active_run_name = next(iter(runs), None)
    run_details = collect_run_details(runs[active_run_name]) if active_run_name else None
    return {
        "has_draft": has_draft,
        "draft": draft,
        "pending": pending,
        "rereads": rereads,
        "preview": preview,
        "runs": list(runs.keys()),
        "active_run": active_run_name,
        "run_details": run_details,
    }


def export_offline_html(project_root, out_path, *, run_dir=None):
    """Export a standalone read-only + draft-export HTML file that works without a server."""
    template = (ASSETS_DIR / "workspace.html").read_text(encoding="utf-8")
    state = collect_workspace_state(project_root, explicit_run=run_dir)
    # Prevent closing </script> injection in embedded JSON
    safe_json = json.dumps(state, ensure_ascii=False).replace("</", "<\\/")
    html = (
        template
        .replace("@@MODE@@", "offline")
        .replace("@@TOKEN@@", "")
        .replace("@@INITIAL_STATE@@", safe_json)
    )
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    project.replace_text(out, html)
    return {"exported": str(out), "mode": "offline", "has_draft": state["has_draft"]}


def make_handler(project_root, token, explicit_run=None, *, registry_path=None, keyring_backend=None):
    project_root = Path(project_root).resolve()

    class WorkspaceHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _allowed_hosts(self):
            port = self.server.server_address[1]
            return {f"127.0.0.1:{port}", f"localhost:{port}"}

        def _check_host(self):
            host = self.headers.get("Host", "")
            return host in self._allowed_hosts()

        def _check_origin(self):
            origin = self.headers.get("Origin")
            if not origin:
                return True
            parsed = urlparse(origin)
            return parsed.scheme == "http" and parsed.netloc in self._allowed_hosts()

        def _check_token(self, query_params=None):
            hdr = self.headers.get("X-MRI-Token", "")
            if secrets.compare_digest(hdr, token):
                return True
            if query_params:
                qtok = (query_params.get("token") or [""])[0]
                if secrets.compare_digest(qtok, token):
                    return True
            return False

        def _send_json(self, status, payload):
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json_body(self):
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length < 0 or length > MAX_BODY_BYTES:
                raise ValueError("请求体超过限制")
            raw = self.rfile.read(length) if length else b"{}"
            return rd.parse_json(raw.decode("utf-8"))

        def do_GET(self):
            if not self._check_host():
                return self._send_json(403, {"error": "非法 Host 头"})
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            if path == "/":
                template = (ASSETS_DIR / "workspace.html").read_text(encoding="utf-8")
                html = (
                    template
                    .replace("@@MODE@@", "live")
                    .replace("@@TOKEN@@", token)
                    .replace("@@INITIAL_STATE@@", "null")
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data: blob:; frame-src 'self'; connect-src 'self'; frame-ancestors 'none'",
                )
                self.end_headers()
                self.wfile.write(html)
                return

            if not self._check_token(qs if path.startswith(("/artifact/", "/deliverable/")) else None):
                return self._send_json(401, {"error": "缺少或无效的会话令牌"})

            try:
                if path == "/api/state":
                    return self._send_json(200, collect_workspace_state(project_root, explicit_run=explicit_run))

                if path == "/api/events":
                    runs = _discover_runs(project_root, explicit_run)
                    rname = (qs.get("run") or [next(iter(runs), "")])[0]
                    if rname not in runs:
                        return self._send_json(404, {"error": f"未知研究轮次 {rname}"})
                    return self._send_json(200, collect_run_details(runs[rname]))

                if path == "/api/intake/export":
                    return self._send_json(200, intake_mod.export_draft(project_root))

                if path == "/api/tools":
                    desc_id = (qs.get("describe") or [""])[0].strip()
                    if desc_id:
                        return self._send_json(
                            200,
                            tools_registry.describe_tool(
                                desc_id, registry_path=registry_path, keyring_backend=keyring_backend
                            ),
                        )
                    return self._send_json(
                        200,
                        {
                            "tools": tools_registry.list_tools(
                                registry_path=registry_path, keyring_backend=keyring_backend
                            )
                        },
                    )

                if path == "/api/metrics":
                    return self._send_json(
                        200,
                        metrics_mod.collect_project_metrics(project_root, explicit_run=explicit_run),
                    )

                if path.startswith("/artifact/"):
                    art_id = path[len("/artifact/"):]
                    draft = intake_mod.load_draft(project_root)
                    art = next((a for a in draft["artifacts"] if a["id"] == art_id), None)
                    if not art or not art.get("stored_path"):
                        return self._send_json(404, {"error": "未找到原件"})
                    fdir = intake_mod.files_dir(project_root)
                    target = _resolve_within(fdir, project_root / art["stored_path"])
                    raw = target.read_bytes()
                    ctype, _ = mimetypes.guess_type(target.name)
                    ctype = ctype or "application/octet-stream"
                    self.send_response(200)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(raw)))
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Content-Security-Policy", "default-src 'none'; sandbox")
                    if target.suffix.lower() in (".html", ".htm", ".svg", ".js", ".xml"):
                        self.send_header("Content-Disposition", f'attachment; filename="{target.name}"')
                    self.end_headers()
                    self.wfile.write(raw)
                    return

                if path.startswith("/deliverable/"):
                    parts = path[len("/deliverable/"):].split("/", 1)
                    if len(parts) != 2:
                        return self._send_json(400, {"error": "无效交付路径"})
                    rname, fname = parts
                    runs = _discover_runs(project_root, explicit_run)
                    if rname not in runs or not SAFE_DELIVERABLE.fullmatch(fname):
                        return self._send_json(404, {"error": "未找到允许查看的交付文件"})
                    target = _resolve_within(runs[rname], runs[rname] / fname)
                    raw = target.read_bytes()
                    ctype, _ = mimetypes.guess_type(target.name)
                    ctype = ctype or "text/plain"
                    if target.suffix.lower() in (".html", ".htm", ".md", ".json", ".txt"):
                        ctype = f"{ctype}; charset=utf-8"
                    self.send_response(200)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(raw)))
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.end_headers()
                    self.wfile.write(raw)
                    return

                return self._send_json(404, {"error": "未知接口"})
            except intake_mod.ConflictError as exc:
                return self._send_json(409, {"error": str(exc), "diff": exc.diff})
            except (ValueError, OSError, KeyError) as exc:
                return self._send_json(400, {"error": str(exc)})

        def do_POST(self):
            if not self._check_host():
                return self._send_json(403, {"error": "非法 Host 头"})
            if not self._check_origin():
                return self._send_json(403, {"error": "拒绝跨域写入"})
            if not self._check_token():
                return self._send_json(401, {"error": "缺少或无效的会话令牌"})
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json_body()
                if path == "/api/intake/init":
                    res = intake_mod.init_draft(project_root, body)
                elif path == "/api/intake/settings":
                    res = intake_mod.update_settings(project_root, body, expected_version=body.get("expected_version"))
                elif path == "/api/intake/import":
                    raw = None
                    if body.get("content_base64") is not None:
                        raw = base64.b64decode(body["content_base64"], validate=True)
                    elif body.get("content_text") is not None:
                        raw = str(body["content_text"]).encode("utf-8")
                    res = intake_mod.import_artifact(
                        project_root,
                        content_bytes=raw,
                        name=body.get("name"),
                        media_type=body.get("media_type"),
                        sample=body.get("sample"),
                        summary=body.get("summary", ""),
                        regions=body.get("regions"),
                        unreadable_note=body.get("unreadable_note", ""),
                        channel="ui",
                        expected_version=body.get("expected_version"),
                    )
                elif path == "/api/intake/regions":
                    res = intake_mod.update_artifact_regions(
                        project_root, body["artifact_id"], body["regions"],
                        expected_version=body.get("expected_version"),
                    )
                elif path == "/api/intake/entry":
                    res = intake_mod.upsert_entry(project_root, body, expected_version=body.get("expected_version"))
                elif path == "/api/intake/split":
                    res = intake_mod.split_entry(
                        project_root, body["entry_id"], body["entries"],
                        expected_version=body.get("expected_version"),
                    )
                elif path == "/api/intake/decide":
                    body = {**body, "confirmed_by": "user_ui"}
                    res = intake_mod.decide(project_root, body, expected_version=body.get("expected_version"))
                elif path == "/api/intake/bulk":
                    res = intake_mod.bulk_decide(
                        project_root,
                        body["items"],
                        batch_id=body.get("batch_id"),
                        allow_public_expansion=bool(body.get("allow_public_expansion", False)),
                        acknowledge_risks=bool(body.get("acknowledge_risks", False)),
                        confirmed_by="user_ui",
                        expected_version=body.get("expected_version"),
                    )
                elif path == "/api/intake/confirm":
                    res = intake_mod.confirm_snapshot(
                        project_root,
                        channel="ui",
                        confirmed_by="user_ui",
                        expected_draft_version=body.get("expected_draft_version"),
                    )
                elif path == "/api/intake/import-draft":
                    res = intake_mod.import_draft_file(
                        project_root, body["exported"],
                        expected_version=body.get("expected_version"),
                    )
                elif path == "/api/reread/decide":
                    res = intake_mod.decide_reread(
                        project_root,
                        body["id"],
                        decision=body["decision"],
                        approved_scope=body.get("approved_scope"),
                        decided_by="user_ui",
                    )
                elif path == "/api/tools":
                    res = tools_registry.add_tool(body, registry_path=registry_path)
                elif path == "/api/tools/key":
                    res = tools_registry.set_key(
                        body.get("tool_id", ""),
                        body.get("secret", ""),
                        keyring_backend=keyring_backend,
                    )
                elif path == "/api/align/decide":
                    runs = _discover_runs(project_root, explicit_run)
                    rname = body.get("run") or next(iter(runs), None)
                    if not rname or rname not in runs:
                        return self._send_json(404, {"error": f"未知研究轮次 {rname}"})
                    run_dir = runs[rname]
                    decision = str(body.get("decision", "")).strip()
                    topic = str(body.get("topic", "")).strip()
                    if not decision or not topic:
                        raise ValueError("topic 与 decision 为必填项")
                    record = {
                        "id": body.get("id") or f"align-{events_mod.now_ms()}",
                        "topic": topic,
                        "decision": decision,
                        "note": str(body.get("note", "")).strip(),
                        "decided_by": "user_ui",
                        "decided_at": events_mod.now_ms(),
                    }
                    align_log = run_dir / "audit" / "align-decisions.jsonl"
                    align_log.parent.mkdir(parents=True, exist_ok=True)
                    with align_log.open("a", encoding="utf-8") as fh:
                        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
                    events_mod.append_events(run_dir, {
                        "event_id": record["id"],
                        "path": "coord",
                        "kind": "coord",
                        "type": "update",
                        "occurred_at": record["decided_at"],
                        "source": "workflow",
                        "detail": f"需求对齐确认：{topic} -> {decision}",
                    })
                    res = record
                elif path == "/api/deliverables/export":
                    runs = _discover_runs(project_root, explicit_run)
                    rname = body.get("run") or next(iter(runs), None)
                    if not rname or rname not in runs:
                        return self._send_json(404, {"error": f"未知研究轮次 {rname}"})
                    run_dir = runs[rname]
                    export_pdf = bool(body.get("pdf", False))
                    res = doc_render.render_run_brief(run_dir, export_pdf=export_pdf)
                else:
                    return self._send_json(404, {"error": "未知写入接口"})
                return self._send_json(200, res)
            except intake_mod.ConflictError as exc:
                return self._send_json(409, {"error": str(exc), "diff": exc.diff})
            except (ValueError, OSError, KeyError, TypeError, RuntimeError) as exc:
                return self._send_json(400, {"error": str(exc)})

        def do_DELETE(self):
            if not self._check_host():
                return self._send_json(403, {"error": "非法 Host 头"})
            if not self._check_origin():
                return self._send_json(403, {"error": "拒绝跨域写入"})
            if not self._check_token():
                return self._send_json(401, {"error": "缺少或无效的会话令牌"})
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            try:
                body = self._read_json_body() if int(self.headers.get("Content-Length", "0") or "0") > 0 else {}
                if path == "/api/tools":
                    tid = (qs.get("id") or [body.get("id", "")])[0].strip()
                    res = tools_registry.remove_tool(tid, registry_path=registry_path)
                elif path == "/api/tools/key":
                    tid = (qs.get("tool_id") or [body.get("tool_id", "")])[0].strip()
                    res = tools_registry.delete_key(tid, keyring_backend=keyring_backend)
                else:
                    return self._send_json(404, {"error": "未知删除接口"})
                return self._send_json(200, res)
            except (ValueError, OSError, KeyError, TypeError, RuntimeError) as exc:
                return self._send_json(400, {"error": str(exc)})

    return WorkspaceHandler


def create_server(project_root, *, port=0, explicit_run=None, token=None, registry_path=None, keyring_backend=None):
    tok = token or secrets.token_urlsafe(24)
    handler = make_handler(
        project_root,
        tok,
        explicit_run=explicit_run,
        registry_path=registry_path,
        keyring_backend=keyring_backend,
    )
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
    actual_port = httpd.server_address[1]
    return httpd, actual_port, tok


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True, help="本地研究项目目录")
    parser.add_argument("--run", type=Path, default=None, help="可选：当前研究轮次目录")
    parser.add_argument("--port", type=int, default=8765, help="监听端口（仅绑定 127.0.0.1，0 为随机端口）")
    parser.add_argument("--export-offline", type=Path, default=None, help="导出离线单文件 HTML 并退出")
    args = parser.parse_args()

    if args.export_offline:
        res = export_offline_html(args.project, args.export_offline, run_dir=args.run)
        print(json.dumps(res, ensure_ascii=False))
        return

    httpd, port, tok = create_server(args.project, port=args.port, explicit_run=args.run)
    url = f"http://127.0.0.1:{port}/"
    print(json.dumps({"url": url, "host": "127.0.0.1", "port": port, "token": tok}, ensure_ascii=False), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
