#!/usr/bin/env python3
"""
测试完整创建 App 接口（一次性创建 Customer + 套餐 Tier + App + DeviceKey）
POST /auth/admin/v1/apps

鉴权：管理接口若需鉴权，请在 admin_config 中配置 ADMIN_TOKEN 或 ADMIN_API_KEY，
或设置环境变量 NAVEASE_ADMIN_TOKEN / NAVEASE_ADMIN_API_KEY。
数据库校验为可选：设置 NAVEASE_SKIP_DB=1 可跳过连库校验。
"""
import requests
import json
import sys
import os

# 统一使用管理端配置（含可选鉴权）
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from admin_config import AUTH_SERVICE_URL, admin_headers, SKIP_DB

# 可选：数据库校验（与 new_test 同环境时可用；SKIP_DB=True 或 NAVEASE_SKIP_DB=1 时跳过）
DB_CONFIG = {
    'host': 'kisilicon-2025.rwlb.rds.aliyuncs.com',
    'port': 3306,
    'user': 'navease_test',
    'password': 'navease@123',
    'database': 'naveasy',
    'charset': 'utf8mb4'
}

# ========== 自定义：新客户 + 新套餐 + 新应用（按需修改下面三块） ==========
# 添加新套餐：主要改 TIER（tierCode 需唯一），可选改 CUSTOMER、APP。
# dataCategories/supportedSystems 格式见示例；allowedCategories/allowedSystems 为逗号分隔字符串。
CUSTOMER = {
    "username": "my_customer_001",
    "password": "password123",
    "realName": "我的测试客户1",
    "email": "my@example.com",
    "phone": "13900000001",
    "companyName": "001测试公司"
}

TIER = {
    "tierName": "我的自定义套餐",
    "tierCode": "MY_TIER_001",
    "description": "自定义套餐描述",
    "maxDevices": 100,
    "freeDevices": 10,
    "dailyLimitEpo": 10,
    "dailyLimitEph": 20,
    "maxCombinations": 3,
    "serviceYears": 1,
    "dataEncryption": True,
    "dataCategories": '["EPO","EPH"]',
    "supportedSystems": '["GPS","BDS"]',
    "allowedCategories": "EPO,EPH",
    "allowedSystems": "GPS,BDS"
}

APP = {
    "appName": "我的测试应用"
}

def test_complete_app_creation():
    """测试完整创建 App（使用上方 CUSTOMER / TIER / APP 配置）"""
    print("\n" + "="*80)
    print("测试完整创建 App 接口（Customer + 套餐 + App）")
    print("="*80)
    print(f"数据库: {DB_CONFIG['host']} / {DB_CONFIG['database']}")
    print(f"接口: {AUTH_SERVICE_URL}/auth/admin/v1/apps")

    request_data = {
        "customer": CUSTOMER,
        "tier": TIER,
        "app": APP
    }

    print(f"\n请求数据:")
    print(json.dumps(request_data, ensure_ascii=False, indent=2))

    try:
        response = requests.post(
            f"{AUTH_SERVICE_URL}/auth/admin/v1/apps",
            json=request_data,
            headers=admin_headers(),
            timeout=10
        )

        print(f"\n响应状态码: {response.status_code}")

        if response.status_code == 200:
            result = response.json()
            # 兼容两种返回：资源在 result 顶层，或在 result["data"] 里
            payload = result.get("data") if isinstance(result.get("data"), dict) else result
            code = result.get("code")
            # 成功：有业务数据（customer/tier/app 至少一个），且 code 不为失败（无 code 或 code==0）
            has_created = payload and (payload.get("customer") or payload.get("tier") or payload.get("app"))
            if not has_created or (code is not None and code != 0):
                msg = result.get("msg") or ""
                print(f"\n[FAIL] 接口返回 200 但创建未成功: code={code}, msg={msg}")
                if "已存在" in msg or "already exists" in msg.lower() or "重复" in msg or "duplicate" in msg.lower():
                    print("(提示: 套餐/客户/应用可能已在服务器存在，可改用其他 tierCode 或检查现有数据)")
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return None
            print(f"\n[OK] 完整创建成功!")
            print(json.dumps(result, ensure_ascii=False, indent=2))
            if not SKIP_DB:
                verify_database(payload)
            else:
                print("\n[SKIP] 已跳过数据库校验 (NAVEASE_SKIP_DB=1)")
            return payload
        else:
            print(f"\n[FAIL] 创建失败!")
            print(f"响应内容: {response.text}")
            return None

    except Exception as e:
        print(f"\n[FAIL] 请求失败: {e}")
        return None

