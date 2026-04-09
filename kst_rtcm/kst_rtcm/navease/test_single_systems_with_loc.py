#!/usr/bin/env python3
"""测试所有单 GNSS 系统的 EPH 数据（不包含组合数据），查询时带上 loc 字段。
回归测试：使用最新鉴权（AK+SDK auth_method=0x03）及最新 APP_KEY，不依赖数据库。"""

import hmac
import hashlib
import base64
import struct
import time
import requests
from typing import Dict, Any

# 最新鉴权配置（与 test_beijing_gnss2.py 一致）
APP_KEY = 'uqwfdkL65O9w1CHNpf5K09qAmGP8GsAK'
APP_SECRET_RAW = 'KytHPzUKZs6YXeFEDGT4tCNWVUFxMkAA'
AUTH_KEY_HEX = '01234567890123456789012345678901'
APP_SECRET = APP_SECRET_RAW.encode('ascii')
AUTH_KEY = AUTH_KEY_HEX.encode('ascii')
DEFAULT_CHIP_ID = 0x010203040507
DEFAULT_K_VER = 0
APPKEY = APP_KEY
CHIP_ID = DEFAULT_CHIP_ID
KVER = DEFAULT_K_VER

# API 端点
API_BASE_URL = "http://api.navease.kisilicon.com/v1/credential"
# GNSS 单系统配置（不包含组合）
GNSS_SYSTEMS = {
    'gps': {'name': 'GPS', 'filename': 'ntrip_eph_gps.dat'},
    'bds': {'name': 'BDS', 'filename': 'ntrip_eph_bds.dat'},
    'galileo': {'name': 'Galileo', 'filename': 'ntrip_eph_galileo.dat'},
    'glonass': {'name': 'GLONASS', 'filename': 'ntrip_eph_glonass.dat'},
    'qzss': {'name': 'QZSS', 'filename': 'ntrip_eph_qzss.dat'}
}

# 测试位置（北京）
TEST_LOCATION = {
    'latitude': 39.9,
    'longitude': 116.4,
    'name': '北京'
}


def pad_to_length(data: bytes, length: int) -> bytes:
    if len(data) >= length:
        return data[:length]
    return data + b' ' * (length - len(data))


def base64url_from_bytes(data: bytes) -> str:
    b64 = base64.b64encode(data).decode('ascii')
    return b64.rstrip('=').replace('+', '-').replace('/', '_')


def generate_sdk_cred(chip_id: int, k_ver: int, auth_key: bytes, req_nonce: int = None) -> bytes:
    if req_nonce is None:
        req_nonce = int(time.time() * 1000000) & 0xFFFFFFFFFFFFFFFF
    body = bytearray(35)
    body[0:6] = chip_id.to_bytes(6, byteorder='big')
    body[6] = k_ver
    struct.pack_into('>Q', body, 7, req_nonce)
    data_to_sign = bytearray(2 + len(body))
    data_to_sign[0], data_to_sign[1] = 0x01, 0x01
    data_to_sign[2:] = body
    mac_16 = hmac.new(auth_key, bytes(data_to_sign), hashlib.sha256).digest()[:16]
    cred = bytearray(53)
    cred[0:37], cred[37:53] = data_to_sign, mac_16
    return bytes(cred)


def generate_sdk_cred_base64(chip_id: int, k_ver: int, auth_key: bytes, req_nonce: int = None) -> str:
    return base64url_from_bytes(generate_sdk_cred(chip_id, k_ver, auth_key, req_nonce))


def generate_ak_sdk_cred(app_key: str, chip_id: int, k_ver: int,
                         app_secret: bytes, auth_key: bytes, req_nonce: int = None) -> str:
    sdk_cred_b64 = generate_sdk_cred_base64(chip_id, k_ver, auth_key, req_nonce)
    body = pad_to_length(app_key.encode('ascii'), 32) + sdk_cred_b64.encode('ascii')
    data_to_sign = bytearray(2 + len(body))
    data_to_sign[0], data_to_sign[1] = 0x01, 0x03
    data_to_sign[2:] = body
    mac_16 = hmac.new(app_secret, bytes(data_to_sign), hashlib.sha256).digest()[:16]
    cred = bytearray(121)
    cred[0], cred[1] = 0x01, 0x03
    cred[2:105], cred[105:121] = body, mac_16
    return base64url_from_bytes(bytes(cred))


