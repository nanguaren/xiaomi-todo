#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只读自检：验证 token / 网络 / 接口是否可用，不会写入或删除任何数据。

用法：
    python selftest.py
    python selftest.py --json
"""

import json
import os
import sys

import mi_auth
import mi_todo


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    if not (os.environ.get("MI_SERVICE_TOKEN") or os.environ.get("MI_COOKIE")):
        if not mi_auth.CACHE_PATH.exists():
            print("未登录：请先运行 python mi_login.py，用小米手机扫码。")
            return 2

    try:
        items = mi_todo.list_todos(include_done=True)
    except mi_todo.MiAuthError as exc:
        print(f"登录失败：{exc}")
        return 2
    except Exception as exc:
        print(f"调用失败：{exc}")
        return 1

    if "--json" in sys.argv:
        print(json.dumps({"ok": True, "count": len(items), "items": items},
                         ensure_ascii=False, indent=2))
        return 0

    print(f"OK, records: {len(items)}")
    for item in items[:20]:
        mark = "x" if item["done"] else " "
        extra = f"  remind={item['remindTime']}" if item.get("remindTime") else ""
        print(f"[{mark}] {item['text']}  (id={item['id']}){extra}")
    print("\n只读自检完成。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
