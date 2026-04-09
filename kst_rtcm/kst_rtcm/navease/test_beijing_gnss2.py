#!/usr/bin/env python3
"""测试北京位置的GPS系统，包括EPH和EPO数据类型"""

import struct
import time
import hmac
import hashlib
import base64
import os
import requests
import redis

# 凭证配置
APP_KEY = 'uqwfdkL65O9w1CHNpf5K09qAmGP8GsAK'
APP_SECRET_RAW = 'KytHPzUKZs6YXeFEDGT4tCNWVUFxMkAA'  # 32位ASCII明文appsecret
AUTH_KEY_HEX = '01234567890123456789012345678901'  # 32字节authkey

# 密钥字节
APP_SECRET = APP_SECRET_RAW.encode('ascii')  # 直接用ASCII字节作为HMAC key（与Java/C#侧一致）
AUTH_KEY = AUTH_KEY_HEX.encode('ascii')  # authkey作为字节

# 默认设备参数
DEFAULT_CHIP_ID = 0x010203040507  # 6字节chipId
DEFAULT_K_VER = 0  # 密钥版本

API_BASE_URL = "http://api.navease.kisilicon.com/v1/credential"
#API_BASE_URL = "http://localhost:8091/v1/credential"

# 北京坐标
BEIJING_LAT = 49
BEIJING_LON = 146

# Redis 配置
REDIS_HOST = 'r-2zenn587rhbw6n4juipd.redis.rds.aliyuncs.com'
REDIS_PORT = 6379
REDIS_USERNAME = 'kisilicon_cloud_redis'
REDIS_PASSWORD = 'kisilicon@123az'

REDIS_CONFIG = {
    'host': REDIS_HOST,
    'port': REDIS_PORT,
    'username': REDIS_USERNAME,
    'password': REDIS_PASSWORD,
    'db': 0,
    'decode_responses': False  # 改为 False，因为存储的是二进制数据
}


# ============================================================================
# 凭证生成函数
# ============================================================================

def pad_to_length(data: bytes, length: int) -> bytes:
    """将数据填充或截断到指定长度（用空格填充）"""
    if len(data) >= length:
        return data[:length]
    return data + b' ' * (length - len(data))


def base64url_from_bytes(data: bytes) -> str:
    """
    将字节数据转换为URL安全的base64字符串（不带填充）
    模拟C#代码: Convert.ToBase64String(credential).TrimEnd('=').Replace('+', '-').Replace('/', '_')
    """
    # 先进行标准base64编码
    b64 = base64.b64encode(data).decode('ascii')
    # 移除末尾的等号，替换+和/为-和_
    return b64.rstrip('=').replace('+', '-').replace('/', '_')


def generate_sdk_cred(chip_id: int, k_ver: int, auth_key: bytes, req_nonce: int = None) -> bytes:
    """
    生成 SDK Cred (auth_method=0x01)
    结构: cred_ver(1) + auth_method(1) + body(35) + mac(16) = 53字节
    body: chipId(6) + k_ver(1) + req_nonce(8) + sw_info(20) = 35字节
    最终base64url编码后长度71字节
    """
    if req_nonce is None:
        req_nonce = int(time.time() * 1000000) & 0xFFFFFFFFFFFFFFFF

    # 构建body (35字节)
    body = bytearray(35)
    # chipId: 6字节，大端序
    body[0:6] = chip_id.to_bytes(6, byteorder='big')
    # k_ver: 1字节
    body[6] = k_ver
    # req_nonce: 8字节，大端序
    struct.pack_into('>Q', body, 7, req_nonce)
    # sw_info: 20字节，留空

    # 构建待签名数据: cred_ver + auth_method + body
    data_to_sign = bytearray(2 + len(body))
    data_to_sign[0] = 0x01  # cred_ver
    data_to_sign[1] = 0x01  # auth_method (SDK)
    data_to_sign[2:] = body

    # 计算MAC: HMAC-SHA256(auth_key, cred_ver|auth_method|body)，取前16字节
    mac_full = hmac.new(auth_key, bytes(data_to_sign), hashlib.sha256).digest()
    mac_16 = mac_full[:16]  # 取前16字节（0-15）

    # 组装完整凭证: cred_ver(1) + auth_method(1) + body(35) + mac(16) = 53字节
    cred = bytearray(53)
    cred[0:37] = data_to_sign
    cred[37:53] = mac_16

    return bytes(cred)