def generate_credential(req_nonce: int = None) -> str:
    return generate_ak_sdk_cred(
        app_key=APP_KEY, chip_id=DEFAULT_CHIP_ID, k_ver=DEFAULT_K_VER,
        app_secret=APP_SECRET, auth_key=AUTH_KEY, req_nonce=req_nonce,
    )


def test_single_system(credential: str, system: str, system_info: Dict[str, str]) -> Dict[str, Any]:
    """测试单个 GNSS 系统（带 loc 字段），使用最新 AK+SDK 鉴权"""
    print(f"\n{'='*60}")
    print(f"测试 {system_info['name']} EPH (带位置信息)")
    print(f"{'='*60}")
    
    credential = generate_credential()
    print(f"生成新凭证 (AK+SDK)")
    print(f"位置: {TEST_LOCATION['name']} (lat={TEST_LOCATION['latitude']}, lon={TEST_LOCATION['longitude']})")
    
    # 构建查询参数（带 loc 字段）
    params = {
        "data": "eph",
        "gnss": system,
        "cred": credential,
        "loc": f"{TEST_LOCATION['latitude']},{TEST_LOCATION['longitude']}"
    }
    
    response = requests.get(API_BASE_URL, params=params)
    
    result = {
        'system': system,
        'name': system_info['name'],
        'status_code': response.status_code,
        'success': False,
        'url': None,
        'error': None,
        'location': TEST_LOCATION
    }
    
    print(f"状态码: {response.status_code}")
    
    try:
        content = response.content
        
        if content.startswith(b'{') or content.startswith(b'['):
            data = response.json()
            result['response_code'] = data.get('code')
            result['message'] = data.get('message')
            
            print(f"响应码: {data.get('code')}")
            print(f"消息: {data.get('message')}")
            
            if data.get("code") == 0 or data.get("code") == 200:
                url = data.get("data", {}).get("url", "")
                result['url'] = url
                print(f"\n✓ URL: {url}")
                
                expected_path = f"/eph/{system}/"
                expected_filename = system_info['filename']
                
                has_location = "location" in url.lower()
                
                if expected_path in url and expected_filename in url:
                    print(f"\n✅ 成功！路径格式正确，包含系统标识！")
                    print(f"   文件名: {expected_filename}")
                    if has_location:
                        print(f"   ✅ 包含位置信息")
                    else:
                        print(f"   ⚠️  未包含位置信息（可能使用默认区域）")
                    result['success'] = True
                elif expected_path in url:
                    print(f"\n⚠️  路径包含系统目录，但文件名可能不正确")
                    filename = url.split('/')[-1].split('?')[0]
                    print(f"   实际文件名: {filename}")
                    print(f"   预期文件名: {expected_filename}")
                    result['error'] = f"文件名不匹配: {filename}"
                else:
                    print(f"\n❌ 路径格式错误！")
                    print(f"   实际路径: {url}")
                    print(f"   预期格式: navease/eph/{system}/{{timestamp}}/{expected_filename}")
                    result['error'] = "路径格式错误"
            else:
                print(f"\n❌ 请求失败")
                print(f"   详情: {data.get('detail', 'N/A')}")
                result['error'] = data.get('detail', 'Unknown error')
        else:
            text_content = content.decode('utf-8', errors='ignore').strip()
            print(f"响应内容类型: 二进制数据 ({len(content)} 字节)")
            
            if '[DATA_NOT_READY]' in text_content or 'error' in text_content.lower():
                print(f"\n❌ 服务端错误")
                print(f"   内容: {text_content[:200]}")
                result['error'] = text_content[:100]
            else:
                url_start = text_content.find('http')
                if url_start >= 0:
                    url = text_content[url_start:].split()[0] if ' ' in text_content[url_start:] else text_content[url_start:]
                    url = url.strip()
                    result['url'] = url
                    print(f"\n✓ URL: {url}")
                    
                    bundle_system_map = {
                        'gps': 'G',
                        'bds': 'C',
                        'galileo': 'E',
                        'glonass': 'R',
                        'qzss': 'J',
                        'sbas': 'S'
                    }
                    
                    expected_system_code = bundle_system_map.get(system, system[0].upper())
                    expected_path = f"/bundle/v1/{expected_system_code}/"
                    has_location = "location" in url.lower()
                    has_bundle = "bundle.bin" in url
                    
                    if expected_path in url and has_bundle:
                        print(f"\n✅ 成功！Bundle路径格式正确！")
                        print(f"   系统代码: {expected_system_code} ({system})")
                        print(f"   文件类型: bundle.bin")
                        if has_location:
                            print(f"   ✅ 包含位置信息")
                        else:
                            print(f"   ⚠️  未包含位置信息（可能使用默认区域）")
                        result['success'] = True
                    elif '/bundle/' in url:
                        print(f"\n⚠️  Bundle路径存在，但系统代码可能不正确")
                        path_parts = url.split('/')
                        system_code = None
                        for i, part in enumerate(path_parts):
                            if part == 'v1' and i + 1 < len(path_parts):
                                system_code = path_parts[i + 1]
                                break
                        print(f"   实际系统代码: {system_code}")
                        print(f"   预期系统代码: {expected_system_code}")
                        result['error'] = f"系统代码不匹配: {system_code}"
                    else:
                        print(f"\n❌ 路径格式错误！")
                        print(f"   实际路径: {url}")
                        print(f"   预期格式: /bundle/v1/{expected_system_code}/.../bundle.bin")
                        result['error'] = "路径格式错误"
                else:
                    print(f"\n❌ 无法解析响应内容")
                    print(f"   前100字节: {content[:100].hex()}")
                    result['error'] = "无法解析响应"
    except Exception as e:
        print(f"\n❌ 异常: {str(e)}")
        result['error'] = str(e)
    
    return result


