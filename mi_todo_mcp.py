#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mi_todo_mcp.py —— 把小米笔记「待办」暴露成 MCP 工具，供 AI agent 调用。

零依赖：手写 MCP stdio 协议，不需要 pip install mcp。
工具定义与执行逻辑在 agent_tools.py，这里只负责协议。

在 Claude Code / 其他 MCP 客户端里配置（.mcp.json 或客户端设置）：
{
  "mcpServers": {
    "xiaomi-todo": {
      "command": "python",
      "args": ["D:/xiaoai/mi_todo_mcp.py"]
    }
  }
}

提示：serviceToken 属于敏感信息，建议设成系统环境变量，不要写进配置文件。
"""

import json
import sys
import traceback

from agent_tools import TOOLS, execute_tool

# MCP 的 stdio 一律是 UTF-8；Windows 下默认会用 cp936，必须显式改掉
try:
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

SERVER_INFO = {"name": "xiaomi-todo", "version": "1.1.0"}
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18"}


def _tool_result(name: str, args: dict) -> dict:
    data = execute_tool(name, args)
    return {
        "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
        "isError": not data.get("ok", False),
    }


# --------------------------------------------------------------------------
# MCP stdio 协议
# --------------------------------------------------------------------------

def _write(message: dict):
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _error(msg_id, code: int, message: str):
    _write({"jsonrpc": "2.0", "id": msg_id,
            "error": {"code": code, "message": message}})


def _result(msg_id, result: dict):
    _write({"jsonrpc": "2.0", "id": msg_id, "result": result})


def _handle(message: dict):
    method = message.get("method")
    msg_id = message.get("id")
    params = message.get("params") or {}

    # 通知（没有 id）不需要响应
    if msg_id is None:
        return

    if method == "initialize":
        requested = params.get("protocolVersion")
        version = requested if requested in SUPPORTED_PROTOCOLS else "2025-06-18"
        _result(msg_id, {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
        })
        return

    if method == "ping":
        _result(msg_id, {})
        return

    if method == "tools/list":
        _result(msg_id, {"tools": TOOLS})
        return

    if method == "tools/call":
        name = params.get("name", "")
        args = params.get("arguments") or {}
        if not any(tool["name"] == name for tool in TOOLS):
            _error(msg_id, -32602, f"未知工具：{name}")
            return
        _result(msg_id, _tool_result(name, args))
        return

    _error(msg_id, -32601, f"不支持的方法：{method}")


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            # 无法解析的输入直接忽略，避免污染 stdout
            print(f"无法解析的 JSON-RPC 输入：{line[:200]}", file=sys.stderr)
            continue

        try:
            _handle(message)
        except Exception:
            traceback.print_exc(file=sys.stderr)
            if isinstance(message, dict) and message.get("id") is not None:
                _error(message.get("id"), -32603, "内部错误")


if __name__ == "__main__":
    main()
