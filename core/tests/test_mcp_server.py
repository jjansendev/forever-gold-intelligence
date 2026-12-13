"""Gold Intel as an MCP server (mcp_server.py): the protocol handshake, the tool list with read-only hints, calls that
validate their arguments and keep credits, a connection that refuses writes, and a stdio loop that never crashes."""
from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from goldintel import mcp_server as ms
from goldintel.advisor.eval.fixture import build_eval_db
from goldintel.db.repository import SQLiteRepository
from goldintel.services import Services


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    info = build_eval_db(str(tmp_path_factory.mktemp("mcp") / "e.db"))
    return info


def _srv(info):
    return ms.Server(Services(SQLiteRepository(info["path"]), lambda: info["clock"]))


def rpc(srv, method, params=None, mid=1):
    msg = {"jsonrpc": "2.0", "id": mid, "method": method}
    if params is not None:
        msg["params"] = params
    return srv.handle(msg)


def test_handshake_and_tool_list(db):
    srv = _srv(db)
    r = rpc(srv, "initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t"}})["result"]
    assert r["protocolVersion"] == "2025-03-26" and r["serverInfo"]["name"] == "gold-intel" and "tools" in r["capabilities"]
    assert "credit" in r["instructions"] and "guaranteed" in r["instructions"]
    assert rpc(srv, "initialize", {"protocolVersion": "1999-01-01"})["result"]["protocolVersion"] == ms.PROTOCOL
    assert srv.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert rpc(srv, "ping")["result"] == {}
    tools = rpc(srv, "tools/list")["result"]["tools"]
    names = {t["name"] for t in tools}
    assert {"get_item_market", "get_item_history", "get_item_across_houses", "get_deals_and_movers",
            "price_shopping_list", "list_cross_ah_flips", "get_recipe"} <= names
    for t in tools:
        assert t["annotations"]["readOnlyHint"] is True and t["inputSchema"]["type"] == "object"


def test_calls_validate_and_answer_with_trust_fields(db):
    srv = _srv(db)
    ok = rpc(srv, "tools/call", {"name": "get_item_market", "arguments": {"item": "Sample Herb"}})["result"]
    assert "isError" not in ok
    body = json.loads(ok["content"][0]["text"])
    assert body == ok["structuredContent"] and "data_age" in body and "evidence" in json.dumps(body)
    bad = rpc(srv, "tools/call", {"name": "list_flips", "arguments": {"nope": 1}})["result"]
    assert bad["isError"] is True and "unknown argument" in bad["content"][0]["text"]
    unk = rpc(srv, "tools/call", {"name": "delete_everything", "arguments": {}})["result"]
    assert unk["isError"] is True
    assert rpc(srv, "nope")["error"]["code"] == -32601
    assert srv.handle({"id": 3, "method": "x"})["error"]["code"] == -32600


def test_the_connection_refuses_writes(db):
    svc = ms.open_read_only(db["path"])
    import sqlite3
    with pytest.raises(sqlite3.OperationalError):
        svc.repo.conn.execute("INSERT INTO user_setting (key, value) VALUES ('x', '1')")
    with pytest.raises(FileNotFoundError):
        ms.open_read_only(db["path"] + ".missing")


def test_every_tool_runs_read_only_through_the_server(db):
    svc = ms.open_read_only(db["path"])
    srv = ms.Server(svc)
    args = {"get_item_market": {"item": "Sample Herb"}, "get_item_history": {"item": "Sample Herb"},
            "get_recipe": {"recipe": "Sample Healing Potion"}, "capital_plan": {"bankroll": 1_000_000},
            "get_listing_depth": {"item": "Sample Herb"}, "get_timing": {"item": "Sample Herb"},
            "get_vendor_price": {"item": "Sample Herb"}, "build_gold_plan": {"target": 5_000_000},
            "get_item_across_houses": {"item": "Sample Herb"},
            "price_shopping_list": {"items": [{"item": "Sample Herb", "qty": 2}]}}
    for t in rpc(srv, "tools/list")["result"]["tools"]:
        out = rpc(srv, "tools/call", {"name": t["name"], "arguments": args.get(t["name"], {})})
        assert "result" in out, (t["name"], out)               # an answer (data or a tool error), never a crash


def test_the_stdio_loop(db):
    srv_in = io.StringIO("\n".join([
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": ms.PROTOCOL}}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        "not json",
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}), ""]))
    out = io.StringIO()
    ms.serve(Services(SQLiteRepository(db["path"]), lambda: db["clock"]), None, None, srv_in, out)
    lines = [json.loads(x) for x in out.getvalue().splitlines()]
    assert [x.get("id") for x in lines] == [1, None, 2] and lines[1]["error"]["code"] == -32700


def test_the_command_speaks_only_protocol_on_stdout(db):
    core = Path(__file__).resolve().parents[1]
    p = subprocess.run([sys.executable, "-m", "goldintel.cli", "--db", db["path"], "mcp"], cwd=core, text=True,
                       input=json.dumps({"jsonrpc": "2.0", "id": 7, "method": "ping"}) + "\n",
                       capture_output=True, timeout=120, env={**__import__("os").environ, "GOLDINTEL_NO_KEYCHAIN": "1"})
    assert p.returncode == 0, p.stderr
    assert [json.loads(x) for x in p.stdout.splitlines()] == [{"jsonrpc": "2.0", "id": 7, "result": {}}]
    assert "read-only" in p.stderr
