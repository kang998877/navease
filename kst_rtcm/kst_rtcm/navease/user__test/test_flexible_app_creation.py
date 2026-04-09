#!/usr/bin/env python3
"""
测试灵活的完整创建 App 接口
支持三种模式：
1. 使用已存在的 customerId 和 tierId
2. 完全自定义创建新的 customer 和 tier
3. 混合模式

鉴权：管理接口若需鉴权，请在 admin_config 中配置；数据库为可选（NAVEASE_SKIP_DB=1 时跳过查库）。
"""
import requests
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from admin_config import AUTH_SERVICE_URL, admin_headers, SKIP_DB

DB_CONFIG = {
    'host': 'kisilicon-2025.rwlb.rds.aliyuncs.com',
    'port': 3306,
    'user': 'navease_test',
    'password': 'navease@123',
    'database': 'naveasy',
    'charset': 'utf8mb4'
}

# 模式1 优先使用的客户与套餐（与 test_complete_app_creation 中刚添加的一致）
MODE1_PREFER_CUSTOMER_USERNAME = "my_customer_001"
MODE1_PREFER_TIER_CODE = "MY_TIER_001"

def get_existing_customer_and_tier():
    """获取已存在的 customer 和 tier，优先使用刚添加的 my_customer_001 / MY_TIER_001"""
    if SKIP_DB:
        return None, None
    try:
        import pymysql
        from pymysql.cursors import DictCursor
    except ImportError:
        return None, None
    try:
        connection = pymysql.connect(**DB_CONFIG, cursorclass=DictCursor)
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT id, username FROM customers WHERE username = %s LIMIT 1",
                    (MODE1_PREFER_CUSTOMER_USERNAME,)
                )
                customer = cursor.fetchone()
                if not customer:
                    cursor.execute("SELECT id, username FROM customers ORDER BY id DESC LIMIT 1")
                    customer = cursor.fetchone()

                cursor.execute(
                    "SELECT id, tier_name, tier_code FROM app_tiers WHERE tier_code = %s LIMIT 1",
                    (MODE1_PREFER_TIER_CODE,)
                )
                tier = cursor.fetchone()
                if not tier:
                    cursor.execute("SELECT id, tier_name, tier_code FROM app_tiers ORDER BY id DESC LIMIT 1")
                    tier = cursor.fetchone()

                return customer, tier
        finally:
            connection.close()
    except Exception:
        return None, None

def test_mode1_use_existing_ids():
    """模式1: 使用已存在的 customerId 和 tierId"""
    print("\n" + "="*80)
    print("模式1: 使用已存在的 customerId 和 tierId")
    print("="*80)

    customer, tier = get_existing_customer_and_tier()

    if not customer or not tier:
        print("[SKIP] 数据库中没有现有的 customer 或 tier，跳过此测试")
        return None

    print(f"\n使用已存在的:")
    print(f"  Customer ID: {customer['id']}, Username: {customer['username']}")
    print(f"  Tier ID: {tier['id']}, Name: {tier['tier_name']}, Code: {tier['tier_code']}")

    request_data = {
        "customerId": customer['id'],
        "tierId": tier['id'],
        "app": {
            "appName": "模式1_基于已有套餐的新应用"
        }
    }

    return call_api(request_data, "模式1")

def test_mode2_create_new():
    """模式2: 完全自定义创建新的 customer 和 tier"""
    print("\n" + "="*80)
    print("模式2: 完全自定义创建新的 customer 和 tier")
    print("="*80)

    request_data = {
        "customer": {
            "username": "mode2_test_user",
            "password": "password123",
            "realName": "模式2测试用户",
            "email": "mode2@test.com",
            "phone": "13900000002"
        },
        "tier": {
            "tierName": "模式2测试套餐",
            "tierCode": "MODE2_TIER",
            "description": "模式2测试套餐描述",
            "maxDevices": 500,
            "freeDevices": 50,
            "dailyLimitEpo": 5,
            "dailyLimitEph": 10,
            "maxCombinations": 2,
            "serviceYears": 1,
            "dataEncryption": True,
            "dataCategories": '["EPO","EPH"]',
            "supportedSystems": '["GPS","BDS"]'
        },
        "app": {
            "appName": "模式2测试应用_全新创建"
        }
    }

    return call_api(request_data, "模式2")

