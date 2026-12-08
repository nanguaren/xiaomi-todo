#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mi_login.py —— 扫码登录一次，之后自动续期。

用法：
  python mi_login.py              # 显示二维码，用小米手机扫码登录
  python mi_login.py --refresh    # 用已保存的 passToken 静默续期（不扫码）
  python mi_login.py --qr-only    # 只生成二维码并保存，不等待扫码

凭据保存在同目录的 .mi_auth.json（含 passToken，请勿分享或提交）。
"""

import argparse
import sys
import time

import mi_auth


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser(description="小米待办登录/续期")
    parser.add_argument("--refresh", action="store_true", help="只静默续期，不扫码")
    parser.add_argument("--qr-only", action="store_true", help="只生成二维码")
    parser.add_argument("--no-open", action="store_true", help="不要自动打开二维码图片")
    parser.add_argument("--timeout", type=int, default=300, help="扫码等待秒数")
    args = parser.parse_args()

    if args.refresh:
        try:
            cookies = mi_auth.refresh()
        except mi_auth.NeedLogin as exc:
            print(f"续期失败：{exc}", file=sys.stderr)
            return 2
        print(f"续期成功，凭据已写入：{mi_auth.CACHE_PATH}")
        print(f"serviceToken 前 8 位：{cookies['serviceToken'][:8]}…")
        return 0

    if args.qr_only:
        data, jar, opener = mi_auth.start_qr(timeout=args.timeout)
        path = mi_auth.download_qr(data["qr"], opener=opener)
        print(f"二维码：{path}")
        print(f"登录链接：{data['loginUrl']}")
        if not args.no_open:
            try:
                import os
                os.startfile(str(path))  # Windows
            except Exception:
                pass
        return 0

    try:
        cookies = mi_auth.qr_login(open_image=not args.no_open, timeout=args.timeout)
    except mi_auth.NeedLogin as exc:
        print(f"登录失败：{exc}", file=sys.stderr)
        return 2

    print(f"登录成功，凭据已写入：{mi_auth.CACHE_PATH}")
    print(f"serviceToken 前 8 位：{cookies['serviceToken'][:8]}…")
    print("之后 serviceToken 过期会自动用 passToken 续期。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
