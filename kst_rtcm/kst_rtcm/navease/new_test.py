#!/usr/bin/env python3
"""测试单 GNSS 系统的 EPH/EPO 数据（含组合），查询时带 loc。当前为 EPO；单系统 + 组合 BDS+Galileo、GLONASS+QZSS。
回归测试：使用最新部署的鉴权方式（AK+SDK auth_method=0x03）及最新 APP_KEY，不再依赖数据库。"""

import hmac
import hashlib
import base64
import struct
import sys
import time
import os
import requests
from datetime import datetime, timezone
from typing import Dict, Any

# 最新鉴权配置（与 test_beijing_gnss2.py 一致，不依赖数据库）
APP_KEY = 'uqwfdkL65O9w1CHNpf5K09qAmGP8GsAK'
APP_SECRET_RAW = 'KytHPzUKZs6YXeFEDGT4tCNWVUFxMkAA'  # 32位ASCII明文appsecret
AUTH_KEY_HEX = '01234567890123456789012345678901'  # 32字节authkey
APP_SECRET = APP_SECRET_RAW.encode('ascii')
AUTH_KEY = AUTH_KEY_HEX.encode('ascii')
DEFAULT_CHIP_ID = 0x010203040507  # 6字节chipId
DEFAULT_K_VER = 0

# 兼容旧变量名
APPKEY = APP_KEY
COMBO_GPS_BDS_APPKEY = APP_KEY  # 组合测试使用同一 APP_KEY
KVER = DEFAULT_K_VER
CHIP_ID = DEFAULT_CHIP_ID

# API 端点
API_BASE_URL = "http://api.navease.kisilicon.com/v1/credential"
# 为 True 时在请求中要求服务端返回 JSON（需服务端支持）
REQUEST_JSON_RESPONSE = False
# 当前测试数据类型：eph 或 epo（脚本同时支持两者，仅改此处即可切换）
# 注意：服务端 EPO 可能仅支持部分系统（如 GPS、BDS），Galileo/GLONASS/QZSS 请求 EPO 可能返回 DATA_NOT_READY；
# 若 EPO 报错，可先改为 data=eph 验证链路，或确认当前 APPKEY 已开通 EPO 配额。
DATA_TYPE = "epo"
# GNSS 单系统配置（filename 仅作标识，URL 校验按 DATA_TYPE 动态生成 ntrip_{epo|eph}_{system}.dat）
GNSS_SYSTEMS = {
    'gps': {'name': 'GPS', 'filename': 'ntrip_eph_gps.dat'},
    'bds': {'name': 'BDS', 'filename': 'ntrip_eph_bds.dat'},
    'galileo': {'name': 'Galileo', 'filename': 'ntrip_eph_galileo.dat'},
    'glonass': {'name': 'GLONASS', 'filename': 'ntrip_eph_glonass.dat'},
    'qzss': {'name': 'QZSS', 'filename': 'ntrip_eph_qzss.dat'}
}

# 组合系统配置（EPO 组合测试）
# gnss 传参格式为逗号分隔，如 "bds,galileo"
GNSS_COMBINATIONS = [
    {'key': 'bds_galileo', 'name': 'BDS+Galileo', 'gnss': ['bds', 'galileo']},
    {'key': 'glonass_qzss', 'name': 'GLONASS+QZSS', 'gnss': ['glonass', 'qzss']},
]

# 测试位置（北京）
TEST_LOCATION = {
    'latitude': 39.9,
    'longitude': 116.4,
    'name': '北京'
}

# KSR-0xA00 响应头长度（KSRTCM 外层）
# KSRTCM 外层结构: header(1) + length(2) + msgID_h(1) + msgID_l(1) + KSMsgID(1) + packet_info(1) + payload(N) + crc(3)
#
# KSR-0xA00 payload 头部结构（15字节）:
#   +------------+------------+------------+------------+
#   | data_info  |    code    | payload_   |  ttl_sec   |
#   |   (2B)     |   (2B)     |   type(1B) |   (2B)     |
#   +------------+------------+------------+------------+
#   |              utc_time_ms (8B)                   |
#   +-----------------------------------------------+
#
# 字段说明:
#   - data_info:     2B, 预留字段，所有 navease KSR 都使用该 2 字节
#   - code:          2B, 0=成功, 非0=错误码
#   - payload_type:  1B, 0=下载链接(URL), 1=直接数据
#   - ttl_sec:       2B, ticket 有效期(秒)，默认 600s 与 CDN 配置一致
#   - utc_time_ms:   8B, 当前 Unix 时间戳(毫秒)
#
# data 部分:
#   - payload_type=0 (URL型): url_len(4B) + download_url(N 字节 ASCII)
#   - payload_type=1 (直接数据): data_len(4B) + data_bytes(N 字节)
#
# 头部总长度 = 2 + 2 + 1 + 2 + 8 = 15 字节
KSR_PAYLOAD_HEADER_LEN = 15

# KSRTCM 外层头部长度（从 preamble 到 payload 开始）
# = header(1B) + length(2B) + msgID_h(1B) + msgID_l(1B) + KSMsgID(1B) + packet_info(1B) = 7B
KSRTCM_HEADER_LEN = 7

# KSRTCM_HEADER_LEN 的别名，保持向后兼容
KSR_HEADER_LEN = KSRTCM_HEADER_LEN


def print_request_params(params: dict, api_url: str = None, title: str = "完整请求参数"):
    """
    打印完整请求参数，方便调试和日志记录。

    Args:
        params: 请求参数字典，包含 data, gnss, loc, cred 等字段
        api_url: API 基础 URL（可选，默认使用 API_BASE_URL）
        title: 打印的标题（默认 "完整请求参数"）
    """
    import urllib.parse
    if api_url is None:
        api_url = API_BASE_URL
    full_url = f"{api_url}?{urllib.parse.urlencode(params, safe='')}"

    print("\n" + "-" * 60)
    print(f"【{title}】")
    print("-" * 60)
    print(f"请求方法: GET")
    print(f"请求 URL: {full_url}")
    print(f"\n参数详情:")
    # 安全打印参数，cred 可能很长
    for key in ['data', 'gnss', 'loc', 'format']:
        if key in params:
            print(f"  ├─ {key:8s} = {params[key]}")
    if 'cred' in params:
        cred = params['cred']
        if len(cred) > 40:
            print(f"  └─ {'cred':8s} = {cred[:40]}... (长度: {len(cred)})")
        else:
            print(f"  └─ {'cred':8s} = {cred}")
    print("-" * 60)


