#!/usr/bin/env python3
"""
删除套餐(Tier)下的某个“实例”（这里按最常见含义：删除某个 App）。

做法：
1) 先连数据库，找出指定 tier_id 关联的 apps（SKIP_DB 或 NAVEASE_SKIP_DB=1 时可改用 --app-id 直接指定）
2) 让你选择要删除的 app_id
3) 仅调用管理 API 的 DELETE（不会默认直接删库）

鉴权：管理接口若需鉴权，请在 admin_config 中配置。
"""
import argparse
import json
import sys
import os
import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from admin_config import AUTH_SERVICE_URL, admin_headers, SKIP_DB

TIER_ID = 210

DB_CONFIG = {
    "host": "kisilicon-2025.rwlb.rds.aliyuncs.com",
    "port": 3306,
    "user": "navease_test",
    "password": "navease@123",
    "database": "naveasy",
    "charset": "utf8mb4",
}


def _detect_app_tier_fk_column(conn) -> str | None:
    """在 apps 表里探测 tier 外键字段名。"""
    candidates = ["tier_id", "tierId", "app_tier_id", "appTierId", "tierID", "app_tierid"]
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT COLUMN_NAME
            FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'apps'
            """,
            (DB_CONFIG["database"],),
        )
        cols = {r["COLUMN_NAME"] for r in cur.fetchall()}
    for c in candidates:
        if c in cols:
            return c
    return None


def list_apps_under_tier(tier_id: int):
    """从数据库列出某个套餐下的 apps（若无法探测关联字段，则报错）。"""
    try:
        import pymysql
        from pymysql.cursors import DictCursor
    except ImportError:
        raise RuntimeError("未安装 pymysql，无法从数据库列出 App。可设置 NAVEASE_SKIP_DB=1 并用 --app-id 指定要删除的 app_id。")
    conn = pymysql.connect(**DB_CONFIG, cursorclass=DictCursor)
    try:
        fk = _detect_app_tier_fk_column(conn)
        if not fk:
            raise RuntimeError("未能在 apps 表中探测到 tier 外键字段（tier_id / app_tier_id 等）。")

        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT id, app_key, app_name, {fk} AS tier_fk
                FROM apps
                WHERE {fk} = %s
                ORDER BY id DESC
                """,
                (tier_id,),
            )
            rows = cur.fetchall()
        return fk, rows
    finally:
        conn.close()


def try_delete_app_via_api(app_id: int):
    """尝试调用可能的 DELETE 路径，打印每次尝试的返回。"""
    candidates = [
        f"{AUTH_SERVICE_URL}/auth/admin/v1/apps/{app_id}",
        f"{AUTH_SERVICE_URL}/auth/admin/v1/app/{app_id}",
        f"{AUTH_SERVICE_URL}/auth/admin/v1/apps/delete/{app_id}",
        f"{AUTH_SERVICE_URL}/admin/v1/apps/{app_id}",
        f"{AUTH_SERVICE_URL}/admin/v1/app/{app_id}",
    ]

    headers = admin_headers()

    print("\n" + "=" * 80)
    print(f"开始尝试删除 App: id={app_id}")
    print("=" * 80)
    for url in candidates:
        try:
            resp = requests.delete(url, headers=headers, timeout=15)
        except Exception as e:
            print(f"\n[ERR] DELETE {url} 请求异常: {e}")
            continue

        body_preview = resp.text
        if len(body_preview) > 800:
            body_preview = body_preview[:800] + " ...<truncated>"

        print(f"\n[TRY] DELETE {url}")
        print(f"  status={resp.status_code}")
        if body_preview:
            print(f"  body={body_preview}")

        # 经验判断：200/204 多半成功；有些服务返回 200 且 code==0
        if resp.status_code in (200, 204):
            try:
                j = resp.json()
                if isinstance(j, dict) and j.get("code") not in (None, 0):
                    # 业务失败
                    pass
                else:
                    print("\n[OK] 看起来删除已成功（建议再查库/再 GET 验证）")
                    return True
            except Exception:
                print("\n[OK] 看起来删除已成功（建议再查库/再 GET 验证）")
                return True

    print("\n[FAIL] 所有候选 DELETE 路径均未确认成功。")
    print("可能原因：该环境未开放删除接口/需要鉴权 token/路径不同。")
    return False


def main():
    parser = argparse.ArgumentParser(description="删除套餐下的 App（可选：跳过 DB 并用 --app-id 指定）")
    parser.add_argument("--app-id", type=int, help="直接指定要删除的 app_id（与 NAVEASE_SKIP_DB=1 配合使用）")
    parser.add_argument("-y", "--yes", action="store_true", help="跳过确认直接删除（仅在与 --app-id 同时使用时生效）")
    args = parser.parse_args()

    print("=" * 80)
    print(f"删除套餐下的 App（tier_id={TIER_ID}）")
    print("=" * 80)
    print(f"API: {AUTH_SERVICE_URL}")

    app_id = args.app_id
    if SKIP_DB:
        if app_id is None:
            print("[FAIL] NAVEASE_SKIP_DB=1 时请使用 --app-id <id> 指定要删除的 app_id。")
            sys.exit(1)
        print(f"使用 --app-id={app_id}（已跳过数据库列举）")
    else:
        print(f"DB:  {DB_CONFIG['host']} / {DB_CONFIG['database']}")
        try:
            fk, apps = list_apps_under_tier(TIER_ID)
        except Exception as e:
            print(f"\n[FAIL] 无法从数据库列出套餐下的 App: {e}")
            print("提示: 设置 NAVEASE_SKIP_DB=1 并用 --app-id <id> 直接指定要删除的 app_id。")
            sys.exit(1)

        print("\n" + "-" * 80)
        print(f"apps 表关联字段: {fk}")
        print(f"该套餐下 App 数量: {len(apps)}")
        for a in apps:
            print(f"  - app_id={a.get('id')}, app_key={a.get('app_key')}, app_name={a.get('app_name')}")

        if not apps:
            print("\n[SKIP] 该套餐下没有 App，结束。")
            return

        if app_id is None:
            raw = input("\n请输入要删除的 app_id（或回车取消）: ").strip()
            if not raw:
                print("[CANCEL] 未输入 app_id，退出。")
                return
            try:
                app_id = int(raw)
            except ValueError:
                print("[FAIL] app_id 必须是整数。")
                sys.exit(1)

        if app_id not in {int(a["id"]) for a in apps if a.get("id") is not None}:
            print("[WARN] 该 app_id 不在上述列表里（仍会继续尝试删除，但请确认你没输错）。")

    if app_id is None:
        print("[FAIL] 未指定 app_id。")
        sys.exit(1)

    if not args.yes:
        confirm = input(f"确认删除 app_id={app_id} ? (y/n): ").strip().lower()
        if confirm != "y":
            print("[CANCEL] 已取消。")
            return

    ok = try_delete_app_via_api(app_id)
    if not ok:
        print("\n可能原因：该环境未开放删除接口/需要鉴权 token/路径不同。")


if __name__ == "__main__":
    main()