def generate_sdk_cred_base64(chip_id: int, k_ver: int, auth_key: bytes, req_nonce: int = None) -> str:
    """生成 SDK Cred 并返回base64url编码字符串 (71字节)"""
    cred_bytes = generate_sdk_cred(chip_id, k_ver, auth_key, req_nonce)
    # 使用新的base64编码方法
    return base64url_from_bytes(cred_bytes)


def generate_ak_cred(app_key: str, device_id: str, app_secret: bytes) -> str:
    """
    生成 AK Cred (auth_method=0x02)
    结构: cred_ver(1) + auth_method(1) + body(64) + mac(16) = 82字节
    body: app_key(32) + device_id(32) = 64字节
    最终base64url编码后长度112字节
    """
    # 构建body (64字节)
    ak_bytes = pad_to_length(app_key.encode('ascii'), 32)
    device_id_bytes = pad_to_length(device_id.encode('ascii'), 32)
    body = ak_bytes + device_id_bytes

    # 构建待签名数据: cred_ver + auth_method + body
    data_to_sign = bytearray(66)
    data_to_sign[0] = 0x01  # cred_ver
    data_to_sign[1] = 0x02  # auth_method (AK)
    data_to_sign[2:66] = body

    # 计算MAC: HMAC-SHA256(app_secret, cred_ver|auth_method|body)，取低16字节
    mac_full = hmac.new(app_secret, bytes(data_to_sign), hashlib.sha256).digest()
    mac_16 = mac_full[:16]  # 取前16字节（0-15）

    # 组装完整凭证: cred_ver(1) + auth_method(1) + body(64) + mac(16) = 82字节
    cred = bytearray(82)
    cred[0:66] = data_to_sign
    cred[66:82] = mac_16

    # 使用新的base64编码方法
    return base64url_from_bytes(bytes(cred))


def generate_ak_sdk_cred(app_key: str, chip_id: int, k_ver: int,
                         app_secret: bytes, auth_key: bytes, req_nonce: int = None) -> str:
    """
    生成 AK+SDK Cred (auth_method=0x03)
    结构: cred_ver(1) + auth_method(1) + body(103) + mac(16) = 121字节
    body: app_key(32) + sdk_cred_base64(71) = 103字节
    最终base64url编码后长度164字节
    """
    # 生成SDK Cred (base64url编码，71字节)
    sdk_cred_b64 = generate_sdk_cred_base64(chip_id, k_ver, auth_key, req_nonce)

    # 构建body (103字节): appkey(32) + sdk_cred_base64(71)
    ak_bytes = pad_to_length(app_key.encode('ascii'), 32)
    sdk_cred_bytes = sdk_cred_b64.encode('ascii')  # 71字节
    body = ak_bytes + sdk_cred_bytes

    # 构建待签名数据: cred_ver + auth_method + body
    data_to_sign = bytearray(2 + len(body))
    data_to_sign[0] = 0x01  # cred_ver
    data_to_sign[1] = 0x03  # auth_method (AK+SDK)
    data_to_sign[2:] = body

    # 计算MAC: HMAC-SHA256(app_secret, cred_ver|auth_method|body)，取低16字节
    mac_full = hmac.new(app_secret, bytes(data_to_sign), hashlib.sha256).digest()
    mac_16 = mac_full[:16]  # 取前16字节（0-15）

    # 组装完整凭证: cred_ver(1) + auth_method(1) + body(103) + mac(16) = 121字节
    cred = bytearray(121)
    cred[0] = 0x01  # cred_ver
    cred[1] = 0x03  # auth_method (AK+SDK)
    cred[2:105] = body
    cred[105:121] = mac_16

    # 使用新的base64编码方法
    return base64url_from_bytes(bytes(cred))