def parse_ksr_a00_response(content: bytes) -> Dict[str, Any]:
    """
    解析 KSR-0xA00 协议响应（KSRTCM 格式）。

    KSRTCM 外层结构:
      +--------+--------+--------+--------+--------+--------+----------+--------+
      | header | length | msgID_h| msgID_l| KSMsgID|pkt_info| payload  |  CRC   |
      |  (1B)  |  (2B)  |  (1B)  |  (1B)  |  (1B)  |  (1B)  |   (N)    |  (3B)  |
      +--------+--------+--------+--------+--------+--------+----------+--------+
      0xD3     length值   0xFC    见下表     见下表    分包信息

    msgID_l bit[3:0] (KSMsgType):
      0x0 = 保留
      0x1 = BaseRTCM
      0xA = navease 数据
      0xF = 调试信息

    KSMsgID:
      0x00 = 请求反馈 (KSR-0xA00)
      0x01 = TIME
      0x02 = EPH
      0x03 = EPO
      0x04 = POS

    KSR-0xA00 payload 结构（payload_type=0 下载链接时示例）:
      +------------+------------+------------+------------+------------------------+
      | data_info  |    code    | payload_   |  ttl_sec   |    utc_time_ms        |
      |   (2B)     |   (2B)     |   type(1B) |   (2B)     |        (8B)           |
      +------------+------------+------------+------------+------------------------+
      |      url_len (4B)        |       download_url (N 字节 ASCII)          |
      +-------------------------+---------------------------------------------+

    字段说明:
      - data_info:     2B, 预留字段，所有 navease KSR 都使用该 2 字节
      - code:          2B, 0=成功, 非0=错误码
      - payload_type:  1B, 0=下载链接(URL), 1=直接数据
      - ttl_sec:       2B, ticket 有效期(秒)，默认 600s 与 CDN 配置一致
      - utc_time_ms:   8B, 当前 Unix 时间戳(毫秒)
      - url_len:       4B, 下载链接长度
      - download_url:  N 字节, ASCII 编码的下载 URL

    data 部分 (payload_type 区分):
      - payload_type=0 (URL型): url_len(4B) + download_url(N 字节 ASCII)
      - payload_type=1 (直接数据): data_len(4B) + data_bytes(N 字节)
    """
    if len(content) < KSRTCM_HEADER_LEN + 3:
        return {'valid': False, 'error': f'长度不足，至少需要 {KSRTCM_HEADER_LEN + 3} 字节'}

    # 检查 KSRTCM header
    if content[0] != 0xD3:
        return {'valid': False, 'error': f'无效 header: 0x{content[0]:02x}，预期 0xD3'}

    # 解析 length
    length_h = content[1]
    length_l = content[2]
    total_length = ((length_h & 0x03) << 8) | length_l

    # 检查 msgID_h (固定 0xFC)
    if content[3] != 0xFC:
        return {'valid': False, 'error': f'无效 msgID_h: 0x{content[3]:02x}，预期 0xFC'}

    # 解析 msgID_l
    msg_id_l = content[4]
    ks_msg_type = msg_id_l & 0x0F
    ks_msg_type_fixed = (msg_id_l >> 4) & 0x0F

    # 解析 KSMsgID
    ks_msg_id = content[5]
    ks_msg_id_names = {0: '请求反馈', 1: 'TIME', 2: 'EPH', 3: 'EPO', 4: 'POS'}
    ks_msg_id_name = ks_msg_id_names.get(ks_msg_id, f'未知(0x{ks_msg_id:02x})')

    # packet_info
    packet_info = content[6]
    current_pkt = (packet_info >> 4) & 0x0F
    total_pkts = (packet_info & 0x0F)

    # payload 开始位置
    payload_start = KSRTCM_HEADER_LEN
    # length 是从 msgID_h 开始到 payload 结束的长度（不包括 CRC）
    # 即: msgID_h(1) + msgID_l(1) + KSMsgID(1) + packet_info(1) + payload(N) = 4 + N
    # 所以 payload 长度 = total_length - 4
    payload_length = total_length - 4
    payload_end = payload_start + payload_length

    if len(content) < payload_end + 3:
        return {'valid': False, 'error': f'payload 长度超出范围: 结束位置 {payload_end} > {len(content) - 3}'}

    payload = content[payload_start:payload_end]

    # 解析 KSR-0xA00 payload
    # 格式: data_info(2B) + code(2B) + payload_type(1B) + ttl_sec(2B) + utc_time_ms(8B) = 15B
    if len(payload) < 15:
        return {'valid': False, 'error': f'KSR payload 长度不足 15 字节'}

    try:
        # 解包 KSR-0xA00 payload 头 (15字节):
        #   <H  data_info   2B 无符号短整型 (小端)
        #   <H  code        2B 无符号短整型
        #   <B  payload_type 1B 无符号字节
        #   <H  ttl_sec     2B 无符号短整型
        #   <Q  utc_time_ms 8B 无符号长整型
        data_info, code, payload_type, ttl_sec, utc_time_ms = struct.unpack(
            '<HHBHQ', payload[:15]
        )
    except Exception as e:
        return {'valid': False, 'error': str(e)}

    # 解析 data 部分
    data_str = ""
    data_bytes = b""
    url_len = 0
    data_len = 0

    data_payload = payload[15:]
    if len(data_payload) < 4:
        return {'valid': False, 'error': f'data_payload 长度不足 4 字节（需要 url_len 字段）'}

    if payload_type == 0:
        # URL 型数据: url_len(4B) + download_url(N 字节 ASCII)
        url_len = struct.unpack('<I', data_payload[:4])[0]

        # 严格校验 url_len
        if url_len == 0:
            return {'valid': False, 'error': f'url_len 为 0，不符合协议规范'}
        if url_len > 10 * 1024 * 1024:
            return {'valid': False, 'error': f'url_len={url_len} 超出最大限制 10MB，不符合协议规范'}
        if len(data_payload) < 4 + url_len:
            return {'valid': False, 'error': f'url_len={url_len} 但 data_payload 剩余长度不足，协议解析失败'}

        # 严格按协议解析 URL
        data_str = data_payload[4:4 + url_len].decode('utf-8', errors='replace').strip('\x00').strip()

        # 额外校验：URL 必须以 http:// 或 https:// 开头
        if not data_str.startswith('http://') and not data_str.startswith('https://'):
            return {'valid': False, 'error': f'URL 格式不符合协议规范，预期以 http:// 或 https:// 开头，实际: {data_str[:50]}...'}

    elif payload_type == 1:
        # 直接数据: data_len(4B) + data_bytes(N 字节)
        data_len = struct.unpack('<I', data_payload[:4])[0]

        # 严格校验 data_len
        if data_len == 0:
            return {'valid': False, 'error': f'data_len 为 0，不符合协议规范'}
        if data_len > 50 * 1024 * 1024:
            return {'valid': False, 'error': f'data_len={data_len} 超出最大限制 50MB，不符合协议规范'}
        if len(data_payload) < 4 + data_len:
            return {'valid': False, 'error': f'data_len={data_len} 但 data_payload 剩余长度不足，协议解析失败'}

        # 严格按协议解析数据
        data_bytes = data_payload[4:4 + data_len]
    else:
        return {'valid': False, 'error': f'未知的 payload_type={payload_type}，协议不支持'}

    # 将 utc_time_ms 转为 UTC 时分秒显示（提前定义，供调试打印使用）
    try:
        utc_time_str = datetime.fromtimestamp(utc_time_ms / 1000.0, tz=timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
    except Exception:
        utc_time_str = str(utc_time_ms)

    # 错误码描述
    error_descriptions = {
        0: "成功",
        1001: "数据未就绪",
        1002: "不支持的数据类型",
        1003: "无效参数",
        1004: "内部服务器错误",
        1005: "无可用数据",
        1006: "认证失败",
        1007: "访问拒绝",
        1008: "请求过于频繁",
        1009: "配额已用尽",
        1010: "权限被拒绝",
        1011: "重放攻击",
        1012: "重试超限",
        1013: "设备不存在",
        1014: "设备数量超限",
        5001: "加解密失败",
        5002: "存储访问异常",
        5003: "密钥解析失败",
        5004: "数据初始化失败",
        5005: "服务暂时不可用",
        5021: "Kafka 发送失败",
        5022: "Kafka 消费失败",
    }

    # ==================== 完整协议解析调试信息 ====================
    print("\n" + "=" * 70)
    print("【KSRTCM 外层结构解析】")
    print("=" * 70)
    print(f"  原始字节: {content[:10].hex(' ')} ...")
    print(f"  ├── header      = 0x{content[0]:02x}  (偏移0, 1B)")
    print(f"  ├── length_h    = 0x{content[1]:02x}  (偏移1, 1B)")
    print(f"  ├── length_l    = 0x{content[2]:02x}  (偏移2, 1B)")
    print(f"  ├── total_length= {total_length}     (length_h<<8 | length_l)")
    print(f"  ├── msgID_h     = 0x{content[3]:02x}  (偏移3, 1B)")
    print(f"  ├── msgID_l     = 0x{content[4]:02x}  (偏移4, 1B)")
    print(f"  │   └── ks_msg_type = {ks_msg_type}     (msgID_l & 0x0F)")
    print(f"  │   └── ks_msg_type_fixed = {ks_msg_type_fixed}  (msgID_l >> 4)")
    print(f"  ├── KSMsgID     = 0x{content[5]:02x}  (偏移5, 1B) [{ks_msg_id_name}]")
    print(f"  ├── pkt_info    = 0x{content[6]:02x}  (偏移6, 1B)")
    print(f"  │   └── current_pkt = {current_pkt}")
    print(f"  │   └── total_pkts   = {total_pkts + 1}")
    print(f"  ├── payload_start= {payload_start}")
    print(f"  ├── payload_length= {payload_length}")
    print(f"  └── CRC-24Q      = {content[payload_end:payload_end+3].hex(' ')}  (偏移{payload_end}, 3B)")

    print("\n" + "-" * 70)
    print("【KSR-0xA00 payload 结构解析】")
    print("-" * 70)
    print(f"  payload 原始字节 (前30字节): {payload[:30].hex(' ')} ...")
    print(f"  payload 总长度: {len(payload)} 字节")
    print(f"  ├── data_info   = 0x{data_info:04x}  (偏移0,  2B) [{data_info:016b}]")
    print(f"  ├── code         = {code}             (偏移2,  2B)")
    print(f"  │   └── 状态: {'成功' if code == 0 else error_descriptions.get(code, f'错误码{code}')}")
    print(f"  ├── payload_type= {payload_type}             (偏移4,  1B)")
    print(f"  │   └── 类型: {'下载链接(URL)' if payload_type == 0 else '直接数据' if payload_type == 1 else '未知'}")
    print(f"  ├── ttl_sec     = {ttl_sec}             (偏移5,  2B) [有效期{ttl_sec}秒]")
    print(f"  ├── utc_time_ms = {utc_time_ms}  (偏移7,  8B) [{utc_time_str}]")

    print("\n" + "-" * 70)
    print("【Data 部分解析】")
    print("-" * 70)
    print(f"  data_payload 长度: {len(data_payload)} 字节")
    print(f"  data_payload 原始字节 (前20字节): {data_payload[:20].hex(' ')} ...")

    if payload_type == 0:
        print(f"  ├── url_len     = {url_len}  (偏移0, 4B)")
        print(f"  ├── 实际URL长度 = {len(data_str)}")
        print(f"  └── 长度是否匹配: {'✅ 是' if url_len == len(data_str) else '❌ 否!'}")
        print(f"\n  download_url 内容:")
        print(f"  {data_str}")
    else:
        print(f"  ├── data_len    = {data_len}  (偏移0, 4B)")
        print(f"  ├── 实际数据长度 = {len(data_bytes)}")
        print(f"  └── 长度是否匹配: {'✅ 是' if data_len == len(data_bytes) else '❌ 否!'}")

    print("=" * 70 + "\n")

    return {
        'valid': True,
        # KSRTCM 外层信息
        'ksrtcm': {
            'header': content[0],
            'length': total_length,
            'msg_id_h': content[3],
            'msg_id_l': msg_id_l,
            'ks_msg_type': ks_msg_type,
            'ks_msg_type_fixed': ks_msg_type_fixed,
            'ks_msg_id': ks_msg_id,
            'ks_msg_id_name': ks_msg_id_name,
            'packet_info': packet_info,
            'current_pkt': current_pkt,
            'total_pkts': total_pkts + 1,
        },
        # KSR-0xA00 信息
        'data_info': data_info,
        'code': code,
        'payload_type': payload_type,
        'payload_type_desc': '下载链接' if payload_type == 0 else '直接数据',
        'ttl_sec': ttl_sec,
        'utc_time_ms': utc_time_ms,
        'utc_time_str': utc_time_str,
        'url_len': url_len,
        'data_len': data_len,
        'data': data_str,
        'data_bytes': data_bytes,
        'error_desc': error_descriptions.get(code, '未知错误'),
        'success': (code == 0),
    }


def pad_to_length(data: bytes, length: int) -> bytes:
    """将数据填充或截断到指定长度（用空格填充）"""
    if len(data) >= length:
        return data[:length]
    return data + b' ' * (length - len(data))


def base64url_from_bytes(data: bytes) -> str:
    """URL 安全 base64（无填充），与 test_beijing_gnss2 一致"""
    b64 = base64.b64encode(data).decode('ascii')
    return b64.rstrip('=').replace('+', '-').replace('/', '_')


def generate_sdk_cred(chip_id: int, k_ver: int, auth_key: bytes, req_nonce: int = None) -> bytes:
    """生成 SDK Cred 字节 (53字节)，auth_method=0x01"""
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
    """SDK Cred base64url 字符串 (71 字节)"""
    return base64url_from_bytes(generate_sdk_cred(chip_id, k_ver, auth_key, req_nonce))


def generate_ak_sdk_cred(app_key: str, chip_id: int, k_ver: int,
                         app_secret: bytes, auth_key: bytes, req_nonce: int = None) -> str:
    """生成 AK+SDK Cred (auth_method=0x03)，body: app_key(32)+sdk_cred_b64(71)=103 字节"""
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
    """使用最新配置生成 AK+SDK 凭证（不依赖数据库）"""
    return generate_ak_sdk_cred(
        app_key=APP_KEY,
        chip_id=DEFAULT_CHIP_ID,
        k_ver=DEFAULT_K_VER,
        app_secret=APP_SECRET,
        auth_key=AUTH_KEY,
        req_nonce=req_nonce,
    )


def _check_url_success(result: Dict, url: str, system: str, system_info: Dict, data_type: str = None):
    """根据 URL 格式判断成功与否（支持 NTRIP 路径与 bundle 路径）；路径/文件名随 data_type(eph/epo) 变化"""
    data_type = data_type or DATA_TYPE
    bundle_system_map = {'gps': 'G', 'bds': 'C', 'galileo': 'E', 'glonass': 'R', 'qzss': 'J'}
    expected_system_code = bundle_system_map.get(system, system[0].upper())
    expected_path_ntrip = f"/{data_type}/{system}/"
    expected_filename = f"ntrip_{data_type}_{system}.dat"
    # NTRIP 风格
    if expected_path_ntrip in url and expected_filename in url:
        result['success'] = True
        print(f"\n[OK] 成功！路径格式正确")
    # Bundle 风格：服务端有两种路径
    #   - /bundle/v1/G/.../bundle.bin 或 /R1/bundle/v1/J/...
    #   - /bundle/R1/v1/G/.../bundle.bin（多一段 R1）
    elif "/bundle/" in url and "bundle.bin" in url:
        if f"/{expected_system_code}/" in url:
            result['success'] = True
            print(f"\n[OK] 成功！Bundle 路径格式正确")
        else:
            result['error'] = "Bundle 路径存在但系统代码可能不正确"
    elif expected_path_ntrip in url:
        result['error'] = f"文件名不匹配: {url.split('/')[-1].split('?')[0]}"
    else:
        result['error'] = "路径格式错误"


def _check_url_success_combination(result: Dict, url: str, systems: list, combo_name: str, data_type: str = None):
    """组合系统：URL 中需包含各系统对应的 bundle 代码（C/E/R/J 等）或 NTRIP 组合路径。data_type 用于 NTRIP 路径判断，默认 DATA_TYPE。"""
    data_type = data_type or DATA_TYPE
    bundle_system_map = {'gps': 'G', 'bds': 'C', 'galileo': 'E', 'glonass': 'R', 'qzss': 'J'}
    codes = [bundle_system_map.get(s, s[0].upper()) for s in systems]
    # Bundle 风格：路径中应包含所有系统代码（或组合标识）
    if "/bundle/" in url and "bundle.bin" in url:
        if all(f"/{c}/" in url or c in url for c in codes):
            result['success'] = True
            print(f"\n[OK] 成功！组合 Bundle 路径格式正确")
            return
        # 部分服务端可能用单一路径表示组合，如 /CE/ 表示 BDS+Galileo
        combo_codes = "".join(codes)
        if f"/{combo_codes}/" in url or combo_codes in url:
            result['success'] = True
            print(f"\n[OK] 成功！组合 Bundle 路径格式正确")
            return
        result['error'] = f"Bundle 路径中未包含预期系统代码: {codes}"
        return
    # NTRIP 风格：路径可能为 /epo/ 或 /eph/ 下组合
    combo_key = "_".join(systems)
    if f"/{data_type}/" in url and (combo_key in url or "combo" in url.lower()):
        result['success'] = True
        print(f"\n[OK] 成功！组合 NTRIP 路径格式正确")
        return
    result['error'] = "组合路径格式不符合预期"


def test_single_system(credential: str, system: str, system_info: Dict[str, str],
                      data_type: str = None) -> Dict[str, Any]:
    """测试单个 GNSS 系统（带 loc 字段）。使用最新 AK+SDK 鉴权，data_type 不传时使用全局 DATA_TYPE。"""
    data_type = data_type or DATA_TYPE
    print(f"\n{'='*60}")
    print(f"测试 {system_info['name']} {data_type.upper()} (带位置信息)")
    print(f"{'='*60}")
    
    # 为每个测试生成新凭证（最新鉴权，不依赖 DB）
    credential = generate_credential()
    print(f"生成新凭证 (AK+SDK)")
    print(f"位置: {TEST_LOCATION['name']} (lat={TEST_LOCATION['latitude']}, lon={TEST_LOCATION['longitude']})")
    
    # 构建查询参数（带 loc 字段）
    params = {
        "data": data_type,
        "gnss": system,
        "cred": credential,
        "loc": f"{TEST_LOCATION['latitude']},{TEST_LOCATION['longitude']}"
    }
    if REQUEST_JSON_RESPONSE:
        params["format"] = "json"
    headers = {"Accept": "application/json"} if REQUEST_JSON_RESPONSE else {}
    
    # ========== 打印完整请求参数（方便检查）==========
    print("\n" + "-" * 60)
    print("【完整请求参数】")
    print("-" * 60)
    # 构造完整 URL（显示用，params 会被 requests 自动编码）
    import urllib.parse
    full_url = f"{API_BASE_URL}?{urllib.parse.urlencode(params, safe='')}"
    print(f"请求方法: GET")
    print(f"请求 URL: {full_url}")
    print(f"\n参数详情:")
    print(f"  ├─ data    = {params['data']}")
    print(f"  ├─ gnss    = {params['gnss']}")
    print(f"  ├─ loc     = {params['loc']}")
    print(f"  └─ cred    = {params['cred'][:40]}... (长度: {len(params['cred'])})")
    if REQUEST_JSON_RESPONSE:
        print(f"  └─ format  = json")
    print(f"\n请求头: {headers if headers else '(默认)'}")
    print("-" * 60)
    # ========== 请求参数打印结束 =========
    
    response = requests.get(API_BASE_URL, params=params, headers=headers)
    
    result = {
        'system': system,
        'name': system_info['name'] + f" {data_type.upper()}",
        'status_code': response.status_code,
        'success': False,
        'url': None,
        'error': None,
        'location': TEST_LOCATION
    }
    
    print(f"HTTP 状态码: {response.status_code}")
    
    try:
        content = response.content
        # 非 200 时多为网关/服务错误（如 503），body 可能是 HTML，不要当 KSR 解析
        if response.status_code != 200:
            print(f"[WARN] 服务端返回非 200，当前为 {response.status_code}，不按 KSR 解析")
            try:
                text = content.decode('utf-8', errors='replace').strip()
                if '<title>' in text:
                    result['error'] = text[text.find('<title>')+7:text.find('</title>', 1)] if '</title>' in text else f"{response.status_code} 服务异常"
                else:
                    result['error'] = text[:120] if len(text) > 120 else text or f"HTTP {response.status_code}"
            except Exception:
                result['error'] = f"HTTP {response.status_code}"
            return result
        if content.startswith(b'{') or content.startswith(b'['):
            # JSON 响应
            data = response.json()
            result['response_code'] = data.get('code')
            result['message'] = data.get('message')
            print(f"响应码: {data.get('code')}")
            print(f"消息: {data.get('message')}")
            if data.get("code") == 0 or data.get("code") == 200:
                url = data.get("data", {}).get("url", "")
                result['url'] = url
                print(f"\nURL: {url}")
                _check_url_success(result, url, system, system_info, data_type)
            else:
                print(f"\n[FAIL] 请求失败")
                result['error'] = data.get('detail', 'Unknown error')
        else:
            # 二进制响应：按 KSR-0xA00 解析 18 字节头 + data
            print("响应格式: KSR-0xA00 二进制")
            ksr = parse_ksr_a00_response(content)
            if ksr.get('valid'):
                print(f"  data_info:     {ksr['data_info']}")
                print(f"  code:          {ksr['code']} (0=成功)")
                print(f"  payload_type:  {ksr['payload_type']} ({ksr['payload_type_desc']})")
                print(f"  ttl_sec:       {ksr['ttl_sec']} s")
                print(f"  utc_time:      {ksr['utc_time_str']} (UTC)")
                print(f"  url_len:       {ksr['url_len']}")
                result['response_code'] = ksr['code']
                if ksr['success'] and ksr['payload_type'] == 0 and ksr['data'].startswith('http'):
                    url = ksr['data'].split()[0] if ' ' in ksr['data'] else ksr['data']
                    result['url'] = url
                    print(f"\nURL: {url}")
                    _check_url_success(result, url, system, system_info, data_type)
                elif not ksr['success'] or '[AUTH_FAILED]' in ksr['data'] or '[DATA_NOT_READY]' in ksr['data']:
                    print(f"\n[FAIL] 服务端返回错误 (code={ksr['code']})")
                    result['error'] = ksr['data'][:150]
                else:
                    result['error'] = ksr['data'][:150] if ksr['data'] else f"code={ksr['code']}"
            else:
                # 回退：按正文起始位置解析
                body_start = len(content)
                for needle in (b'http', b'['):
                    idx = content.find(needle)
                    if idx >= 0 and idx < body_start:
                        body_start = idx
                body_str = content[body_start:].decode('utf-8', errors='replace').strip()
                if '[DATA_NOT_READY]' in body_str or '[AUTH_FAILED]' in body_str:
                    print(f"\n[FAIL] 服务端错误或鉴权失败")
                    result['error'] = body_str[:150]
                else:
                    url_start = body_str.find('http')
                    if url_start >= 0:
                        url = body_str[url_start:].split()[0] if ' ' in body_str[url_start:] else body_str[url_start:]
                        result['url'] = url
                        print(f"\nURL: {url}")
                        _check_url_success(result, url, system, system_info, data_type)
                    else:
                        result['error'] = "无法解析响应"
    except Exception as e:
        print(f"\n[FAIL] 异常: {str(e)}")
        result['error'] = str(e)
    
    return result


def test_combination_system(credential: str, combo: Dict[str, Any],
                             data_type: str = None) -> Dict[str, Any]:
    """测试组合 GNSS 系统（带 loc），如 BDS+Galileo、GLONASS+QZSS。使用最新 AK+SDK 鉴权。"""
    data_type = data_type or DATA_TYPE
    combo_name = combo['name']
    systems = combo['gnss']
    gnss_param = ",".join(systems)
    print(f"\n{'='*60}")
    print(f"测试组合 {combo_name} {data_type.upper()} (带位置信息)")
    print(f"{'='*60}")

    credential = generate_credential()
    print(f"生成新凭证 (AK+SDK)")
    print(f"位置: {TEST_LOCATION['name']} (lat={TEST_LOCATION['latitude']}, lon={TEST_LOCATION['longitude']})")

    params = {
        "data": data_type,
        "gnss": gnss_param,
        "cred": credential,
        "loc": f"{TEST_LOCATION['latitude']},{TEST_LOCATION['longitude']}"
    }
    if REQUEST_JSON_RESPONSE:
        params["format"] = "json"
    headers = {"Accept": "application/json"} if REQUEST_JSON_RESPONSE else {}

    # ========== 打印完整请求参数（方便检查）==========
    print("\n" + "-" * 60)
    print("【完整请求参数】")
    print("-" * 60)
    import urllib.parse
    full_url = f"{API_BASE_URL}?{urllib.parse.urlencode(params, safe='')}"
    print(f"请求方法: GET")
    print(f"请求 URL: {full_url}")
    print(f"\n参数详情:")
    print(f"  ├─ data    = {params['data']}")
    print(f"  ├─ gnss    = {params['gnss']}")
    print(f"  ├─ loc     = {params['loc']}")
    print(f"  └─ cred    = {params['cred'][:40]}... (长度: {len(params['cred'])})")
    if REQUEST_JSON_RESPONSE:
        print(f"  └─ format  = json")
    print(f"\n请求头: {headers if headers else '(默认)'}")
    print("-" * 60)
    # ========== 请求参数打印结束 =========

    response = requests.get(API_BASE_URL, params=params, headers=headers)

    result = {
        'system': combo.get('key', gnss_param),
        'name': combo_name + f" {data_type.upper()}",
        'status_code': response.status_code,
        'success': False,
        'url': None,
        'error': None,
        'location': TEST_LOCATION,
        'gnss_param': gnss_param,
        'data_type': data_type,
    }

    print(f"请求 gnss 参数: {gnss_param}")
    print(f"HTTP 状态码: {response.status_code}")

    try:
        content = response.content
        if response.status_code != 200:
            print(f"[WARN] 服务端返回非 200: {response.status_code}")
            try:
                text = content.decode('utf-8', errors='replace').strip()
                result['error'] = text[:200] if len(text) > 200 else text or f"HTTP {response.status_code}"
            except Exception:
                result['error'] = f"HTTP {response.status_code}"
            return result
        if content.startswith(b'{') or content.startswith(b'['):
            data = response.json()
            result['response_code'] = data.get('code')
            result['message'] = data.get('message')
            if data.get("code") == 0 or data.get("code") == 200:
                url = data.get("data", {}).get("url", "")
                result['url'] = url
                print(f"\nURL: {url}")
                _check_url_success_combination(result, url, systems, combo_name, data_type)
            else:
                result['error'] = data.get('detail') or data.get('message') or 'Unknown error'
        else:
            print("响应格式: KSR-0xA00 二进制")
            ksr = parse_ksr_a00_response(content)
            if ksr.get('valid'):
                print(f"  code: {ksr['code']} (0=成功)")
                result['response_code'] = ksr['code']
                if ksr['success'] and ksr['payload_type'] == 0 and ksr['data'].startswith('http'):
                    url = ksr['data'].split()[0] if ' ' in ksr['data'] else ksr['data']
                    result['url'] = url
                    print(f"\nURL: {url}")
                    _check_url_success_combination(result, url, systems, combo_name, data_type)
                elif not ksr['success'] or '[AUTH_FAILED]' in ksr['data'] or '[DATA_NOT_READY]' in ksr['data']:
                    result['error'] = ksr['data'][:150]
                else:
                    result['error'] = ksr['data'][:150] if ksr['data'] else f"code={ksr['code']}"
            else:
                body_start = len(content)
                for needle in (b'http', b'['):
                    idx = content.find(needle)
                    if idx >= 0 and idx < body_start:
                        body_start = idx
                body_str = content[body_start:].decode('utf-8', errors='replace').strip()
                if 'http' in body_str:
                    url_start = body_str.find('http')
                    url = body_str[url_start:].split()[0] if ' ' in body_str[url_start:] else body_str[url_start:]
                    result['url'] = url
                    print(f"\nURL: {url}")
                    _check_url_success_combination(result, url, systems, combo_name, data_type)
                else:
                    result['error'] = body_str[:150] if body_str else "无法解析响应"
    except Exception as e:
        print(f"\n[FAIL] 异常: {e}")
        result['error'] = str(e)

    return result


def test_combined_epo_eph_single_request() -> Dict[str, Any]:
    """一次请求同时获取 EPO+EPH 数据（data=epo,eph），单系统 GPS，位置北京。使用最新 AK+SDK 鉴权。"""
    print(f"\n{'='*60}")
    print("测试 组合 EPO+EPH 单次请求（data=epo,eph，GPS，北京）")
    print(f"{'='*60}")

    cred = generate_credential()
    print(f"生成新凭证 (AK+SDK)")
    print(f"位置: {TEST_LOCATION['name']} (lat={TEST_LOCATION['latitude']}, lon={TEST_LOCATION['longitude']})")

    params = {
        "data": "epo,eph",
        "gnss": "gps",
        "cred": cred,
        "loc": f"{TEST_LOCATION['latitude']},{TEST_LOCATION['longitude']}"
    }
    if REQUEST_JSON_RESPONSE:
        params["format"] = "json"
    headers = {"Accept": "application/json"} if REQUEST_JSON_RESPONSE else {}

    # ========== 打印完整请求参数（方便检查）==========
    print("\n" + "-" * 60)
    print("【完整请求参数】")
    print("-" * 60)
    import urllib.parse
    full_url = f"{API_BASE_URL}?{urllib.parse.urlencode(params, safe='')}"
    print(f"请求方法: GET")
    print(f"请求 URL: {full_url}")
    print(f"\n参数详情:")
    print(f"  ├─ data    = {params['data']}")
    print(f"  ├─ gnss    = {params['gnss']}")
    print(f"  ├─ loc     = {params['loc']}")
    print(f"  └─ cred    = {params['cred'][:40]}... (长度: {len(params['cred'])})")
    if REQUEST_JSON_RESPONSE:
        print(f"  └─ format  = json")
    print(f"\n请求头: {headers if headers else '(默认)'}")
    print("-" * 60)
    # ========== 请求参数打印结束 =========

    response = requests.get(API_BASE_URL, params=params, headers=headers)

    result = {
        "name": "组合 EPO+EPH 单次请求 (GPS)",
        "status_code": response.status_code,
        "success": False,
        "url": None,
        "error": None,
        "location": TEST_LOCATION,
    }

    print(f"请求参数: data=epo,eph, gnss=gps")
    print(f"HTTP 状态码: {response.status_code}")

    try:
        content = response.content
        if response.status_code != 200:
            try:
                result["error"] = content.decode("utf-8", errors="replace")[:200].strip() or f"HTTP {response.status_code}"
            except Exception:
                result["error"] = f"HTTP {response.status_code}"
            return result
        if content.startswith(b"{") or content.startswith(b"["):
            data = response.json()
            code = data.get("code")
            if code == 0 or code == 200:
                url = (data.get("data") or {}).get("url", "")
                result["url"] = url
                result["success"] = bool(url and "http" in url)
                print(f"\nURL: {url}")
                if result["success"]:
                    print("\n[OK] 成功！组合 EPO+EPH 单次请求返回下载链接")
                else:
                    result["error"] = "返回中无有效 URL"
            else:
                result["error"] = data.get("detail") or data.get("message") or f"code={code}"
        else:
            ksr = parse_ksr_a00_response(content)
            if ksr.get("valid"):
                result["response_code"] = ksr["code"]
                if ksr["success"] and ksr.get("payload_type") == 0:
                    data_str = (ksr.get("data") or "").strip()
                    if data_str.startswith("http"):
                        url = data_str.split()[0] if " " in data_str else data_str
                        result["url"] = url
                        result["success"] = True
                        print(f"\nURL: {url}")
                        print("\n[OK] 成功！组合 EPO+EPH 单次请求返回下载链接")
                    else:
                        result["error"] = data_str[:150] if data_str else "无 URL"
                else:
                    result["error"] = (ksr.get("data") or "")[:150] or f"code={ksr.get('code')}"
            else:
                body_str = content[KSR_HEADER_LEN:].decode("utf-8", errors="replace")[:150]
                result["error"] = body_str or "无法解析响应"
    except Exception as e:
        result["error"] = str(e)
        print(f"\n[FAIL] 异常: {e}")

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
        status = "[OK] 成功" if r['success'] else "[FAIL] 失败"
        print(f"{r['name']:20s} {status}")
        if not r['success'] and r['error']:
            print(f"{'':20s} 错误: {r['error']}")
    
    print("-" * 60)


def main():
    print("="*60)
    print(f"测试 {DATA_TYPE.upper()}：单系统 + 组合（BDS+Galileo, GLONASS+QZSS）")
    print("="*60)
    print(f"测试位置: {TEST_LOCATION['name']} (lat={TEST_LOCATION['latitude']}, lon={TEST_LOCATION['longitude']})")
    print(f"鉴权: AK+SDK (auth_method=0x03), APP_KEY={APP_KEY[:16]}...")
    print("="*60)
    
    # 使用最新鉴权，不依赖数据库
    credential = generate_credential()
    print(f"\n[OK] 凭证已生成 (长度 {len(credential)})")
    
    # 测试单系统
    print(f"\n3. 测试单系统 {DATA_TYPE.upper()}（带位置信息）...")
    results = []
    for system, info in GNSS_SYSTEMS.items():
        result = test_single_system(credential, system, info, data_type=DATA_TYPE)
        results.append(result)
        time.sleep(0.5)

    # 4. 测试组合系统（BDS+Galileo, GLONASS+QZSS）
    print(f"\n4. 测试组合系统 {DATA_TYPE.upper()}（带位置信息）...")
    for combo in GNSS_COMBINATIONS:
        result = test_combination_system(credential, combo, data_type=DATA_TYPE)
        results.append(result)
        time.sleep(0.5)

    # 5. 组合 EPO+EPH 单次请求（data=epo,eph，北京 GPS），使用最新 APP_KEY
    print(f"\n5. 组合 EPO+EPH 单次请求（data=epo,eph，北京）...")
    result = test_combined_epo_eph_single_request()
    result['name'] = '组合 EPO+EPH 单次请求 (GPS)'
    results.append(result)
    time.sleep(0.5)

    # 6. 单系统 GPS：分别获取 EPO 与 EPH 数据（两次请求），使用最新 APP_KEY
    print(f"\n6. GPS EPO/EPH 单系统（位置: 北京）...")
    for dt in ('epo', 'eph'):
        result = test_single_system(credential, 'gps', GNSS_SYSTEMS['gps'], data_type=dt)
        result['name'] = f"GPS {dt.upper()} (单系统)"
        results.append(result)
        time.sleep(0.5)

    # 7. 打印总结（单系统 + 组合系统 + 组合 EPO+EPH 单次请求 + 新 Key）
    print_summary(results)


def _parse_combo_loop_count():
    """解析 --combo-loop=N 或 --combo-loop N，返回要执行的次数。"""
    loop_count = 1
    for i, arg in enumerate(sys.argv):
        if arg == '--combo-loop' and i + 1 < len(sys.argv):
            try:
                loop_count = int(sys.argv[i + 1])
            except (ValueError, TypeError):
                loop_count = 1
            break
        if arg.startswith('--combo-loop='):
            part = arg.split('=', 1)[1].strip()
            try:
                loop_count = int(part) if part else 1
            except (ValueError, TypeError):
                loop_count = 1
            break
    return max(1, loop_count)


def _parse_loop_count(flag_name):
    """解析 --epo-loop=N / --epo-loop N 或 --eph-loop=N / --eph-loop N，返回执行次数。"""
    loop_count = 1
    for i, arg in enumerate(sys.argv):
        if arg == flag_name and i + 1 < len(sys.argv):
            try:
                loop_count = int(sys.argv[i + 1])
            except (ValueError, TypeError):
                loop_count = 1
            break
        if arg.startswith(flag_name + '='):
            part = arg.split('=', 1)[1].strip()
            try:
                loop_count = int(part) if part else 1
            except (ValueError, TypeError):
                loop_count = 1
            break
    return max(1, loop_count)


if __name__ == '__main__':
    use_epo_loop = any(a == '--epo-loop' or a.startswith('--epo-loop=') for a in sys.argv)
    use_eph_loop = any(a == '--eph-loop' or a.startswith('--eph-loop=') for a in sys.argv)
    run_combo_only = '--only-combo-epo-eph' in sys.argv or any(
        a == '--combo-loop' or a.startswith('--combo-loop=') for a in sys.argv
    )

    if use_epo_loop:
        # 仅 EPO 请求，使用最新 APP_KEY，可选次数
        loop_count = _parse_loop_count('--epo-loop')
        print(f"仅运行: 单 EPO 请求（data=epo，GPS，北京），共 {loop_count} 次")
        print(f"使用 Key: {APP_KEY[:16]}...")
        last_exit = 0
        for i in range(1, loop_count + 1):
            print(f"\n=== 单 EPO 第 {i}/{loop_count} 次请求 ===")
            result = test_single_system("", "gps", GNSS_SYSTEMS["gps"], data_type="epo")
            status = "[OK] 成功" if result["success"] else "[FAIL] 失败"
            print(f"结果: {status}")
            if result.get("error"):
                print(f"错误: {result['error']}")
            if not result["success"]:
                last_exit = 1
            if i < loop_count:
                time.sleep(0.3)
        print(f"\n=== 完成，共执行 {loop_count} 次 EPO 请求 ===")
        sys.exit(last_exit)

    if use_eph_loop:
        # 仅 EPH 请求，使用最新 APP_KEY，可选次数
        loop_count = _parse_loop_count('--eph-loop')
        print(f"仅运行: 单 EPH 请求（data=eph，GPS，北京），共 {loop_count} 次")
        print(f"使用 Key: {APP_KEY[:16]}...")
        last_exit = 0
        for i in range(1, loop_count + 1):
            print(f"\n=== 单 EPH 第 {i}/{loop_count} 次请求 ===")
            result = test_single_system("", "gps", GNSS_SYSTEMS["gps"], data_type="eph")
            status = "[OK] 成功" if result["success"] else "[FAIL] 失败"
            print(f"结果: {status}")
            if result.get("error"):
                print(f"错误: {result['error']}")
            if not result["success"]:
                last_exit = 1
            if i < loop_count:
                time.sleep(0.3)
        print(f"\n=== 完成，共执行 {loop_count} 次 EPH 请求 ===")
        sys.exit(last_exit)

    if run_combo_only:
        # 仅运行「组合 EPO+EPH 单次请求」测试，使用最新 APP_KEY
        # --combo-loop=N 或 --combo-loop N：连续运行 N 次（默认 1 次）
        loop_count = _parse_combo_loop_count()
        print(f"仅运行: 组合 EPO+EPH 单次请求（data=epo,eph，GPS，北京），共 {loop_count} 次")
        print(f"使用 Key: {APP_KEY[:16]}...")
        last_exit = 0
        for i in range(1, loop_count + 1):
            print(f"\n=== 组合 EPO+EPH 第 {i}/{loop_count} 次请求 ===")
            result = test_combined_epo_eph_single_request()
            status = "[OK] 成功" if result['success'] else "[FAIL] 失败"
            print(f"结果: {status}")
            if result.get('error'):
                print(f"错误: {result['error']}")
            if result.get('url'):
                print(f"URL: {result['url']}")
            if not result['success']:
                last_exit = 1
            if i < loop_count:
                time.sleep(0.3)
        print(f"\n=== 完成，共执行 {loop_count} 次 ===")
        sys.exit(last_exit)
    main()


# =============================================================================
# 完整数据获取和解析：KSR-0xA00 → URL → 下载 → 解析 → 卫星数量和ID
# =============================================================================

import json
import io
from typing import Optional, Dict, Any, Tuple, List


def _get_kst_rtcm_root():
    """获取 kst_rtcm 包根目录，并确保在 sys.path 中。"""
    # 项目结构: d:\navease - 副本\kst_rtcm\kst_rtcm\navease\ (脚本所在)
    # kst_rtcm 包: d:\navease - 副本\kst_rtcm\kst_rtcm\ (包根)
    script_dir = os.path.dirname(os.path.abspath(__file__))
    # navease -> kst_rtcm -> 父目录 (kst_rtcm 父目录)
    project_root = os.path.dirname(script_dir)  # kst_rtcm
    parent_of_project = os.path.dirname(project_root)  # kst_rtcm 父目录
    
    for p in (parent_of_project, project_root):
        if p not in sys.path:
            sys.path.insert(0, p)
    
    return project_root


def determine_data_type_from_url(url: str, requested_type: str = None) -> str:
    """
    根据 URL 判断数据类型是 EPO 还是 EPH。

    URL 格式示例：
    - 旧格式: /eph/gps/... 或 /epo/...
    - 新格式: /data/000099xxx.bin (EPH) 或 /data/000102xxx.bin (EPO)
      其中前缀规则：
      - 000099 = GPS EPH
      - 000102 = GPS EPO
      - 000118 = BDS EPO
      - 000170 = Galileo EPO
      - 000197 = GLONASS EPO
      - 000110 = QZSS EPO
      - 000212 = BDS+Galileo 组合
      - 000213 = GLONASS+QZSS 组合
      - 000214 = GPS 组合 EPO+EPH

    Returns:
        'eph' 或 'epo' 或 'combo' (组合EPO+EPH)
    """
    if not url:
        return 'unknown'

    url_lower = url.lower()

    # 组合数据类型判断（优先）
    if '/bundle/' in url_lower and 'bundle.bin' in url_lower:
        return 'combo'

    # 如果 URL 中包含 000214，则是组合数据
    if '000214' in url:
        return 'combo'

    # EPO/EPH 单系统判断
    if '/epo/' in url_lower:
        return 'epo'
    if '/eph/' in url_lower:
        return 'eph'

    # 新格式 URL: /data/0000XXxxx.bin
    # 根据前缀判断
    if '/data/' in url_lower:
        # 提取前缀 (000099, 000102 等)
        import re
        match = re.search(r'/data/(000\d+)', url)
        if match:
            prefix = match.group(1)
            # 000099 = GPS EPH
            if prefix == '000099':
                return 'eph'
            # 其他 0001xx 通常是 EPO
            elif prefix.startswith('0001'):
                return 'epo'

    # 如果提供了请求类型，优先使用
    if requested_type:
        if requested_type.lower() in ('eph', 'epo', 'combo'):
            return requested_type.lower()

    return 'unknown'


def download_data(url: str, timeout: int = 60) -> Tuple[bool, bytes, str]:
    """
    从 URL 下载数据。
    
    Returns:
        (success, data_bytes, error_message)
    """
    try:
        response = requests.get(url, timeout=timeout)
        if response.status_code == 200:
            return True, response.content, ""
        else:
            return False, b"", f"HTTP {response.status_code}"
    except requests.exceptions.Timeout:
        return False, b"", "下载超时"
    except requests.exceptions.RequestException as e:
        return False, b"", f"下载失败: {str(e)}"


def parse_eph_rtcm_data(data: bytes) -> Dict[str, Any]:
    """
    解析 EPH (RTCM) 数据，获取卫星数量和 ID。

    使用 RTCM3Parser 解析 RTCM3 数据。

    Returns:
        {
            'success': bool,
            'satellite_count': int,
            'satellite_ids': List[str],  # 如 ['G01', 'G02', ...]
            'satellite_by_system': {'GPS': [...], 'BDS': [...]},
            'total_messages': int,
            'ephemeris_count': int,
            'error': str or None
        }
    """
    result = {
        'success': False,
        'satellite_count': 0,
        'satellite_ids': [],
        'satellite_by_system': {},
        'total_messages': 0,
        'ephemeris_count': 0,
        'error': None
    }

    try:
        # 确保路径正确
        _get_kst_rtcm_root()

        from rtcm_checker import RTCM3Parser

        parser = RTCM3Parser()
        parser.debug = False

        # 逐帧解析 RTCM3 数据
        pos = 0
        satellite_by_sys = {}
        msg_count = 0

        while pos < len(data) - 6:
            if data[pos] != 0xD3:
                pos += 1
                continue

            # 解析 RTCM3 header
            length_h = data[pos + 1]
            length_l = data[pos + 2]
            length = ((length_h & 0x03) << 8) | length_l

            frame_size = 3 + length + 3  # preamble + length + data + crc
            if pos + frame_size > len(data):
                break

            # 提取完整消息
            msg_data = data[pos:pos + frame_size]

            # 使用 parser 解析
            msg_id, error = parser.parse_rtcm_message(msg_data)

            if msg_id is not None:
                msg_count += 1

                # 从 eph_data 获取卫星信息
                if parser.eph_data:
                    last_eph = parser.eph_data[-1]
                    prn = last_eph.get('prn', '')
                    if prn:
                        # 解析系统标识 (G, C, E, R, J)
                        sys_char = prn[0] if prn else '?'
                        sys_names = {'G': 'GPS', 'R': 'GLONASS', 'C': 'BDS', 'E': 'Galileo', 'J': 'QZSS'}
                        sys_name = sys_names.get(sys_char, sys_char)

                        if sys_name not in satellite_by_sys:
                            satellite_by_sys[sys_name] = []
                        if prn not in satellite_by_sys[sys_name]:
                            satellite_by_sys[sys_name].append(prn)

            pos += frame_size

        # 整理结果
        all_sats = []
        for sys_name in sorted(satellite_by_sys.keys()):
            for prn in sorted(satellite_by_sys[sys_name]):
                all_sats.append(prn)

        result['success'] = True
        result['satellite_count'] = len(all_sats)
        result['satellite_ids'] = all_sats
        result['satellite_by_system'] = satellite_by_sys
        result['total_messages'] = msg_count
        result['ephemeris_count'] = len(parser.eph_data)

    except ImportError as e:
        result['error'] = f"无法导入 RTCM3Parser: {str(e)}"
    except Exception as e:
        result['error'] = f"解析失败: {str(e)}"

    return result


def parse_epo_ksrtcm_data(data: bytes) -> Dict[str, Any]:
    """
    解析 EPO (KSRTCM 4047) 数据，获取卫星数量和 ID。
    
    EPO 数据为 KSRTCM 格式，使用自定义解码器解析 4047 帧。
    
    Returns:
        {
            'success': bool,
            'satellite_count': int,
            'satellite_ids': List[str],  # 如 ['G01', 'G02', ...]
            'satellite_by_system': {'GPS': [...], 'BDS': [...]},
            'total_frames': int,
            'satellite_streams': int,
            'error': str or None
        }
    """
    result = {
        'success': False,
        'satellite_count': 0,
        'satellite_ids': [],
        'satellite_by_system': {},
        'total_frames': 0,
        'satellite_streams': 0,
        'error': None
    }
    
    try:
        # 尝试使用 epo_验证 目录下的解码器
        import sys as _sys
        script_dir = os.path.dirname(os.path.abspath(__file__))
        epo_verify_dir = os.path.join(script_dir, 'epo_验证', 'core')
        
        if epo_verify_dir not in _sys.path:
            _sys.path.insert(0, epo_verify_dir)
        
        from ksrtcm_decoder import parse_ksrtcm_frames, reassemble_satellite_streams
        
        # 解析 KSRTCM 帧
        frames = parse_ksrtcm_frames(data)
        result['total_frames'] = len(frames)
        
        if len(frames) == 0:
            result['error'] = "未找到有效的 KSRTCM 4047 帧"
            return result
        
        # 重组卫星流
        satellite_streams = reassemble_satellite_streams(frames, skip_crc_error=True)
        result['satellite_streams'] = len(satellite_streams)
        
        # 解析每颗卫星的 ID
        satellite_by_sys = {}
        satellite_ids = []
        
        for data_info, sat_bits in satellite_streams:
            # 从 sat_bits 提取卫星 ID
            # EPO chunk 格式：第一个字节是 Galileo PRN (1-36)
            # 其他系统可能需要根据范围推断
            if len(sat_bits) > 0:
                sat_id_byte = sat_bits[0]

                # 根据卫星 ID 范围确定系统和 PRN
                # Galileo: 1-36, GPS: 1-32, BDS: 1-63, GLONASS: 1-24, QZSS: 1-10
                if 1 <= sat_id_byte <= 10:
                    # 可能是 Galileo (1-10), QZSS (1-10)
                    # Galileo 优先（因为请求的是 Galileo）
                    sys_char = 'E'
                    prn = sat_id_byte
                elif 11 <= sat_id_byte <= 36:
                    # Galileo E11-E36
                    sys_char = 'E'
                    prn = sat_id_byte
                elif 37 <= sat_id_byte <= 63:
                    # 可能是 GPS (1-32 扩展), BDS (1-63)
                    # 如果是 GPS，应该是 G37 以上的编号
                    # 但 GPS 通常是 1-32，所以这里当作 GPS
                    sys_char = 'G'
                    prn = sat_id_byte
                elif 64 <= sat_id_byte <= 100:
                    # GLONASS 频点号
                    sys_char = 'R'
                    prn = sat_id_byte - 64 + 1  # R01-R37
                elif 101 <= sat_id_byte <= 200:
                    # BDS
                    sys_char = 'C'
                    prn = sat_id_byte - 100  # C01-C100
                else:
                    sys_char = 'G'
                    prn = sat_id_byte

                prn_str = f"{sys_char}{prn:02d}"

                if sys_char not in satellite_by_sys:
                    satellite_by_sys[sys_char] = []
                if prn_str not in satellite_by_sys[sys_char]:
                    satellite_by_sys[sys_char].append(prn_str)
        
        # 整理所有卫星 ID
        all_sats = []
        for sys_char in sorted(satellite_by_sys.keys()):
            for prn in sorted(satellite_by_sys[sys_char]):
                # prn 已经是完整格式如 "E02"，不需要再加 sys_char
                all_sats.append(prn)
        
        result['success'] = True
        result['satellite_count'] = len(all_sats)
        result['satellite_ids'] = all_sats
        # 转换单字符为完整系统名
        sys_names = {'G': 'GPS', 'R': 'GLONASS', 'C': 'BDS', 'E': 'Galileo', 'J': 'QZSS'}
        result['satellite_by_system'] = {
            sys_names.get(k, k): v for k, v in satellite_by_sys.items()
        }
        
    except ImportError as e:
        # 尝试备选方案：直接解析 EE_decoded 格式
        result = _parse_epo_rinex_like_data(data)
    except Exception as e:
        result['error'] = f"KSRTCM 解析失败: {str(e)}"
        # 尝试备选方案
        alt_result = _parse_epo_rinex_like_data(data)
        if alt_result['success']:
            return alt_result
    
    return result


def _parse_epo_rinex_like_data(data: bytes) -> Dict[str, Any]:
    """
    备选方案：解析 EPO 数据（可能是 RINEX 格式的 EE_decoded.txt）。
    
    Returns:
        {
            'success': bool,
            'satellite_count': int,
            'satellite_ids': List[str],
            'satellite_by_system': dict,
            'error': str or None
        }
    """
    result = {
        'success': False,
        'satellite_count': 0,
        'satellite_ids': [],
        'satellite_by_system': {},
        'error': "无法解析 EPO 数据"
    }
    
    try:
        # 尝试解码为文本
        try:
            text = data.decode('utf-8')
        except:
            text = data.decode('latin-1')
        
        # 解析 RINEX 3.04 格式的星历
        # 格式：G01 2026  3 13  7  0  0 ... (卫星ID在行首)
        import re
        pattern = r'^([GCR EJ])(\d{2})'
        
        satellite_by_sys = {}
        for line in text.split('\n'):
            line = line.strip()
            if not line:
                continue
            match = re.match(pattern, line)
            if match:
                sys_char = match.group(1).strip()
                sat_num = int(match.group(2))
                prn_str = f"{sys_char}{sat_num:02d}"
                
                sys_names = {'G': 'GPS', 'R': 'GLONASS', 'C': 'BDS', 'E': 'Galileo', 'J': 'QZSS'}
                sys_name = sys_names.get(sys_char, sys_char)
                
                if sys_name not in satellite_by_sys:
                    satellite_by_sys[sys_name] = []
                if prn_str not in satellite_by_sys[sys_name]:
                    satellite_by_sys[sys_name].append(prn_str)
        
        # 整理结果
        all_sats = []
        for sys_name in sorted(satellite_by_sys.keys()):
            for prn in sorted(satellite_by_sys[sys_name]):
                all_sats.append(prn)
        
        result['success'] = True
        result['satellite_count'] = len(all_sats)
        result['satellite_ids'] = all_sats
        result['satellite_by_system'] = satellite_by_sys
        result['error'] = None
        
    except Exception as e:
        result['error'] = f"RINEX 解析失败: {str(e)}"
    
    return result


def parse_combo_data(data: bytes) -> Dict[str, Any]:
    """
    解析组合数据（EPO+EPH 混合），返回卫星数量和 ID。
    
    Returns:
        {
            'success': bool,
            'satellite_count': int,
            'satellite_ids': List[str],
            'satellite_by_system': dict,
            'epo_result': dict or None,  # EPO 部分解析结果
            'eph_result': dict or None,  # EPH 部分解析结果
            'error': str or None
        }
    """
    result = {
        'success': False,
        'satellite_count': 0,
        'satellite_ids': [],
        'satellite_by_system': {},
        'epo_result': None,
        'eph_result': None,
        'error': None
    }
    
    # 尝试分别解析 EPO 和 EPH
    # EPO: 4047 KSRTCM 帧
    # EPH: 1019/1020/1042/1044 等 RTCM 消息
    
    try:
        # 解析 EPH 部分
        eph_result = parse_eph_rtcm_data(data)
        if eph_result['success']:
            result['eph_result'] = eph_result
        
        # 解析 EPO 部分
        epo_result = parse_epo_ksrtcm_data(data)
        if epo_result['success']:
            result['epo_result'] = epo_result
        
        # 合并结果
        all_sats = set()
        satellite_by_system = {}
        
        if eph_result['success']:
            for sys_name, sats in eph_result['satellite_by_system'].items():
                if sys_name not in satellite_by_system:
                    satellite_by_system[sys_name] = []
                for sat in sats:
                    if sat not in satellite_by_system[sys_name]:
                        satellite_by_system[sys_name].append(sat)
                        all_sats.add(sat)
        
        if epo_result['success']:
            for sys_name, sats in epo_result['satellite_by_system'].items():
                if sys_name not in satellite_by_system:
                    satellite_by_system[sys_name] = []
                for sat in sats:
                    if sat not in satellite_by_system[sys_name]:
                        satellite_by_system[sys_name].append(sat)
                        all_sats.add(sat)
        
        # 按系统排序
        sorted_sats = []
        for sys_name in sorted(satellite_by_system.keys()):
            for sat in sorted(satellite_by_system[sys_name]):
                sorted_sats.append(sat)
        
        result['success'] = len(all_sats) > 0
        result['satellite_count'] = len(all_sats)
        result['satellite_ids'] = sorted_sats
        result['satellite_by_system'] = satellite_by_system
        
        if not result['success']:
            result['error'] = "未能解析出任何卫星数据"
            
    except Exception as e:
        result['error'] = f"组合解析失败: {str(e)}"
    
    return result


def fetch_and_parse_ksr_data(
    system: str = 'gps',
    data_type: str = 'eph',
    location: tuple = None,
    credential: str = None
) -> Dict[str, Any]:
    """
    完整流程：从 API 获取 KSR-0xA00 响应 → 解析 URL → 下载数据 → 解析卫星数量和 ID。
    
    Args:
        system: GNSS 系统，如 'gps', 'bds', 'galileo' 等
        data_type: 数据类型，'eph' 或 'epo'
        location: (latitude, longitude) 位置坐标，默认使用 TEST_LOCATION
        credential: 可选的凭证，默认自动生成
    
    Returns:
        {
            'success': bool,
            'ksr_result': dict,          # KSR-0xA00 解析结果
            'url': str,                   # 下载 URL
            'data_type': str,             # 数据类型 (eph/epo/combo)
            'download_success': bool,
            'data_size': int,
            'parse_result': dict,         # 卫星解析结果
            'satellite_count': int,
            'satellite_ids': List[str],
            'satellite_by_system': dict,
            'error': str
        }
    """
    result = {
        'success': False,
        'ksr_result': None,
        'url': None,
        'data_type': None,
        'download_success': False,
        'data_size': 0,
        'parse_result': None,
        'satellite_count': 0,
        'satellite_ids': [],
        'satellite_by_system': {},
        'error': None
    }
    
    # 使用提供的凭证或生成新的
    if credential is None:
        credential = generate_credential()
    
    # 使用提供的位置或默认位置
    if location is None:
        location = (TEST_LOCATION['latitude'], TEST_LOCATION['longitude'])
    
    lat, lon = location
    
    # 1. 请求 API 获取 KSR-0xA00 响应
    print(f"\n{'='*60}")
    print(f"请求 {data_type.upper()} 数据 ({system.upper()})")
    print(f"位置: lat={lat}, lon={lon}")
    print(f"{'='*60}")
    
    params = {
        "data": data_type,
        "gnss": system,
        "cred": credential,
        "loc": f"{lat},{lon}"
    }
    if REQUEST_JSON_RESPONSE:
        params["format"] = "json"
    headers = {"Accept": "application/json"} if REQUEST_JSON_RESPONSE else {}
    
    # ========== 打印完整请求参数（方便检查）==========
    print("\n" + "-" * 60)
    print("【完整请求参数】")
    print("-" * 60)
    import urllib.parse
    full_url = f"{API_BASE_URL}?{urllib.parse.urlencode(params, safe='')}"
    print(f"请求方法: GET")
    print(f"请求 URL: {full_url}")
    print(f"\n参数详情:")
    print(f"  ├─ data    = {params['data']}")
    print(f"  ├─ gnss    = {params['gnss']}")
    print(f"  ├─ loc     = {params['loc']}")
    print(f"  └─ cred    = {params['cred'][:40]}... (长度: {len(params['cred'])})")
    if REQUEST_JSON_RESPONSE:
        print(f"  └─ format  = json")
    print(f"\n请求头: {headers if headers else '(默认)'}")
    print("-" * 60)
    # ========== 请求参数打印结束 =========
    
    try:
        response = requests.get(API_BASE_URL, params=params, headers=headers, timeout=30)
        print(f"HTTP 状态码: {response.status_code}")
    except requests.exceptions.RequestException as e:
        result['error'] = f"请求失败: {str(e)}"
        return result
    
    if response.status_code != 200:
        result['error'] = f"HTTP {response.status_code}"
        return result
    
    content = response.content
    
    # 2. 解析 KSR-0xA00 响应
    if content.startswith(b'{') or content.startswith(b'['):
        # JSON 响应
        data = response.json()
        result['ksr_result'] = data
        code = data.get('code')
        if code == 0 or code == 200:
            result['url'] = data.get('data', {}).get('url', '')
        else:
            result['error'] = data.get('message') or data.get('detail') or f"code={code}"
            return result
    else:
        # 二进制 KSR 响应
        ksr = parse_ksr_a00_response(content)
        result['ksr_result'] = ksr
        
        if not ksr.get('valid'):
            result['error'] = ksr.get('error', 'KSR 解析失败')
            return result
        
        if not ksr.get('success'):
            result['error'] = f"KSR code={ksr.get('code')}, {ksr.get('error_desc', '')}"
            return result
        
        # 提取 URL
        url_data = ksr.get('data', '')
        if url_data.startswith('http'):
            result['url'] = url_data.split()[0] if ' ' in url_data else url_data
        else:
            result['error'] = f"无效 URL: {url_data[:100]}"
            return result
    
    # 3. 从 URL 判断数据类型（使用请求的 data_type 作为备选）
    result['data_type'] = determine_data_type_from_url(result['url'], requested_type=data_type)
    print(f"URL: {result['url']}")
    print(f"检测数据类型: {result['data_type']}")
    
    # 4. 下载数据
    print("\n下载数据...")
    download_ok, download_data_bytes, download_err = download_data(result['url'])
    result['download_success'] = download_ok
    result['data_size'] = len(download_data_bytes)
    
    if not download_ok:
        result['error'] = f"下载失败: {download_err}"
        return result
    
    print(f"下载成功: {result['data_size']} 字节")
    
    # 5. 解析数据获取卫星信息
    print("\n解析数据获取卫星信息...")
    
    if result['data_type'] == 'eph':
        parse_result = parse_eph_rtcm_data(download_data_bytes)
    elif result['data_type'] == 'epo':
        parse_result = parse_epo_ksrtcm_data(download_data_bytes)
    elif result['data_type'] == 'combo':
        parse_result = parse_combo_data(download_data_bytes)
    else:
        # 尝试自动检测
        if b'\xd3' in download_data_bytes[:100]:
            # 可能是 RTCM3 或 KSRTCM
            if b'\xfc' in download_data_bytes[:10]:
                parse_result = parse_epo_ksrtcm_data(download_data_bytes)
            else:
                parse_result = parse_eph_rtcm_data(download_data_bytes)
        else:
            parse_result = {'success': False, 'error': '无法识别数据格式'}
    
    result['parse_result'] = parse_result
    
    if parse_result.get('success'):
        result['success'] = True
        result['satellite_count'] = parse_result.get('satellite_count', 0)
        result['satellite_ids'] = parse_result.get('satellite_ids', [])
        result['satellite_by_system'] = parse_result.get('satellite_by_system', {})
    else:
        result['error'] = parse_result.get('error', '解析失败')
    
    return result


def print_satellite_summary(result: Dict[str, Any], title: str = None):
    """打印卫星解析结果摘要。"""
    if title:
        print(f"\n{'='*60}")
        print(title)
        print(f"{'='*60}")
    
    if not result.get('success'):
        print(f"[FAIL] {result.get('error', '未知错误')}")
        return
    
    print(f"\n卫星数量: {result['satellite_count']}")
    print(f"数据类型: {result.get('data_type', 'unknown')}")
    print(f"URL: {result.get('url', 'N/A')[:80]}...")
    
    satellite_by_system = result.get('satellite_by_system', {})
    if satellite_by_system:
        print("\n按系统分布:")
        for sys_name in sorted(satellite_by_system.keys()):
            sats = satellite_by_system[sys_name]
            print(f"  {sys_name:10s}: {len(sats):2d} 颗  {', '.join(sorted(sats)[:10])}"
                  f"{'...' if len(sats) > 10 else ''}")
    
    print("\n卫星列表:")
    print(f"  {', '.join(result.get('satellite_ids', []))}")
    
    # 显示额外信息
    parse_result = result.get('parse_result', {})
    if parse_result.get('total_messages'):
        print(f"\nRTCM 消息数: {parse_result.get('total_messages')}")
    if parse_result.get('ephemeris_count'):
        print(f"星历消息数: {parse_result.get('ephemeris_count')}")
    if parse_result.get('total_frames'):
        print(f"KSRTCM 帧数: {parse_result.get('total_frames')}")
    if parse_result.get('satellite_streams'):
        print(f"卫星数据流数: {parse_result.get('satellite_streams')}")


# =============================================================================
# 命令行入口：测试完整的数据获取和解析流程
# =============================================================================

def _parse_satellite_args():
    """解析 --satellite 参数。"""
    import argparse
    
    ap = argparse.ArgumentParser(
        description="从 KSR-0xA00 获取 EPO/EPH 数据并解析出卫星数量和 ID",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python new_test.py --satellite --system gps --type eph
  python new_test.py --satellite --system bds --type epo
  python new_test.py --satellite --system galileo --type eph --loc 39.9,116.4
  python new_test.py --satellite --system gps --type combo
        """
    )
    ap.add_argument('--satellite', action='store_true',
                   help='运行完整的数据获取和解析流程')
    ap.add_argument('--system', '-s', default='gps',
                   choices=['gps', 'bds', 'galileo', 'glonass', 'qzss'],
                   help='GNSS 系统 (默认: gps)')
    ap.add_argument('--type', '-t', default='eph',
                   choices=['eph', 'epo'],
                   help='数据类型 (默认: eph)')
    ap.add_argument('--loc', '-l', default=None,
                   help='位置坐标，格式: lat,lon (默认: 北京 39.9,116.4)')
    ap.add_argument('--loop', '-n', type=int, default=1,
                   help='循环次数 (默认: 1)')
    
    args = ap.parse_args()
    return args


def test_satellite_parsing():
    """命令行入口：测试卫星数据获取和解析。"""
    args = _parse_satellite_args()
    
    if not args.satellite:
        # 没有 --satellite 参数，输出帮助
        print("使用 --satellite 参数运行完整的数据获取和解析流程")
        print("示例: python new_test.py --satellite --system gps --type eph")
        return
    
    # 解析位置
    location = None
    if args.loc:
        try:
            lat, lon = args.loc.split(',')
            location = (float(lat), float(lon))
        except ValueError:
            print(f"[ERROR] 无效的位置格式: {args.loc}，使用默认位置")
            location = None
    
    print(f"\n{'#'*60}")
    print(f"# 卫星数据获取和解析测试")
    print(f"# 系统: {args.system.upper()}")
    print(f"# 类型: {args.type.upper()}")
    if location:
        print(f"# 位置: lat={location[0]}, lon={location[1]}")
    else:
        print(f"# 位置: lat={TEST_LOCATION['latitude']}, lon={TEST_LOCATION['longitude']} (北京)")
    print(f"# 循环: {args.loop} 次")
    print(f"{'#'*60}")
    
    for i in range(1, args.loop + 1):
        if args.loop > 1:
            print(f"\n{'='*60}")
            print(f"第 {i}/{args.loop} 次请求")
            print(f"{'='*60}")
        
        # 执行完整流程
        result = fetch_and_parse_ksr_data(
            system=args.system,
            data_type=args.type,
            location=location
        )
        
        # 打印结果摘要
        title = f"第 {i} 次结果" if args.loop > 1 else "结果"
        print_satellite_summary(result, title=title)
        
        if i < args.loop:
            time.sleep(0.5)
    
    # 打印最终总结
    print(f"\n{'='*60}")
    print("测试完成")
    print(f"{'='*60}")


if __name__ == '__main__':
    # 优先检查 --satellite 参数
    if '--satellite' in sys.argv:
        test_satellite_parsing()
    else:
        main()