def test_mode3_mixed_existing_customer():
    """模式3: 使用已存在的 customerId，创建新的 tier"""
    print("\n" + "="*80)
    print("模式3: 使用已存在的 customerId，创建新的 tier")
    print("="*80)

    customer, _ = get_existing_customer_and_tier()

    if not customer:
        print("[SKIP] 数据库中没有现有的 customer，跳过此测试")
        return None

    print(f"\n使用已存在的 Customer ID: {customer['id']}, Username: {customer['username']}")
    print(f"创建新的 Tier")

    request_data = {
        "customerId": customer['id'],
        "tier": {
            "tierName": "模式3测试套餐",
            "tierCode": "MODE3_TIER",
            "description": "模式3混合模式套餐",
            "maxDevices": 800,
            "freeDevices": 80,
            "dailyLimitEpo": 8,
            "dailyLimitEph": 15,
            "maxCombinations": 2,
            "serviceYears": 2,
            "dataEncryption": True,
            "dataCategories": '["EPO","EPH","ALM"]',
            "supportedSystems": '["GPS","BDS","GLONASS"]'
        },
        "app": {
            "appName": "模式3测试应用_混合模式"
        }
    }

    return call_api(request_data, "模式3")

def test_mode4_mixed_existing_tier():
    """模式4: 创建新的 customer，使用已存在的 tierId"""
    print("\n" + "="*80)
    print("模式4: 创建新的 customer，使用已存在的 tierId")
    print("="*80)

    _, tier = get_existing_customer_and_tier()

    if not tier:
        print("[SKIP] 数据库中没有现有的 tier，跳过此测试")
        return None

    print(f"\n创建新的 Customer")
    print(f"使用已存在的 Tier ID: {tier['id']}, Name: {tier['tier_name']}")

    request_data = {
        "customer": {
            "username": "mode4_test_user",
            "password": "password123",
            "realName": "模式4测试用户",
            "email": "mode4@test.com",
            "phone": "13900000004"
        },
        "tierId": tier['id'],
        "app": {
            "appName": "模式4测试应用_混合模式"
        }
    }

    return call_api(request_data, "模式4")

def call_api(request_data, mode_name):
    """调用 API"""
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
            # 兼容返回在 result 顶层或 result["data"] 里
            payload = result.get("data") if isinstance(result.get("data"), dict) else result
            if result.get("code", 0) != 0 and result.get("code") is not None:
                print(f"\n[FAIL] {mode_name} 业务失败: code={result.get('code')}, msg={result.get('msg')}")
                print(response.text[:500] if len(response.text) > 500 else response.text)
                return None
            c = payload.get("customer") or {}
            t = payload.get("tier") or {}
            a = payload.get("app") or {}
            d = payload.get("deviceKey") or {}
            if not a.get("id"):
                print(f"\n[FAIL] {mode_name} 返回中无有效 app 数据")
                print(json.dumps(result, ensure_ascii=False, indent=2)[:800])
                return None
            print(f"\n[OK] {mode_name} 创建成功!")
            print(f"  Customer: ID={c.get('id')}, Username={c.get('username')}")
            print(f"  Tier: ID={t.get('id')}, Code={t.get('tierCode')}")
            print(f"  App: ID={a.get('id')}, AppKey={a.get('appKey')}")
            print(f"  DeviceKey: ID={d.get('id')}, kVer={d.get('kVer')}")
            return payload
        else:
            print(f"\n[FAIL] {mode_name} 创建失败!")
            print(f"响应内容: {response.text}")
            return None

    except Exception as e:
        print(f"\n[FAIL] {mode_name} 请求失败: {e}")
        return None

def main():
    print("="*80)
    print("测试模式1: 使用已存在的 Customer + Tier 创建新 App")
    print("（优先使用刚添加的 my_customer_001 / MY_TIER_001）")
    print("="*80)

    result = test_mode1_use_existing_ids()

    print("\n" + "="*80)
    print("测试总结")
    print("="*80)
    if result:
        a = result.get("app") or {}
        c = result.get("customer") or {}
        t = result.get("tier") or {}
        print(f"\n[OK] 模式1 成功，新 App 已创建:")
        print(f"  AppKey: {a.get('appKey')}")
        print(f"  AppName: {a.get('appName')}")
        print(f"  Customer: {c.get('username')} (ID: {c.get('id')})")
        print(f"  Tier: {t.get('tierCode')} (ID: {t.get('id')})")
        print("\n可使用上述 AppKey 进行设备认证。")
    else:
        print("\n[FAIL] 模式1 测试未成功")

if __name__ == "__main__":
    main()