def generate_credential() -> str:
    """使用配置的参数生成AK+SDK Cred"""
    return generate_ak_sdk_cred(
        app_key=APP_KEY,
        chip_id=DEFAULT_CHIP_ID,
        k_ver=DEFAULT_K_VER,
        app_secret=APP_SECRET,
        auth_key=AUTH_KEY
    )


# ============================================================================
# Redis 数据检查函数
# ============================================================================

def check_redis_data(redis_client, data_type: str, gnss_system: str):
    """检查 Redis 中的数据状态"""
    print(f"\n   检查 Redis 数据状态 ({data_type.upper()}):")

    if data_type == 'eph':
        # EPH 数据检查
        key_pattern = f"agnss:eph:{gnss_system}:location*:versions"
        print(f"   键模式: {key_pattern}")

        # 检查所有 location 的版本
        for i in range(10):
            key = f"agnss:eph:{gnss_system}:location{i}:versions"
            versions = redis_client.zrange(key, 0, -1, withscores=True)
            if versions:
                print(f"   {key}:")
                for version, score in versions[:3]:  # 只显示前3个
                    if isinstance(version, bytes):
                        version_str = version.hex()[:32] + '...' if len(version) > 16 else version.hex()
                    else:
                        version_str = str(version)
                    print(f"     - 版本: {version_str}, 时间戳: {int(score)}")
                if len(versions) > 3:
                    print(f"     ... 还有 {len(versions) - 3} 个版本")

    elif data_type == 'epo':
        # EPO 数据检查
        key_pattern = f"agnss:epo:{gnss_system}:location*:versions"
        print(f"   键模式: {key_pattern}")

        # 检查所有 location 的版本
        for i in range(10):
            key = f"agnss:epo:{gnss_system}:location{i}:versions"
            versions = redis_client.zrange(key, 0, -1, withscores=True)
            if versions:
                print(f"   {key}:")
                for version, score in versions[:3]:  # 只显示前3个
                    if isinstance(version, bytes):
                        version_str = version.hex()[:32] + '...' if len(version) > 16 else version.hex()
                    else:
                        version_str = str(version)
                    print(f"     - 版本: {version_str}, 时间戳: {int(score)}")
                if len(versions) > 3:
                    print(f"     ... 还有 {len(versions) - 3} 个版本")


