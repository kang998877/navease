#!/usr/bin/env python3
"""
测试修改套餐配置接口
PUT /auth/admin/v1/tiers/{id}

鉴权：管理接口若需鉴权，请在 admin_config 中配置 ADMIN_TOKEN 或 ADMIN_API_KEY。
"""
import requests
import json
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from admin_config import AUTH_SERVICE_URL as BASE_URL, admin_headers

TIER_ID = 210  # 我的自定义套餐（210 套餐）

def get_tier_details(tier_id):
    """查询套餐详情"""
    url = f"{BASE_URL}/auth/admin/v1/tiers/{tier_id}"

    print(f"🔍 查询套餐详情...")
    print(f"URL: {url}")

    response = requests.get(url, headers=admin_headers())

    print(f"\n📊 响应状态码: {response.status_code}")
    if response.status_code == 200:
        print(f"✅ 查询成功!")
        data = response.json()
        print(f"响应数据: {json.dumps(data, indent=2, ensure_ascii=False)}")
        return data
    else:
        print(f"❌ 查询失败!")
        print(f"错误信息: {response.text}")
        return None

def list_all_tiers():
    """查询所有套餐"""
    url = f"{BASE_URL}/auth/admin/v1/tiers"

    print(f"🔍 查询所有套餐...")
    print(f"URL: {url}")

    response = requests.get(url, headers=admin_headers())

    print(f"\n📊 响应状态码: {response.status_code}")
    if response.status_code == 200:
        print(f"✅ 查询成功!")
        data = response.json()
        print(f"套餐数量: {len(data)}")
        for tier in data:
            print(f"  - ID: {tier.get('id')}, 名称: {tier.get('tierCode')}, "
                  f"EPO限额: {tier.get('dailyLimitEpo')}, EPH限额: {tier.get('dailyLimitEph')}")
        return data
    else:
        print(f"❌ 查询失败!")
        print(f"错误信息: {response.text}")
        return None

# 5 个 GNSS 系统（GPS、北斗、格洛纳斯、伽利略、QZSS）
SUPPORTED_SYSTEMS_5 = '["GPS","BDS","GLONASS","Galileo","QZSS"]'

def update_tier_210_to_custom(tier_id):
    """将套餐改为：支持 5 个系统，EPH 每日 10 次，EPO 每日 5 次"""
    url = f"{BASE_URL}/auth/admin/v1/tiers/{tier_id}"

    current_tier = get_tier_details(tier_id)
    if not current_tier:
        print("❌ 无法获取当前套餐配置，跳过测试")
        return False

    payload = {
        "id": tier_id,
        "tierCode": current_tier.get("tierCode"),
        "dataCategories": current_tier.get("dataCategories"),
        "supportedSystems": SUPPORTED_SYSTEMS_5,  # 5 个系统
        "dailyLimitEpo": 5,   # EPO 每日最大 5 次
        "dailyLimitEph": 10,  # EPH 每日最大 10 次
        "maxDevices": current_tier.get("maxDevices"),
        "freeDevices": current_tier.get("freeDevices"),
        "maxCombinations": current_tier.get("maxCombinations"),
        "serviceYears": current_tier.get("serviceYears"),
        "requireEncryption": current_tier.get("requireEncryption")
    }

    print(f"\n🔄 修改套餐：5 个系统 + EPO=5 次/日 + EPH=10 次/日 ...")
    print(f"URL: {url}")
    print(f"Payload: {json.dumps(payload, indent=2, ensure_ascii=False)}")

    response = requests.put(url, json=payload, headers=admin_headers())

    print(f"\n📊 响应状态码: {response.status_code}")
    if response.status_code == 200:
        print(f"✅ 修改成功!")
        print(f"  - 支持系统: GPS, BDS, GLONASS, Galileo, QZSS")
        print(f"  - EPO 每日限额: 5 次")
        print(f"  - EPH 每日限额: 10 次")
        print(f"✅ 缓存已自动清除，使用该套餐的 App 将在下次请求时加载新配置")
        return True
    else:
        print(f"❌ 修改失败!")
        print(f"错误信息: {response.text}")
        return False

