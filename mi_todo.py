#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mi_todo.py —— 小米笔记「待办」的读写核心 + 命令行工具（供 AI agent 调用）

接口来自 https://i.mi.com/note 前端自用的同步 API，非官方，可能随小米更新而变。
仅用于自己的账号，低频调用。

环境变量：
  MI_SERVICE_TOKEN   必填，登录 https://i.mi.com/ 后 cookie 里的 serviceToken
  MI_USER_ID         可选，cookie userId
  MI_CUSER_ID        可选，cookie cUserId
  MI_COOKIE          可选，直接给完整 Cookie 字符串（会覆盖上面的拼装）

命令行（默认人读，加 --json 给 agent 解析）：
  python mi_todo.py list [--all] [--json]
  python mi_todo.py get <id> [--json]
  python mi_todo.py add "买牛奶" [--remind "2026-12-11 18:00"] [--sub 牛奶 --sub 鸡蛋] [--json]
  python mi_todo.py update <id> [--text 新内容] [--remind "..."] [--clear-remind] [--json]
  python mi_todo.py done <id> [--json]
  python mi_todo.py undone <id> [--json]
  python mi_todo.py delete <id> [--json]

退出码：0 成功；1 业务/网络错误；2 登录态失效。
"""

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

BASE = "https://i.mi.com"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

# 前端枚举值（从 i.mi.com/note 的 JS 还原）
LIST_COMMON = 0
LIST_HAS_SON = 1
FINISH_NO = 0
FINISH_YES = 1
REMIND_NO_SET = 0
REMIND_ACCURATE = 2
REPEAT_NOT = 0
SORT_ORDER_STEP = 1048576

# 自动续期后的 Cookie 覆盖（避免环境变量里的旧 token 继续生效）
_COOKIE_OVERRIDE = None

class MiError(RuntimeError):
    """业务错误。"""


class MiAuthError(MiError):
    """登录态失效。"""


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------

def _cookie_header() -> str:
    global _COOKIE_OVERRIDE
    if _COOKIE_OVERRIDE:
        return _COOKIE_OVERRIDE

    cookie = os.environ.get("MI_COOKIE", "").strip()
    if cookie:
        return cookie

    # 优先用 mi_login.py 扫码后保存的凭据（含 passToken，可自动续期）
    try:
        import mi_auth
        cached = mi_auth.get_cookie_header()
        if cached:
            return cached
    except Exception:
        pass

    token = os.environ.get("MI_SERVICE_TOKEN", "").strip()
    if not token:
        raise MiAuthError(
            "未登录：请先运行 python mi_login.py，用小米手机扫码登录。\n"
            "（也可以临时设置环境变量 MI_SERVICE_TOKEN）"
        )
    parts = ["serviceToken=" + token]
    for name, env in (("userId", "MI_USER_ID"), ("cUserId", "MI_CUSER_ID")):
        value = os.environ.get(env, "").strip()
        if value:
            parts.append(f"{name}={value}")
    return "; ".join(parts)


def _try_refresh_cookie() -> bool:
    """serviceToken 过期时用 passToken 静默续期。"""
    global _COOKIE_OVERRIDE
    try:
        import mi_auth
        cookies = mi_auth.refresh()
        _COOKIE_OVERRIDE = mi_auth.cookie_header_from(cookies)
        return True
    except Exception:
        return False


def _token_from_cookie_header(header: str) -> str:
    for part in header.split(";"):
        name, _, value = part.strip().partition("=")
        if name == "serviceToken":
            return value
    return ""


def _request(path: str, params=None, form=None, method: str = "GET",
             _allow_refresh: bool = True):
    query = dict(params or {})
    query.setdefault("ts", int(time.time() * 1000))
    url = BASE + path + "?" + urllib.parse.urlencode(query, doseq=True)

    cookie_header = _cookie_header()
    headers = {
        "Cookie": cookie_header,
        "Referer": "https://i.mi.com/note",
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
    }
    data = None
    if method == "POST":
        body = dict(form or {})
        body.setdefault("serviceToken", _token_from_cookie_header(cookie_header))
        data = urllib.parse.urlencode(body).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        if exc.code == 401:
            if _allow_refresh and _try_refresh_cookie():
                return _request(path, params, form, method, _allow_refresh=False)
            raise MiAuthError(_auth_message(raw)) from None
        raise MiError(f"HTTP {exc.code}: {raw[:300]}") from None

    try:
        payload = json.loads(raw)
    except ValueError:
        raise MiError(f"接口返回的不是 JSON：{raw[:300]}") from None

    if payload.get("R") == 401 or payload.get("code") == 401:
        if _allow_refresh and _try_refresh_cookie():
            return _request(path, params, form, method, _allow_refresh=False)
        raise MiAuthError(_auth_message(raw))
    if "code" in payload:
        if payload["code"] != 0:
            raise MiError(f"接口错误 code={payload['code']}: {raw[:300]}")
        return payload.get("data") or {}
    return payload


def _auth_message(raw: str) -> str:
    return (
        "登录态无效，自动续期也失败了。请运行 python mi_login.py 重新扫码登录。"
        f"服务端返回：{raw[:200]}"
    )


# --------------------------------------------------------------------------
# 数据模型
# --------------------------------------------------------------------------

def _entity_of(record: dict) -> dict:
    return (record.get("contentJson") or {}).get("entity") or {}


def _is_done(entity: dict) -> bool:
    value = entity.get("isFinish")
    return value == FINISH_YES or value is True or value == "1"


def _sync_id(entity: dict):
    """syncId 是 int64，超过 JS 安全整数，统一用字符串表示。"""
    value = entity.get("syncId")
    return None if value is None else str(value)


def _record_id(record: dict):
    """接口里的 id 实际是 syncId（int64 字符串），不是 entity.id。"""
    value = record.get("id")
    if value is None:
        value = _entity_of(record).get("id")
    return None if value is None else str(value)


def _check_id(todo_id):
    value = str(todo_id).strip()
    if not value.isdigit():
        raise MiError(f"无效的待办 id：{todo_id}")
    return value


def _item_view(record: dict, entity: dict) -> dict:
    subtasks = []
    if entity.get("listType") == LIST_HAS_SON:
        try:
            complex_value = json.loads(entity.get("content") or "{}")
            for sub in complex_value.get("subTodoEntities") or []:
                subtasks.append({
                    "text": sub.get("content", ""),
                    "done": sub.get("isFinish") == FINISH_YES,
                })
            title = complex_value.get("title", "")
        except (ValueError, TypeError):
            title = entity.get("plainText") or entity.get("content") or ""
    else:
        title = entity.get("plainText") or entity.get("content") or ""

    remind_ms = int(entity.get("remindTime") or 0)
    finish_ms = int(entity.get("markFinishTime") or 0)
    return {
        "id": _record_id(record),
        "localId": entity.get("id"),
        "syncId": _sync_id(entity),
        "eTag": record.get("eTag"),
        "text": title,
        "done": _is_done(entity),
        "subtasks": subtasks,
        "remindTime": _iso(remind_ms) if remind_ms else None,
        "finishTime": _iso(finish_ms) if finish_ms else None,
        "customSortId": entity.get("customSortId"),
        "encrypted": bool(entity.get("encryptInfo")),
    }


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d %H:%M")


def _all_records() -> list:
    records = []
    sync_token = None
    while True:
        params = {"limit": 200}
        if sync_token is not None:
            params["syncToken"] = json.dumps(sync_token, ensure_ascii=False)
        data = _request("/todo/v1/user/records", params)
        records.extend(data.get("records") or [])
        sync_token = data.get("syncToken")
        if not data.get("hasMore") or sync_token is None:
            break
    return records


def list_todos(include_done: bool = True) -> list:
    items = []
    for record in _all_records():
        if record.get("type") != "entity":
            continue
        entity = _entity_of(record)
        if not entity:
            continue
        if not include_done and _is_done(entity):
            continue
        items.append(_item_view(record, entity))

    # 未完成按 customSortId，完成按完成时间倒序
    unfinished = [i for i in items if not i["done"]]
    finished = [i for i in items if i["done"]]
    unfinished.sort(key=lambda i: int(i.get("customSortId") or 0))
    finished.sort(key=lambda i: i.get("finishTime") or "", reverse=True)
    return unfinished + finished


def get_todo(todo_id) -> dict:
    rid = _check_id(todo_id)
    data = _request(f"/todo/v1/user/records/{rid}")
    record = data.get("record") or {}
    entity = _entity_of(record)
    if not entity:
        raise MiError(f"未找到 id={rid} 的待办")
    return _item_view(record, entity)


# --------------------------------------------------------------------------
# 写入
# --------------------------------------------------------------------------

def _parse_remind(value: str) -> int:
    value = value.strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M",
                "%Y/%m/%d %H:%M", "%Y-%m-%d"):
        try:
            return int(datetime.strptime(value, fmt).timestamp() * 1000)
        except ValueError:
            continue
    raise MiError(f'无法识别的时间：{value}。示例："2026-12-11 18:00"')


def _content_json_for(entity: dict, assets=None) -> dict:
    """把服务端 entity 还原成更新接口需要的 contentJson（去掉 complex/encryptInfo）。"""
    content_json = dict(entity)
    content_json.pop("complex", None)
    content_json.pop("encryptInfo", None)
    content_json["assets"] = assets if assets is not None else []
    return content_json


def _next_ids(records: list):
    entities = [_entity_of(r) for r in records if r.get("type") == "entity"]
    entities = [e for e in entities if e]
    max_id = max([int(e.get("id") or 0) for e in entities] or [0])
    max_sort = max([int(e.get("customSortId") or 0) for e in entities] or [0])
    return max_id + 1, max_sort + SORT_ORDER_STEP


def _complex_content(title: str, subtasks):
    """手机端（小米笔记 App）规范的子任务 content 格式。

    content 是紧凑 JSON，isFinish 必须是布尔值——数字 0/1 手机端会解析失败，
    表现为“子任务不显示”。
    """
    value = {
        "isExpand": True,
        "subTodoEntities": [{"content": s, "isFinish": False} for s in subtasks],
        "title": title,
    }
    content = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    plain_text = " ".join([title] + list(subtasks))
    return value, content, plain_text


def _parse_complex(content: str):
    try:
        value = json.loads(content or "{}")
        return value if isinstance(value, dict) else None
    except (ValueError, TypeError):
        return None


def _serialize_complex(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _normalize_subtasks(value: dict, done=None):
    """统一成手机端格式：isFinish 用布尔，content 用字符串。"""
    result = []
    for sub in value.get("subTodoEntities") or []:
        if not isinstance(sub, dict):
            continue
        item = {
            "content": str(sub.get("content", "")),
            "isFinish": bool(sub.get("isFinish")) if done is None else bool(done),
        }
        result.append(item)
    value["subTodoEntities"] = result
    value["title"] = str(value.get("title", ""))
    return value


def add_todo(text: str, remind: str = None, subtasks=None) -> dict:
    text = (text or "").strip()
    if not text:
        raise MiError("待办内容不能为空")

    records = _all_records()
    new_id, new_sort = _next_ids(records)

    now = int(time.time() * 1000)
    remind_ts = _parse_remind(remind) if remind else 0

    subtasks = [s.strip() for s in (subtasks or []) if s and s.strip()]
    if subtasks:
        _, content, plain_text = _complex_content(text, subtasks)
        list_type = LIST_HAS_SON
    else:
        content = text
        plain_text = text
        list_type = LIST_COMMON

    content_json = {
        "listType": list_type,
        "content": content,
        "contentSHA1": hashlib.sha1(content.encode("utf-8")).hexdigest(),
        "plainText": plain_text,
        "isFinish": FINISH_NO,
        "markFinishTime": 0,
        "remindType": REMIND_ACCURATE if remind_ts else REMIND_NO_SET,
        "remindRepeatType": REPEAT_NOT,
        "remindTime": remind_ts,
        "firstRemindTime": remind_ts,
        "audioFileField": "",
        "audioFileName": "",
        "audioFileSize": 0,
        "createTime": now,
        "lastModifiedTime": now,
        "inputType": 0,
        "id": new_id,
        "customSortId": new_sort,
        "expireTime": remind_ts,
        "hideType": 0,
        "folderId": 0,
        "colorLabel": 0,
        "source": 0,
        "localStatus": 0,
        "serverStatus": 0,
        "is_finish": False,
        "assets": [],
    }
    payload = {"type": "entity", "contentJson": content_json}

    data = _request(
        "/todo/v1/user/records",
        form={"record": json.dumps(payload, ensure_ascii=False)},
        method="POST",
    )
    record = data.get("record") or {}
    entity = _entity_of(record)
    if entity:
        _reconcile_sort()
        return _item_view(record, entity)
    return {"id": str(new_id), "text": text, "done": False, "raw": record}


def _update_entity(todo_id, mutate) -> dict:
    rid = _check_id(todo_id)
    data = _request(f"/todo/v1/user/records/{rid}")
    record = data.get("record") or {}
    entity = _entity_of(record)
    if not entity:
        raise MiError(f"未找到 id={rid} 的待办")

    content_json = _content_json_for(entity, (record.get("contentJson") or {}).get("assets"))
    mutate(content_json)

    # 内容变了就重算 SHA1，手机端靠它校验 content
    if isinstance(content_json.get("content"), str):
        content_json["contentSHA1"] = hashlib.sha1(
            content_json["content"].encode("utf-8")
        ).hexdigest()
    content_json["lastModifiedTime"] = int(time.time() * 1000)

    payload = {
        "id": record.get("id", rid),
        "eTag": record.get("eTag"),
        "type": record.get("type", "entity"),
        "contentJson": content_json,
    }
    result = _request(
        f"/todo/v1/user/records/{rid}/update",
        form={
            "previousETag": str(record.get("eTag")),
            "record": json.dumps(payload, ensure_ascii=False),
        },
        method="POST",
    )
    updated = result.get("record")
    if not updated or not _entity_of(updated):
        # 接口没回完整记录时，用本地修改后的内容构造返回
        updated = {"eTag": record.get("eTag"), "id": record.get("id", rid),
                   "contentJson": {"entity": dict(content_json)}}
        if "assets" in content_json:
            updated["contentJson"]["assets"] = content_json["assets"]
    if "isFinish" in content_json:
        _reconcile_sort()
    return _item_view(updated, _entity_of(updated))


def set_done(todo_id, done: bool, subtasks_done: bool = True) -> dict:
    now = int(time.time() * 1000)

    def mutate(cj):
        cj["isFinish"] = FINISH_YES if done else FINISH_NO
        cj["markFinishTime"] = now if done else 0
        if cj.get("remindType") == REMIND_ACCURATE:
            cj["remindRepeatType"] = REPEAT_NOT
        if subtasks_done and cj.get("listType") == LIST_HAS_SON:
            complex_value = _parse_complex(cj.get("content"))
            if complex_value is None:
                return
            _normalize_subtasks(complex_value, done=done)
            cj["content"] = _serialize_complex(complex_value)
            cj["plainText"] = " ".join(
                [complex_value.get("title", "")]
                + [sub["content"] for sub in complex_value["subTodoEntities"]]
            )

    return _update_entity(todo_id, mutate)


def update_todo(todo_id, text: str = None, remind: str = None,
                clear_remind: bool = False) -> dict:
    if text is None and remind is None and not clear_remind:
        raise MiError("没有要修改的内容")

    def mutate(cj):
        if text is not None:
            value = text.strip()
            if not value:
                raise MiError("待办内容不能为空")
            if cj.get("listType") == LIST_HAS_SON:
                complex_value = _parse_complex(cj.get("content")) or {
                    "isExpand": True, "subTodoEntities": [], "title": ""}
                complex_value["title"] = value
                _normalize_subtasks(complex_value)
                cj["content"] = _serialize_complex(complex_value)
                cj["plainText"] = " ".join(
                    [value] + [sub["content"] for sub in complex_value["subTodoEntities"]]
                )
            else:
                cj["content"] = value
                cj["plainText"] = value
        if clear_remind:
            cj.update({
                "remindType": REMIND_NO_SET, "remindRepeatType": REPEAT_NOT,
                "remindTime": 0, "firstRemindTime": 0, "expireTime": 0,
            })
        elif remind is not None:
            ts = _parse_remind(remind)
            cj.update({
                "remindType": REMIND_ACCURATE, "remindRepeatType": REPEAT_NOT,
                "remindTime": ts, "firstRemindTime": ts, "expireTime": ts,
            })

    return _update_entity(todo_id, mutate)


def delete_todo(todo_id) -> dict:
    rid = _check_id(todo_id)
    data = _request(f"/todo/v1/user/records/{rid}")
    record = data.get("record") or {}
    if not _entity_of(record):
        raise MiError(f"未找到 id={rid} 的待办")
    _request(
        f"/todo/v1/user/records/{rid}/delete",
        form={"prevETag": str(record.get("eTag"))},
        method="POST",
    )
    _reconcile_sort()
    return {"id": rid, "deleted": True}


# --------------------------------------------------------------------------
# 排序记录（id=0）重排，保持与网页/手机端一致
# --------------------------------------------------------------------------

def _reconcile_sort():
    try:
        data = _request("/todo/v1/user/records/0")
        record = data.get("record") or {}
        sort = (record.get("contentJson") or {}).get("sort") or {}
        old_orders = list(sort.get("orders") or [])

        unfinished = []
        for rec in _all_records():
            if rec.get("type") != "entity":
                continue
            entity = _entity_of(rec)
            if entity and not _is_done(entity):
                unfinished.append(entity)
        unfinished.sort(key=lambda i: int(i.get("customSortId") or 0))
        current = [_sync_id(e) for e in unfinished]
        current_set = set(current)
        old_set = set(old_orders)

        # 与前端一致：新条目排前面，已有条目保持原顺序
        new_orders = ([sid for sid in current if sid not in old_set]
                      + [sid for sid in old_orders if sid in current_set])
        if new_orders == old_orders:
            return

        sort_record = {
            "type": "sort",
            "id": 0,
            "eTag": 0,
            "contentJson": {"eTag": sort.get("eTag", 0), "orders": new_orders},
        }
        _request(
            "/todo/v1/user/records/0/update",
            form={
                "previousETag": "0",
                "record": json.dumps(sort_record, ensure_ascii=False),
            },
            method="POST",
        )
    except Exception as exc:
        # 排序失败不影响待办本身，只提示
        print(f"警告：排序记录更新失败（待办本身已生效）：{exc}", file=sys.stderr)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def _print_json(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _run(handler, json_mode: bool):
    try:
        result = handler()
    except MiAuthError as exc:
        if json_mode:
            _print_json({"ok": False, "error": str(exc), "code": 401})
        print(str(exc), file=sys.stderr)
        return 2
    except MiError as exc:
        if json_mode:
            _print_json({"ok": False, "error": str(exc)})
        print(f"错误：{exc}", file=sys.stderr)
        return 1

    if json_mode:
        _print_json({"ok": True, **({"item": result} if isinstance(result, dict)
                                    else {"items": result})})
    else:
        if isinstance(result, list):
            if not result:
                print("（没有待办）")
            for item in result:
                mark = "x" if item["done"] else " "
                extra = f"  ⏰ {item['remindTime']}" if item.get("remindTime") else ""
                print(f"[{mark}] {item['text']}  (id={item['id']}){extra}")
                for sub in item.get("subtasks") or []:
                    print(f"      {'x' if sub['done'] else ' '} - {sub['text']}")
        else:
            mark = "x" if result.get("done") else " "
            print(f"[{mark}] {result.get('text')}  (id={result.get('id')})")
    return 0


def main(argv=None):
    # 只在命令行模式下改流编码，避免作为库被 import 时影响宿主程序
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    # 允许 --json 放在任意位置（python mi_todo.py list --json）
    argv = list(sys.argv[1:] if argv is None else argv)
    json_mode = "--json" in argv
    argv = [item for item in argv if item != "--json"]

    parser = argparse.ArgumentParser(description="小米笔记·待办（非官方接口）")
    parser.add_argument("--json", action="store_true", help="输出 JSON，便于 agent 解析")
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="列出待办")
    p_list.add_argument("--all", action="store_true", help="包含已完成")

    p_get = sub.add_parser("get", help="查看单条")
    p_get.add_argument("id", type=str)

    p_add = sub.add_parser("add", help="添加待办")
    p_add.add_argument("text")
    p_add.add_argument("--remind", help='提醒时间，如 "2026-12-11 18:00"')
    p_add.add_argument("--sub", action="append", default=[], help="子任务，可重复")

    p_update = sub.add_parser("update", help="修改待办")
    p_update.add_argument("id", type=str)
    p_update.add_argument("--text")
    p_update.add_argument("--remind")
    p_update.add_argument("--clear-remind", action="store_true")

    p_done = sub.add_parser("done", help="标记完成")
    p_done.add_argument("id", type=str)
    p_undone = sub.add_parser("undone", help="取消完成")
    p_undone.add_argument("id", type=str)

    p_delete = sub.add_parser("delete", help="删除")
    p_delete.add_argument("id", type=str)

    args = parser.parse_args(argv)

    if args.command == "list":
        return _run(lambda: list_todos(include_done=args.all), json_mode)
    if args.command == "get":
        return _run(lambda: get_todo(args.id), json_mode)
    if args.command == "add":
        return _run(lambda: add_todo(args.text, args.remind, args.sub), json_mode)
    if args.command == "update":
        return _run(
            lambda: update_todo(args.id, args.text, args.remind, args.clear_remind),
            json_mode,
        )
    if args.command == "done":
        return _run(lambda: set_done(args.id, True), json_mode)
    if args.command == "undone":
        return _run(lambda: set_done(args.id, False), json_mode)
    if args.command == "delete":
        return _run(lambda: delete_todo(args.id), json_mode)
    return 1


if __name__ == "__main__":
    sys.exit(main())
