#!/usr/bin/env python3
"""生成 APP 模式的 credential (auth_method=0x02)"""

import pymysql
import hmac
import hashlib
import base64
import struct
import time
import argparse

# 数据库配置
DB_CONFIG = {
    'host': 'kisilicon-2025.rwlb.rds.aliyuncs.com',
    'port': 3306,
    'user': 'kisilicon_cloud_db',
    'password': 'kisilicon@123az',
    'database': 'naveasy',
    'charset': 'utf8mb4'
}


def pad_or_truncate(s: str, length: int) -> bytes:
    """填充或截断字符串到指定长度（空格填充）"""
    b = s.encode('utf-8')
    if len(b) >= length:
        return b[:length]
    else:
        return b + b' ' * (length - len(b))


def pad_with_zero(s: str, length: int) -> bytes:
    """填充或截断字符串到指定长度（0填充）"""
    b = s.encode('utf-8')
    if len(b) >= length:
        return b[:length]
    else:
        return b + b'\x00' * (length - len(b))


def generate_app_credential(app_key: str, device_id: str, nonce: int, app_secret: bytes, use_32byte_device_id: bool = False) -> str:
    """
    生成 APP 模式凭证

    格式: version(1) | auth_method(1) | body | mac(16)

    body 结构 (标准 56 字节):
      - app_key: 32 bytes (空格填充)
      - device_id: 16 bytes (0填充)
      - req_nonce: 8 bytes

    body 结构 (扩展 72 字节):
      - app_key: 32 bytes (空格填充)
      - device_id: 32 bytes (0填充)
      - req_nonce: 8 bytes

    auth_method = 0x02 (APP)
    """
    # 根据参数选择 device_id 长度
    device_id_len = 32 if use_32byte_device_id else 16
    body_len = 32 + device_id_len + 8

    # 构建 body
    body = bytearray(body_len)
    body[0:32] = pad_or_truncate(app_key, 32)
    body[32:32+device_id_len] = pad_with_zero(device_id, device_id_len)
    struct.pack_into('>Q', body, 32 + device_id_len, nonce)

    # 构建签名数据: version | auth_method | body
    sign_data = bytearray(1 + 1 + body_len)
    sign_data[0] = 0x01  # version
    sign_data[1] = 0x02  # auth_method = APP
    sign_data[2:] = body

    # 计算 HMAC-SHA256，取前16字节
    mac_full = hmac.new(app_secret, bytes(sign_data), hashlib.sha256).digest()
    mac_16 = mac_full[:16]

    # 构建完整凭证: version | auth_method | body | mac
    cred = bytearray(1 + 1 + body_len + 16)
    cred[0] = 0x01  # version
    cred[1] = 0x02  # auth_method = APP
    cred[2:2+body_len] = body
    cred[2+body_len:2+body_len+16] = mac_16

    # Base64 URL-safe 编码
    credential_str = base64.urlsafe_b64encode(bytes(cred)).decode('utf-8').rstrip('=')
    return credential_str


def get_app_secret_from_db(app_key: str):
    """从数据库获取 app_secret"""
    conn = pymysql.connect(**DB_CONFIG)
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cursor:
            cursor.execute("SELECT id, app_secret FROM apps WHERE app_key = %s", (app_key,))
            app = cursor.fetchone()

            if not app:
                raise Exception(f"未找到 AppKey: {app_key}")

            app_id = app['id']
            app_secret = base64.b64decode(app['app_secret'])

            return app_id, app_secret
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description='生成 APP 模式的 credential')
    parser.add_argument('--app-key', required=True, help='App Key (例如: AK079f2447a5ad45)')
    parser.add_argument('--device-id', required=True, help='Device ID (例如: device_12345 或 IMEI/MAC)')
    parser.add_argument('--nonce', type=int, help='Nonce (默认: 当前时间戳)')
    parser.add_argument('--use-32byte-device-id', action='store_true', help='使用 32 字节 device_id (默认: 16 字节)')
    parser.add_argument('--local-db', action='store_true', help='使用本地数据库')

    args = parser.parse_args()

    # 如果使用本地数据库，修改配置
    if args.local_db:
        DB_CONFIG['host'] = 'localhost'
        DB_CONFIG['user'] = 'root'
        DB_CONFIG['password'] = 'root'

    # 如果没有指定 nonce，使用当前时间戳
    nonce = args.nonce if args.nonce else int(time.time())

    device_id_len = 32 if args.use_32byte_device_id else 16
    body_len = 32 + device_id_len + 8
    total_len = 1 + 1 + body_len + 16

    print("="*80)
    print("【APP 模式 Credential 生成器】")
    print("="*80)
    print(f"App Key: {args.app_key}")
    print(f"Device ID: {args.device_id}")
    print(f"Nonce: {nonce}")
    print(f"Device ID 长度: {device_id_len} 字节")
    print()

    # 从数据库获取密钥
    print("正在从数据库获取 app_secret...")
    app_id, app_secret = get_app_secret_from_db(args.app_key)
    print(f"✓ App ID: {app_id}")
    print(f"✓ App Secret (base64): {base64.b64encode(app_secret).decode()}")
    print()

    # 生成凭证
    print("正在生成 APP 凭证...")
    credential = generate_app_credential(args.app_key, args.device_id, nonce, app_secret, args.use_32byte_device_id)

    print("="*80)
    print("【生成结果】")
    print("="*80)
    print(f"Credential: {credential}")
    print()
    print("凭证结构:")
    print("  - Version: 0x01")
    print("  - Auth Method: 0x02 (APP)")
    print(f"  - Body Length: {body_len} bytes")
    print("    - App Key: 32 bytes (空格填充)")
    print(f"    - Device ID: {device_id_len} bytes (0填充)")
    print("    - Nonce: 8 bytes")
    print("  - MAC: 16 bytes (HMAC-SHA256 truncated)")
    print(f"  - Total Length: {total_len} bytes")
    print()
    print("使用示例:")
    print(f"  curl -X GET 'http://api.navease.kisilicon.com/v1/credential?cred={credential}&data=eph&gnss=gps&lat=39.9042&lon=116.4074'")
    print("="*80)


if __name__ == '__main__':
    main()