def update_tier_daily_limits(tier_id):
    """测试修改套餐的每日限额"""
    url = f"{BASE_URL}/auth/admin/v1/tiers/{tier_id}"

    # 先获取当前配置
    current_tier = get_tier_details(tier_id)
    if not current_tier:
        print("❌ 无法获取当前套餐配置，跳过测试")
        return

    # 修改每日限额
    payload = {
        "id": tier_id,
        "tierCode": current_tier.get("tierCode"),
        "dataCategories": current_tier.get("dataCategories"),
        "supportedSystems": current_tier.get("supportedSystems"),
        "dailyLimitEpo": 100,  # 修改 EPO 每日限额
        "dailyLimitEph": 200,  # 修改 EPH 每日限额
        "maxDevices": current_tier.get("maxDevices"),
        "freeDevices": current_tier.get("freeDevices"),
        "maxCombinations": current_tier.get("maxCombinations"),
        "serviceYears": current_tier.get("serviceYears"),
        "requireEncryption": current_tier.get("requireEncryption")
    }

    print(f"\n🔄 修改套餐每日限额...")
    print(f"URL: {url}")
    print(f"Payload: {json.dumps(payload, indent=2, ensure_ascii=False)}")

    response = requests.put(url, json=payload, headers=admin_headers())

    print(f"\n📊 响应状态码: {response.status_code}")
    if response.status_code == 200:
        print(f"✅ 修改成功!")
        print(f"✅ 缓存已自动清除，所有使用该套餐的 App 将在下次请求时加载新配置")
    else:
        print(f"❌ 修改失败!")
        print(f"错误信息: {response.text}")

def update_tier_data_categories(tier_id):
    """测试修改套餐的数据类型"""
    url = f"{BASE_URL}/auth/admin/v1/tiers/{tier_id}"

    # 先获取当前配置
    current_tier = get_tier_details(tier_id)
    if not current_tier:
        print("❌ 无法获取当前套餐配置，跳过测试")
        return

    # 修改数据类型（从 EPO+EPH 改为只支持 EPH）
    payload = {
        "id": tier_id,
        "tierCode": current_tier.get("tierCode"),
        "dataCategories": "[\"EPH\"]",  # 只支持 EPH
        "supportedSystems": current_tier.get("supportedSystems"),
        "dailyLimitEpo": current_tier.get("dailyLimitEpo"),
        "dailyLimitEph": current_tier.get("dailyLimitEph"),
        "maxDevices": current_tier.get("maxDevices"),
        "freeDevices": current_tier.get("freeDevices"),
        "maxCombinations": current_tier.get("maxCombinations"),
        "serviceYears": current_tier.get("serviceYears"),
        "requireEncryption": current_tier.get("requireEncryption")
    }

    print(f"\n🔄 修改套餐数据类型...")
    print(f"URL: {url}")
    print(f"Payload: {json.dumps(payload, indent=2, ensure_ascii=False)}")

    response = requests.put(url, json=payload, headers=admin_headers())

    print(f"\n📊 响应状态码: {response.status_code}")
    if response.status_code == 200:
        print(f"✅ 修改成功!")
        print(f"✅ 现在该套餐只支持 EPH 类型，EPO 请求将被拒绝")
    else:
        print(f"❌ 修改失败!")
        print(f"错误信息: {response.text}")

def update_tier_supported_systems(tier_id):
    """测试修改套餐的支持系统"""
    url = f"{BASE_URL}/auth/admin/v1/tiers/{tier_id}"

    # 先获取当前配置
    current_tier = get_tier_details(tier_id)
    if not current_tier:
        print("❌ 无法获取当前套餐配置，跳过测试")
        return

    # 修改支持的 GNSS 系统（从 GPS+BDS 改为只支持 BDS）
    payload = {
        "id": tier_id,
        "tierCode": current_tier.get("tierCode"),
        "dataCategories": current_tier.get("dataCategories"),
        "supportedSystems": "[\"BDS\"]",  # 只支持 BDS
        "dailyLimitEpo": current_tier.get("dailyLimitEpo"),
        "dailyLimitEph": current_tier.get("dailyLimitEph"),
        "maxDevices": current_tier.get("maxDevices"),
        "freeDevices": current_tier.get("freeDevices"),
        "maxCombinations": current_tier.get("maxCombinations"),
        "serviceYears": current_tier.get("serviceYears"),
        "requireEncryption": current_tier.get("requireEncryption")
    }

    print(f"\n🔄 修改套餐支持的 GNSS 系统...")
    print(f"URL: {url}")
    print(f"Payload: {json.dumps(payload, indent=2, ensure_ascii=False)}")

    response = requests.put(url, json=payload, headers=admin_headers())

    print(f"\n📊 响应状态码: {response.status_code}")
    if response.status_code == 200:
        print(f"✅ 修改成功!")
        print(f"✅ 现在该套餐只支持 BDS 系统，GPS 请求将被拒绝")
    else:
        print(f"❌ 修改失败!")
        print(f"错误信息: {response.text}")

