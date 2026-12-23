#!/usr/bin/env python3
"""External tool registry with two-level on-demand loading and OS Keychain credential storage.

- Level 1 (`list`): returns a minimal index to keep agent context compact.
- Level 2 (`describe <id>`): returns full command, schema, and usage details for one tool.
- Secrets are stored exclusively in the OS credential store via `keyring` (macOS Keychain,
  Windows Credential Manager, Linux Secret Service). Plaintext keys are never written to disk.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys

KEYRING_SERVICE_PREFIX = "mri.tool."
SAFE_TOOL_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{1,48}$")
FORBIDDEN_SECRET_KEYS = {"api_key", "apikey", "secret", "token", "password", "key"}


def default_registry_path():
    env_path = os.environ.get("MRI_REGISTRY_PATH")
    if env_path:
        return Path(env_path).expanduser()
    return Path.home() / ".mri" / "tools-registry.json"


def _repo_chemkit_dir():
    # Skill lives at <repo>/.agents/skills/material-response-inference/scripts/tools_registry.py
    skill_scripts = Path(__file__).resolve().parent
    candidate = skill_scripts.parents[3] / "tools" / "chemkit"
    if (candidate / "pyproject.toml").exists():
        return candidate
    return None


def _detect_chemkit():
    if shutil.which("chemkit"):
        return True, "chemkit"
    repo_dir = _repo_chemkit_dir()
    if repo_dir is not None:
        return True, f"uv run --project {repo_dir} chemkit"
    return False, "chemkit"


def builtin_tools():
    chem_ready, chem_cmd = _detect_chemkit()
    return [
        {
            "id": "chemkit",
            "name": "ChemKit 生化材确定性计算与检索包",
            "kind": "cli",
            "builtin": True,
            "summary": "精确质量/加合离子/EO-PO步长、配方元素质量平衡、谱图寻峰、PubChem/ChEMBL直查与公网专利/PDF表格抽取。",
            "ready": chem_ready,
            "requires_key": False,
            "command": chem_cmd,
            "subcommands": [
                "mass <formula> [--adducts] [--delta <m/z>]",
                "balance <recipe.json> [--detect-limits]",
                "spectrum <file.csv|.xy|.jdx> [--prominence 0.05]",
                "pubchem <name_or_cid>",
                "patent <patent_id_or_url>",
                "pdf-tables <url_or_path>",
            ],
            "notes": "全部子命令输出标准 JSON。安装方式：cd tools/chemkit && uv sync 或 pip install -e tools/chemkit。",
        },
        {
            "id": "public-apis",
            "name": "内置免密钥公共文献与化学接口",
            "kind": "builtin",
            "builtin": True,
            "summary": "通过 scripts/resources.py 核查 Crossref、OpenAlex、PubChem 与 OPSIN 公共接口。",
            "ready": True,
            "requires_key": False,
            "command": "python3 scripts/resources.py <service> --public <query>",
            "subcommands": ["local", "crossref", "openalex", "pubchem", "pubchem-cid", "opsin"],
            "notes": "仅用于公开脱敏检索词，无需 API Key。",
        },
        {
            "id": "materials_project",
            "name": "Materials Project API",
            "kind": "api",
            "builtin": True,
            "summary": "晶体结构、相图与无机材料 DFT 物性查询（需免费 API Key）。",
            "ready": True,
            "requires_key": True,
            "key_account": "api_key",
            "command": f"{chem_cmd} mp <formula_or_mp_id>",
            "notes": "Key 存放在系统凭证库，调用时由 chemkit 静默读取。",
        },
        {
            "id": "semantic_scholar",
            "name": "Semantic Scholar Graph API",
            "kind": "api",
            "builtin": True,
            "summary": "高配额引文网络与相关文献追踪（可选 API Key 提升限流配额）。",
            "ready": True,
            "requires_key": True,
            "key_account": "api_key",
            "command": "python3 scripts/resources.py semantic --public <doi>",
            "notes": "Key 存放在系统凭证库，不写入任何文本配置文件。",
        },
    ]


def _get_keyring_backend(keyring_backend=None):
    if keyring_backend is not None:
        return keyring_backend
    try:
        import keyring  # type: ignore
        return keyring
    except ImportError as exc:
        raise RuntimeError(
            "未安装 keyring 库，请运行 `pip install keyring` 以启用系统凭证库"
            "（macOS Keychain / Windows Credential Manager / Linux Secret Service）；"
            "API Key 仅保存在系统凭证库，不会写入明文文件。"
        ) from exc


def key_status(tool_id, *, keyring_backend=None):
    service = f"{KEYRING_SERVICE_PREFIX}{tool_id}"
    try:
        kr = _get_keyring_backend(keyring_backend)
    except RuntimeError:
        return {"tool_id": tool_id, "configured": False, "keyring_available": False}
    try:
        val = kr.get_password(service, "api_key")
        return {"tool_id": tool_id, "configured": bool(val), "keyring_available": True}
    except Exception:
        return {"tool_id": tool_id, "configured": False, "keyring_available": False}


def set_key(tool_id, secret_value, *, keyring_backend=None):
    if not SAFE_TOOL_ID.fullmatch(tool_id or ""):
        raise ValueError(f"无效工具 ID: {tool_id}")
    if not isinstance(secret_value, str) or not secret_value.strip():
        raise ValueError("API Key 不能为空")
    kr = _get_keyring_backend(keyring_backend)
    service = f"{KEYRING_SERVICE_PREFIX}{tool_id}"
    kr.set_password(service, "api_key", secret_value.strip())
    return {"tool_id": tool_id, "configured": True}


def delete_key(tool_id, *, keyring_backend=None):
    if not SAFE_TOOL_ID.fullmatch(tool_id or ""):
        raise ValueError(f"无效工具 ID: {tool_id}")
    kr = _get_keyring_backend(keyring_backend)
    service = f"{KEYRING_SERVICE_PREFIX}{tool_id}"
    try:
        kr.delete_password(service, "api_key")
    except Exception:
        pass
    return {"tool_id": tool_id, "configured": False}


def load_custom_tools(registry_path=None):
    path = Path(registry_path) if registry_path else default_registry_path()
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("tools"), list):
        return data["tools"]
    return []


def save_custom_tools(tools, registry_path=None):
    path = Path(registry_path) if registry_path else default_registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": 1, "tools": tools}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path


def _sanitize_custom_tool(entry):
    if not isinstance(entry, dict):
        raise ValueError("工具定义必须为 JSON 对象")
    tid = str(entry.get("id", "")).strip().lower()
    if not SAFE_TOOL_ID.fullmatch(tid):
        raise ValueError("工具 ID 须为 2–49 位小写字母、数字、连字符或下划线")
    builtin_ids = {t["id"] for t in builtin_tools()}
    if tid in builtin_ids:
        raise ValueError(f"工具 ID `{tid}` 为内置保留标识，请使用其他 ID")
    for k in list(entry.keys()):
        if k.lower() in FORBIDDEN_SECRET_KEYS:
            raise ValueError(f"字段 `{k}` 疑似密钥，请通过系统凭证库接口配置而非写入注册表 JSON")
    name = str(entry.get("name", "")).strip()
    summary = str(entry.get("summary", "")).strip()
    command = str(entry.get("command", "")).strip()
    if not name or not summary:
        raise ValueError("工具名称（name）与简述（summary）为必填项")
    kind = str(entry.get("kind", "cli")).strip() or "cli"
    if kind not in ("cli", "mcp", "http", "script"):
        raise ValueError("kind 仅支持 cli、mcp、http 或 script")
    return {
        "id": tid,
        "name": name,
        "kind": kind,
        "builtin": False,
        "summary": summary,
        "command": command,
        "requires_key": bool(entry.get("requires_key", False)),
        "notes": str(entry.get("notes", "")).strip(),
        "subcommands": list(entry.get("subcommands", [])) if isinstance(entry.get("subcommands"), list) else [],
    }


def add_tool(entry, *, registry_path=None):
    clean = _sanitize_custom_tool(entry)
    existing = [t for t in load_custom_tools(registry_path) if t.get("id") != clean["id"]]
    existing.append(clean)
    save_custom_tools(existing, registry_path)
    return clean


def remove_tool(tool_id, *, registry_path=None):
    builtin_ids = {t["id"] for t in builtin_tools()}
    if tool_id in builtin_ids:
        raise ValueError(f"内置工具 `{tool_id}` 不可删除")
    existing = load_custom_tools(registry_path)
    kept = [t for t in existing if t.get("id") != tool_id]
    if len(kept) == len(existing):
        raise KeyError(f"未找到自定义工具 `{tool_id}`")
    save_custom_tools(kept, registry_path)
    return {"removed": tool_id}


def _all_tools(registry_path=None, keyring_backend=None):
    items = []
    for t in builtin_tools() + load_custom_tools(registry_path):
        item = dict(t)
        if item.get("requires_key"):
            ks = key_status(item["id"], keyring_backend=keyring_backend)
            item["key_configured"] = ks["configured"]
            item["keyring_available"] = ks["keyring_available"]
        else:
            item["key_configured"] = None
            item["keyring_available"] = True
        if "ready" not in item:
            cmd = item.get("command", "").split()
            item["ready"] = bool(cmd and (shutil.which(cmd[0]) or Path(cmd[0]).exists())) if item["kind"] == "cli" else True
        items.append(item)
    return items


def list_tools(*, registry_path=None, keyring_backend=None):
    """Level-1 minimal index for compact agent discovery."""
    return [
        {
            "id": t["id"],
            "name": t["name"],
            "kind": t["kind"],
            "builtin": bool(t.get("builtin", False)),
            "summary": t["summary"],
            "ready": bool(t.get("ready", False)),
            "requires_key": bool(t.get("requires_key", False)),
            "key_configured": t.get("key_configured"),
        }
        for t in _all_tools(registry_path=registry_path, keyring_backend=keyring_backend)
    ]


def describe_tool(tool_id, *, registry_path=None, keyring_backend=None):
    """Level-2 full specification for a single tool."""
    for t in _all_tools(registry_path=registry_path, keyring_backend=keyring_backend):
        if t["id"] == tool_id:
            return t
    raise KeyError(f"未找到工具 `{tool_id}`")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path, default=None, help="自定义注册表 JSON 路径")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="两级加载第一级：输出极简工具索引")
    p_desc = sub.add_parser("describe", help="两级加载第二级：输出单工具完整参数")
    p_desc.add_argument("tool_id")
    p_add = sub.add_parser("add", help="从 JSON 文件添加自定义工具")
    p_add.add_argument("json_file", type=Path)
    p_rm = sub.add_parser("remove", help="移除自定义工具")
    p_rm.add_argument("tool_id")
    p_ks = sub.add_parser("key-status", help="查看系统凭证库配置状态（仅布尔值）")
    p_ks.add_argument("tool_id")
    p_sk = sub.add_parser("set-key", help="从标准输入读取密钥并写入系统凭证库")
    p_sk.add_argument("tool_id")
    p_dk = sub.add_parser("delete-key", help="从系统凭证库删除密钥")
    p_dk.add_argument("tool_id")

    args = parser.parse_args()
    try:
        if args.cmd == "list":
            res = list_tools(registry_path=args.registry)
        elif args.cmd == "describe":
            res = describe_tool(args.tool_id, registry_path=args.registry)
        elif args.cmd == "add":
            data = json.loads(args.json_file.read_text(encoding="utf-8"))
            res = add_tool(data, registry_path=args.registry)
        elif args.cmd == "remove":
            res = remove_tool(args.tool_id, registry_path=args.registry)
        elif args.cmd == "key-status":
            res = key_status(args.tool_id)
        elif args.cmd == "set-key":
            secret = sys.stdin.read().strip()
            res = set_key(args.tool_id, secret)
        elif args.cmd == "delete-key":
            res = delete_key(args.tool_id)
        else:
            raise ValueError("未知子命令")
        print(json.dumps(res, ensure_ascii=False, indent=2))
    except Exception as exc:
        parser.exit(1, f"{args.cmd} 失败 · {exc}\n")


if __name__ == "__main__":
    main()