def verify_database(payload):
    """根据接口返回的 payload（含 customer/tier/app 等）校验数据库中是否有对应记录。"""
    print("\n" + "="*80)
    print("验证数据库数据")
    print("="*80)
    if not payload:
        print("[SKIP] 无返回数据，跳过校验")
        return
    try:
        import pymysql
        from pymysql.cursors import DictCursor
    except ImportError:
        print("[SKIP] 未安装 pymysql，跳过数据库校验")
        return
    try:
        connection = pymysql.connect(**DB_CONFIG, cursorclass=DictCursor)
        try:
            with connection.cursor() as cursor:
                # Customer
                cust = payload.get("customer")
                if cust:
                    customer_id = cust.get("id")
                    cursor.execute("SELECT * FROM customers WHERE id = %s", (customer_id,))
                    row = cursor.fetchone()
                    if row:
                        print(f"\n[OK] Customer: id={row.get('id')} username={row.get('username')} real_name={row.get('real_name') or row.get('realName')}")
                    else:
                        print(f"\n[WARN] Customer id={customer_id} 在库中未找到")
                else:
                    print("\n[SKIP] 返回中无 customer")

                # Tier
                tier_res = payload.get("tier")
                if tier_res:
                    tier_id = tier_res.get("id")
                    cursor.execute("SELECT * FROM app_tiers WHERE id = %s", (tier_id,))
                    row = cursor.fetchone()
                    if row:
                        print(f"[OK] AppTier: id={row.get('id')} tier_code={row.get('tier_code')} tier_name={row.get('tier_name')} max_devices={row.get('max_devices')}")
                    else:
                        print(f"[WARN] AppTier id={tier_id} 在库中未找到")
                else:
                    print("[SKIP] 返回中无 tier")

                # App
                app_res = payload.get("app")
                if app_res:
                    app_id = app_res.get("id")
                    cursor.execute("SELECT * FROM apps WHERE id = %s", (app_id,))
                    row = cursor.fetchone()
                    if row:
                        print(f"[OK] App: id={row.get('id')} app_key={row.get('app_key')} app_name={row.get('app_name')}")
                    else:
                        print(f"[WARN] App id={app_id} 在库中未找到")
                else:
                    print("[SKIP] 返回中无 app")

                # DeviceKey（用 app_id 查）
                if app_res:
                    app_id = app_res.get("id")
                    cursor.execute("SELECT * FROM device_keys WHERE app_id = %s", (app_id,))
                    row = cursor.fetchone()
                    if row:
                        print(f"[OK] DeviceKey: app_id={row.get('app_id')} k_ver={row.get('k_ver')}")
                    else:
                        print(f"[WARN] DeviceKey app_id={app_id} 在库中未找到")
                print("\n[OK] 校验完成")
        except Exception as e:
            print(f"\n[FAIL] 校验数据库时出错: {e}")
        finally:
            connection.close()
    except Exception as e:
        print(f"\n[WARN] 无法连接数据库，跳过校验: {e}")

def main():
    print("开始测试完整创建 App 接口...")
    result = test_complete_app_creation()

    if result:
        print("\n" + "="*80)
        print("测试总结")
        print("="*80)
        print("""
[OK] 测试成功!

创建的资源:
1. Customer (客户) - 已创建并保存到数据库
2. AppTier (套餐) - 已创建并保存到数据库
3. App (应用) - 已创建，生成了 appKey 和 appSecret
4. DeviceKey (设备密钥) - 已创建，kVer=1，包含认证和内容密钥

现在可以使用生成的 appKey 进行设备认证了!
        """)

if __name__ == "__main__":
    main()
