#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
agent_tools.py —— 给「支持 function calling 的 AI」用的工具定义与执行器。

适用：OpenAI / Anthropic / DeepSeek / 通义 / 豆包 等任何支持 tools 的 API，
或 LangChain、Dify、n8n 等能执行 Python 的框架。

用法（以 OpenAI 兼容接口为例）：

    import json
    import agent_tools

    tools = agent_tools.openai_tools()          # 直接作为 tools 参数
    # ... 模型返回 tool_calls 后：
    result = agent_tools.execute_tool(call.function.name,
                                      call.function.arguments)
    # result 是 dict，可直接 json.dumps 回灌给模型

Anthropic 格式用 agent_tools.anthropic_tools()。
所有执行结果统一为 {"ok": true/false, ...}，失败不会抛异常。
"""

import json

import mi_todo

TOOLS = [
    {
        "name": "todo_list",
        "description": (
            "列出小米笔记「待办」中的事项。返回 JSON：{ok, items:[{id,text,done,"
            "subtasks,remindTime,finishTime,...}]}。修改/完成/删除前先用它拿到 id。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_done": {
                    "type": "boolean",
                    "description": "是否包含已完成事项，默认 false",
                }
            },
        },
    },
    {
        "name": "todo_add",
        "description": (
            "新建一条小米待办。可选提醒时间和子任务。返回创建后的条目（含 id）。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "待办标题/内容"},
                "remind": {
                    "type": "string",
                    "description": '提醒时间，本地时间，格式 "YYYY-MM-DD HH:MM"，可省略',
                },
                "subtasks": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "子任务列表，可省略",
                },
            },
            "required": ["text"],
        },
    },
    {
        "name": "todo_get",
        "description": "读取单条待办的详情，返回 JSON。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string",
                       "description": "待办 id（用 todo_list 返回的 id 字符串）"}
            },
            "required": ["id"],
        },
    },
    {
        "name": "todo_update",
        "description": (
            "修改一条待办的文字或提醒时间。不清空未提供的字段。"
            "clear_remind=true 可移除提醒。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string",
                       "description": "待办 id（用 todo_list 返回的 id 字符串）"},
                "text": {"type": "string", "description": "新的标题/内容"},
                "remind": {
                    "type": "string",
                    "description": '新的提醒时间 "YYYY-MM-DD HH:MM"',
                },
                "clear_remind": {
                    "type": "boolean",
                    "description": "是否清除提醒，默认 false",
                },
            },
            "required": ["id"],
        },
    },
    {
        "name": "todo_set_done",
        "description": "把一条待办标记为完成或未完成。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string",
                       "description": "待办 id（用 todo_list 返回的 id 字符串）"},
                "done": {"type": "boolean", "description": "true=完成，false=取消完成"},
            },
            "required": ["id", "done"],
        },
    },
    {
        "name": "todo_delete",
        "description": "删除一条待办（不可恢复）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string",
                       "description": "待办 id（用 todo_list 返回的 id 字符串）"}
            },
            "required": ["id"],
        },
    },
]


def execute_tool(name: str, arguments) -> dict:
    """执行一个工具。arguments 可以是 dict 或模型返回的 JSON 字符串。"""
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments or "{}")
        except ValueError:
            return {"ok": False, "error": "arguments 不是合法的 JSON"}
    if not isinstance(arguments, dict):
        return {"ok": False, "error": "arguments 必须是 JSON 对象"}

    try:
        if name == "todo_list":
            items = mi_todo.list_todos(include_done=bool(arguments.get("include_done", False)))
            return {"ok": True, "items": items}
        if name == "todo_add":
            item = mi_todo.add_todo(
                arguments.get("text", ""),
                arguments.get("remind"),
                arguments.get("subtasks") or [],
            )
            return {"ok": True, "item": item}
        if name == "todo_get":
            return {"ok": True, "item": mi_todo.get_todo(str(arguments["id"]))}
        if name == "todo_update":
            item = mi_todo.update_todo(
                str(arguments["id"]),
                arguments.get("text"),
                arguments.get("remind"),
                bool(arguments.get("clear_remind", False)),
            )
            return {"ok": True, "item": item}
        if name == "todo_set_done":
            item = mi_todo.set_done(str(arguments["id"]), bool(arguments["done"]))
            return {"ok": True, "item": item}
        if name == "todo_delete":
            return {"ok": True, **mi_todo.delete_todo(str(arguments["id"]))}
        return {"ok": False, "error": f"未知工具：{name}"}
    except mi_todo.MiAuthError as exc:
        return {
            "ok": False,
            "error": str(exc),
            "code": 401,
            "hint": "让用户重新登录 https://i.mi.com/ 并更新 MI_SERVICE_TOKEN",
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def openai_tools() -> list:
    """OpenAI Chat Completions / DeepSeek / 通义等兼容格式。"""
    return [
        {
            "type": "function",
            "function": {
                "name": tool["name"],
                "description": tool["description"],
                "parameters": tool["inputSchema"],
            },
        }
        for tool in TOOLS
    ]


def anthropic_tools() -> list:
    """Anthropic Messages API 格式。"""
    return [
        {
            "name": tool["name"],
            "description": tool["description"],
            "input_schema": tool["inputSchema"],
        }
        for tool in TOOLS
    ]


if __name__ == "__main__":
    # 方便直接导出 schema 贴到别的平台（强制 UTF-8，避免 Windows 管道乱码）
    import sys

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    fmt = sys.argv[1] if len(sys.argv) > 1 else "openai"
    data = anthropic_tools() if fmt == "anthropic" else openai_tools()
    print(json.dumps(data, ensure_ascii=False, indent=2))