def print_summary(results: list):
    """打印测试总结"""
    print(f"\n{'='*60}")
    print("测试总结")
    print(f"{'='*60}\n")
    
    total = len(results)
    success = sum(1 for r in results if r['success'])
    failed = total - success
    
    print(f"总测试数: {total}")
    print(f"成功: {success}")
    print(f"失败: {failed}")
    print(f"成功率: {success/total*100:.1f}%\n")
    
    # 详细结果
    print("详细结果:")
    print("-" * 60)
    for r in results:
        status = "✅ 成功" if r['success'] else "❌ 失败"
        print(f"{r['name']:20s} {status}")
        if not r['success'] and r['error']:
            print(f"{'':20s} 错误: {r['error']}")
    
    print("-" * 60)


def main():
    print("="*60)
    print("测试所有单 GNSS 系统的 EPH 数据（带位置信息）")
    print("="*60)
    print(f"测试位置: {TEST_LOCATION['name']} (lat={TEST_LOCATION['latitude']}, lon={TEST_LOCATION['longitude']})")
    print("="*60)
    
    # 使用最新鉴权（不依赖数据库）
    credential = generate_credential()
    print(f"\n✅ 凭证已生成 (AK+SDK, APP_KEY={APP_KEY[:16]}...)")
    
    # 测试所有单系统 EPH（带位置信息）
    print("\n3. 测试所有单系统 EPH（带位置信息）...")
    results = []
    for system, info in GNSS_SYSTEMS.items():
        result = test_single_system(credential, system, info)
        results.append(result)
        time.sleep(0.5)  # 避免请求过快
    
    # 4. 打印总结
    print_summary(results)


if __name__ == '__main__':
    main()