def test_query(data_type: str, gnss_system: str, latitude: float, longitude: float, redis_client):
    """测试查询并检查数据"""
    print("="*80)
    print(f"测试: 数据类型={data_type.upper()}, GNSS系统={gnss_system.upper()}, 位置=北京({latitude}, {longitude})")
    print("="*80)

    # 1. 查询前检查 Redis 数据状态
    print("\n【查询前】检查 Redis 数据状态:")
    check_redis_data(redis_client, data_type, gnss_system)

    # 2. 生成凭证
    print("\n【步骤 1】生成AK+SDK凭证...")
    credential = generate_credential()
    print(f"✅ 凭证: {credential}")
    print(f"   凭证长度: {len(credential)} 字节")

    # 3. 发送请求
    print("\n【步骤 2】发送请求...")
    print(f"   URL: {API_BASE_URL}")
    print(f"   参数: data={data_type}, gnss={gnss_system}, loc={latitude},{longitude}")

    params = {
        "data": data_type,
        "gnss": gnss_system,
        "cred": credential,
        "loc": f"{latitude},{longitude}"
    }

    response = requests.get(API_BASE_URL, params=params)

    print(f"\n【步骤 3】响应结果:")
    print(f"   状态码: {response.status_code}")

    success = False
    url = None

    if response.status_code != 200:
        print(f"❌ HTTP 请求失败: {response.status_code}")
        print(f"   响应内容: {response.text[:200]}")
    else:
        try:
            # 解析 KSR-0xA00 二进制响应
            data = response.content
            if len(data) < 14:
                print(f"❌ 响应数据太短: {len(data)} bytes")
            else:
                # 解析响应头
                data_info = data[0]
                code = struct.unpack('>H', data[1:3])[0]
                payload_type = data[3]
                ttl_sec = struct.unpack('>H', data[4:6])[0]
                utc_time_ms = struct.unpack('>Q', data[6:14])[0]

                print(f"   KSR 响应码: {code}")
                print(f"   载荷类型: {payload_type} ({'URL' if payload_type == 0 else 'DATA'})")
                print(f"   TTL: {ttl_sec}s")

                if code == 0:
                    # 成功
                    if payload_type == 0:  # URL 型
                        url_len = struct.unpack('>I', data[14:18])[0]
                        url = data[18:18+url_len].decode('utf-8')
                        print(f"\n✅ 成功获取 URL:")
                        print(f"   {url}")
                        success = True
                    else:  # 直接数据
                        data_len = struct.unpack('>I', data[14:18])[0]
                        print(f"\n✅ 成功获取直接数据: {data_len} bytes")
                        success = True
                else:
                    # 失败
                    print(f"\n❌ 请求失败: code={code}")
                    if len(data) > 14:
                        try:
                            error_len = struct.unpack('>I', data[14:18])[0]
                            if len(data) >= 18 + error_len:
                                error_msg = data[18:18+error_len].decode('utf-8', errors='ignore')
                                print(f"   错误信息: {error_msg}")
                        except:
                            pass
        except Exception as e:
            print(f"\n❌ 解析响应异常: {str(e)}")
            import traceback
            traceback.print_exc()

    # 4. 查询后检查数据状态
    print("\n【查询后】检查 Redis 数据状态:")
    check_redis_data(redis_client, data_type, gnss_system)

    # 5. 总结
    print("\n" + "="*80)
    print("【总结】")
    print(f"   数据类型: {data_type.upper()}")
    print(f"   GNSS系统: {gnss_system.upper()}")
    print(f"   位置: 北京 ({latitude}, {longitude})")
    print(f"   查询是否成功: {'是' if success else '否'}")
    if url:
        print(f"   返回URL: {url}")
    print("="*80)
    print()

    return success, url


def main():
    """测试北京位置的GPS系统，包括EPH和EPO数据类型"""
    print("\n" + "="*80)
    print("测试北京位置的GPS系统 - EPH和EPO数据类型")
    print("="*80)
    print()

    # 初始化 Redis 客户端
    print("【初始化】连接 Redis...")
    redis_client = redis.Redis(**REDIS_CONFIG)
    try:
        redis_client.ping()
        print("✅ Redis 连接成功")
    except Exception as e:
        print(f"❌ Redis 连接失败: {str(e)}")
        return

    # 测试配置 - 测试GPS系统的EPH和EPO
    test_cases = [
        {"data_type": "eph", "gnss_system": "qzss", "lat": BEIJING_LAT, "lon": BEIJING_LON},
        {"data_type": "epo", "gnss_system": "qzss", "lat": BEIJING_LAT, "lon": BEIJING_LON},
    ]

    results = {}
    for test_case in test_cases:
        try:
            test_name = f"{test_case['data_type'].upper()}-{test_case['gnss_system'].upper()}"
            success, url = test_query(
                test_case['data_type'],
                test_case['gnss_system'],
                test_case['lat'],
                test_case['lon'],
                redis_client
            )
            results[test_name] = {"success": success, "url": url}
            time.sleep(1)  # 避免请求过快
        except Exception as e:
            print(f"\n❌ 测试 {test_name} 时出错: {str(e)}")
            import traceback
            traceback.print_exc()
            results[test_name] = {"success": False, "url": None}

    # 关闭 Redis 连接
    redis_client.close()

    # 最终总结
    print("\n" + "="*80)
    print("【最终总结】")
    print("="*80)
    print(f"测试位置: 北京 ({BEIJING_LAT}, {BEIJING_LON})")
    print(f"GNSS系统: GPS")
    print()
    for test_name, result in results.items():
        status = "✅ 成功" if result['success'] else "❌ 失败"
        print(f"   {test_name:20s} {status}")
        if result['url']:
            print(f"      URL: {result['url']}")
    print("="*80)


if __name__ == '__main__':
    main()