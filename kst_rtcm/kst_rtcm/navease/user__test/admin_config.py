#!/usr/bin/env python3
"""
管理端脚本统一配置（创建套餐、修改套餐、删除 App 等）。

鉴权说明：
- 数据接口（EPH/EPO 请求）使用 AK+SDK 设备鉴权（见 api_tests.py / new_test.py）。
- 管理接口（/auth/admin/v1/...）若服务端要求鉴权，可配置 ADMIN_TOKEN 或 ADMIN_API_KEY，
  脚本会将其加入请求头；未配置时与旧版一致（无鉴权，仅适用于未启用管理鉴权的环境）。
"""
import os

# 管理接口基地址（与 api_tests 的 API 域名一致）
AUTH_SERVICE_URL = os.environ.get("NAVEASE_AUTH_URL", "http://api.navease.kisilicon.com")

# 可选：管理端鉴权。若服务端对 /auth/admin/* 要求鉴权，在此配置或设置环境变量。
# - Bearer Token: 设置 NAVEASE_ADMIN_TOKEN，请求头为 Authorization: Bearer <token>
# - API Key: 设置 NAVEASE_ADMIN_API_KEY，请求头为 X-API-Key: <key>（按服务端约定可改为其它 key 名）
ADMIN_TOKEN = os.environ.get("NAVEASE_ADMIN_TOKEN", "")
ADMIN_API_KEY = os.environ.get("NAVEASE_ADMIN_API_KEY", "")


def admin_headers():
    """返回发往管理接口的请求头（含可选鉴权）。"""
    headers = {"Content-Type": "application/json"}
    if ADMIN_TOKEN:
        headers["Authorization"] = f"Bearer {ADMIN_TOKEN}"
    if ADMIN_API_KEY:
        headers["X-API-Key"] = ADMIN_API_KEY
    return headers


# 是否跳过数据库操作（无 RDS 或不想连库时设为 True，或设置环境变量 NAVEASE_SKIP_DB=1）
SKIP_DB = os.environ.get("NAVEASE_SKIP_DB", "").strip().lower() in ("1", "true", "yes")
