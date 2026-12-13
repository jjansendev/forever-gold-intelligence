"""Gold Intel as an MCP server (Model Context Protocol, stdio transport): an AI assistant on this computer (Claude
Desktop, an IDE, any MCP client) can use the same read-only tools as the AI Advisor: item prices and history, prices at
every house, deals and movers, shopping-list costs, crafts, flips, the gold plan.

    python -m goldintel.cli mcp [--market forever.us.normal.horde] [--character 3]

Guardrails, the same as the Advisor's:
  * read-only: the tools only read the database (tests prove no row changes), and the database is opened read-only;
  * no auction-house action and no network request: answers come from what the app already stored;
  * every answer keeps its data age, confidence, evidence label and the third-party credits; retrieved text that reads
    like an instruction is removed (advisor/tools.sanitize);
  * arguments are validated against each tool's schema; an unknown tool or argument is an error the client sees.

The protocol: JSON-RPC 2.0, one message per line on stdin/stdout (MCP stdio transport). Methods: initialize, ping,
tools/list, tools/call; notifications are accepted and not answered. Logs go to stderr only (stdout is the protocol).
"""
from __future__ import annotations

import json
import sys
from typing import IO, Any

PROTOCOL = "2025-06-18"
SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
INSTRUCTIONS = ("Gold Intel's market data for WoW: Forever, read-only. Prices are copper per unit (1 g = 10,000 c). "
                "Every result carries its data age and evidence label: say when data is stale or speculative, never "
                "present an estimate as a guaranteed profit, and credit third-party sources named in `credits` "
                "(e.g. 'Data by Umbral Market', https://umbralmarket.com/forever) when you quote their numbers.")


class Server:
    def __init__(self, svc: Any, market_id: str | None = None, character_id: int | None = None,
                 profile: str = "balanced") -> None:
        from .advisor.tools import build_tools
        self.svc, self.market_id, self.character_id, self.profile = svc, market_id, character_id, profile
        self._build = build_tools

    def tools(self) -> dict:
        # rebuilt per call: the tools read the clock and the stored data when they are built
        return self._build(self.svc, self.market_id, self.character_id, self.profile)

    def handle(self, msg: Any) -> dict | None:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            return _err(msg.get("id") if isinstance(msg, dict) else None, -32600, "invalid request")
        mid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
        if "id" not in msg:                                        # a notification: never answered
            return None
        try:
            if method == "initialize":
                asked = params.get("protocolVersion") if isinstance(params, dict) else None
                ver = asked if asked in SUPPORTED_PROTOCOLS else PROTOCOL
                from .version import app_version
                return _ok(mid, {"protocolVersion": ver, "capabilities": {"tools": {"listChanged": False}},
                                 "serverInfo": {"name": "gold-intel", "version": app_version()},
                                 "instructions": INSTRUCTIONS})
            if method == "ping":
                return _ok(mid, {})
            if method == "tools/list":
                out = []
                for t in self.tools().values():
                    spec = t.spec()
                    out.append({"name": spec["name"], "description": spec["description"],
                                "inputSchema": spec["input_schema"],
                                "annotations": {"readOnlyHint": True, "openWorldHint": False}})
                return _ok(mid, {"tools": out})
            if method == "tools/call":
                return _ok(mid, self.call(params.get("name"), params.get("arguments")))
            return _err(mid, -32601, f"unknown method {method}")
        except Exception as e:  # noqa: BLE001 - a failure is the client's answer, never a crash
            return _err(mid, -32603, f"{type(e).__name__}: {e}"[:300])

    def call(self, name: Any, args: Any) -> dict:
        from .advisor.tools import ToolInputError, credit_external, sanitize, validate_args
        tools = self.tools()
        if not isinstance(name, str) or name not in tools:
            return _text({"error": f"unknown tool {name!r}"}, error=True)
        try:
            clean = validate_args(tools[name], args)
        except ToolInputError as e:
            return _text({"error": str(e)}, error=True)
        try:
            out = tools[name].fn(**clean)
        except ValueError as e:
            return _text({"error": str(e)}, error=True)
        out, _removed = sanitize(out)
        return _text(credit_external(out))


def _ok(mid: Any, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _err(mid: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def _text(obj: Any, error: bool = False) -> dict:
    out: dict = {"content": [{"type": "text", "text": json.dumps(obj, separators=(",", ":"), default=str)}]}
    if isinstance(obj, dict) and not error:
        out["structuredContent"] = json.loads(json.dumps(obj, default=str))
    if error:
        out["isError"] = True
    return out


def serve(svc: Any, market_id: str | None, character_id: int | None, stdin: IO[str] = sys.stdin,
          stdout: IO[str] = sys.stdout) -> None:
    srv = Server(svc, market_id, character_id)
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            reply: dict | None = _err(None, -32700, "parse error")
        else:
            reply = srv.handle(msg)
        if reply is not None:
            stdout.write(json.dumps(reply, separators=(",", ":"), default=str) + "\n")
            stdout.flush()


def open_read_only(db_path: str) -> Any:
    """Services over the app's database with the connection set to query_only: SQLite refuses any write on it, so the
    server cannot change your data even by mistake. The database must already exist (the app creates it)."""
    import os

    from .db.repository import SQLiteRepository
    from .services import Services
    if not os.path.isfile(db_path):
        raise FileNotFoundError(f"no Gold Intel database at {db_path}: start the app once first")
    repo = SQLiteRepository(db_path)
    repo.conn.execute("PRAGMA query_only = ON")
    return Services(repo)