def update_tier_max_devices(tier_id):
    """测试修改套餐的设备数限制"""
    url = f"{BASE_URL}/auth/admin/v1/tiers/{tier_id}"

    # 先获取当前配置
    current_tier = get_tier_details(tier_id)
    if not current_tier:
        print("❌ 无法获取当前套餐配置，跳过测试")
        return

    # 修改设备数限制
    payload = {
        "id": tier_id,
        "tierCode": current_tier.get("tierCode"),
        "dataCategories": current_tier.get("dataCategories"),
        "supportedSystems": current_tier.get("supportedSystems"),
        "dailyLimitEpo": current_tier.get("dailyLimitEpo"),
        "dailyLimitEph": current_tier.get("dailyLimitEph"),
        "maxDevices": 1000,  # 修改最大设备数
        "freeDevices": current_tier.get("freeDevices"),
        "maxCombinations": current_tier.get("maxCombinations"),
        "serviceYears": current_tier.get("serviceYears"),
        "requireEncryption": current_tier.get("requireEncryption")
    }

    print(f"\n🔄 修改套餐设备数限制...")
    print(f"URL: {url}")
    print(f"Payload: {json.dumps(payload, indent=2, ensure_ascii=False)}")

    response = requests.put(url, json=payload, headers=admin_headers())

    print(f"\n📊 响应状态码: {response.status_code}")
    if response.status_code == 200:
        print(f"✅ 修改成功!")
        print(f"✅ 最大设备数已更新为 1000")
    else:
        print(f"❌ 修改失败!")
        print(f"错误信息: {response.text}")

def restore_tier_config(tier_id, original_config):
    """恢复套餐原始配置"""
    url = f"{BASE_URL}/auth/admin/v1/tiers/{tier_id}"

    print(f"\n🔄 恢复套餐原始配置...")
    print(f"URL: {url}")
    print(f"Payload: {json.dumps(original_config, indent=2, ensure_ascii=False)}")

    response = requests.put(url, json=original_config, headers=admin_headers())

    print(f"\n📊 响应状态码: {response.status_code}")
    if response.status_code == 200:
        print(f"✅ 恢复成功!")
    else:
        print(f"❌ 恢复失败!")
        print(f"错误信息: {response.text}")

if __name__ == "__main__":
    print("=" * 60)
    print("测试套餐更新接口（210 套餐：5 系统 + EPO=5 / EPH=10）")
    print("=" * 60)

    # 1. 查询所有套餐
    print("\n1️⃣ 查询所有套餐")
    print("-" * 60)
    list_all_tiers()

    # 2. 查询当前套餐配置（210 我的自定义套餐）
    print("\n\n2️⃣ 查询当前套餐配置 (ID=%s)" % TIER_ID)
    print("-" * 60)
    original_config = get_tier_details(TIER_ID)

    if original_config:
        # 3. 修改为：5 个系统 + EPH=10 次/日 + EPO=5 次/日
        print("\n\n3️⃣ 修改 210 套餐：支持 5 系统，EPO=5 次/日，EPH=10 次/日")
        print("-" * 60)
        update_tier_210_to_custom(TIER_ID)

        # 4. 确认修改结果
        print("\n\n4️⃣ 确认修改结果")
        print("-" * 60)
        get_tier_details(TIER_ID)

        # 5. 恢复原始配置（可选）
        restore = input("\n是否恢复原始配置? (y/n): ")
        if restore.lower() == 'y':
            print("\n\n5️⃣ 恢复原始配置")
            print("-" * 60)
            restore_tier_config(TIER_ID, original_config)
            get_tier_details(TIER_ID)

    print("\n" + "=" * 60)
    print("测试完成!")
    print("=" * 60)
    print("\n💡 提示:")
    print("  - 修改套餐配置后，所有使用该套餐的 App 缓存会自动清除")
    print("  - 下次请求时会从数据库重新加载新配置")
    print("  - 已用次数不会被清除，只有限额会更新")
