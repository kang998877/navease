#!/usr/bin/env python3
"""
NavEase AGNSS 验收测试 - 基础库

从 test_beijing_gnss2.py 提取的核心功能，供所有测试用例复用。
包含：凭证生成、KSRTCM协议解析、API请求、下载等功能。
"""

import struct
import time
import hmac
import hashlib
import base64
import os
import sys
import json
import requests
from datetime import datetime, timezone
from pathlib import Path

# ============================================================================
# KSR 错误码定义（与 Java KsrResponseBuilder/NaveasyProtocol 对齐）
# ============================================================================
KSR_CODE_DESCRIPTIONS = {
    0:    "成功",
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
    1015: "组合数量超限(旧)",
    4117: "组合数量超限",
    5001: "加解密失败",
    5002: "存储访问异常",
    5003: "密钥解析失败",
    5004: "数据初始化失败",
    5005: "服务暂时不可用",
    5021: "Kafka 发送失败",
    5022: "Kafka 消费失败",
}


def ksr_code_desc(code: int) -> str:
    return KSR_CODE_DESCRIPTIONS.get(code, f"未知错误码({code})")


# ============================================================================
# CRC-24Q
# ============================================================================
CRC24Q_POLY = 0x1864CFB


def crc24q(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= (byte << 16)
        for _ in range(8):
            crc <<= 1
            if crc & 0x1000000:
                crc ^= CRC24Q_POLY
    return crc & 0xFFFFFF


# ============================================================================
# KSRTCM 解析
# ============================================================================

class KsrtcmFrame:
    def __init__(self):
        self.ks_msg_type = 0
        self.ks_msg_id = 0
        self.packet_index = 0
        self.packet_total = 0
        self.payload = b''
        self.crc_ok = False


class KsrResponse:
    def __init__(self):
        self.data_info = 0
        self.code = 0
        self.payload_type = 0
        self.ttl_sec = 0
        self.utc_time_ms = 0
        self.data = b''
        self.url = None
        self.error_msg = None


def parse_ksrtcm(raw: bytes):
    frames = []
    pos = 0
    while pos < len(raw):
        if raw[pos] != 0xD3:
            pos += 1
            continue
        if pos + 3 > len(raw):
            break
        length_h = raw[pos + 1] & 0x03
        length_l = raw[pos + 2]
        data_length = (length_h << 8) | length_l
        frame_size = 3 + data_length + 3
        if pos + frame_size > len(raw):
            break
        frame_bytes = raw[pos:pos + frame_size]
        crc_calc = crc24q(frame_bytes[:3 + data_length])
        crc_recv = (frame_bytes[-3] << 16) | (frame_bytes[-2] << 8) | frame_bytes[-1]
        frame = KsrtcmFrame()
        frame.crc_ok = (crc_calc == crc_recv)
        data_start = 3
        frame.ks_msg_type = frame_bytes[data_start + 1] & 0x0F
        frame.ks_msg_id = frame_bytes[data_start + 2]
        pkt_info = frame_bytes[data_start + 3]
        frame.packet_index = (pkt_info >> 4) & 0x0F
        frame.packet_total = pkt_info & 0x0F
        payload_start = data_start + 4
        payload_end = 3 + data_length
        frame.payload = bytes(frame_bytes[payload_start:payload_end])
        frames.append(frame)
        pos += frame_size
    return frames


def parse_ksr_payload(payload: bytes) -> KsrResponse:
    resp = KsrResponse()
    if len(payload) < 15:
        resp.code = -1
        resp.error_msg = f"Payload too short: {len(payload)} bytes"
        return resp
    # data_info: 2B 大端序 (bits[15:13]=encryptMode, bits[12:10]=keyVersion, bits[9:0]=预留)
    resp.data_info = struct.unpack('>H', payload[0:2])[0]
    resp.code = struct.unpack('<H', payload[2:4])[0]
    resp.payload_type = payload[4]
    resp.ttl_sec = struct.unpack('<H', payload[5:7])[0]
    resp.utc_time_ms = struct.unpack('<Q', payload[7:15])[0]
    if len(payload) > 15:
        data_len = struct.unpack('<I', payload[15:19])[0]
        data_bytes = payload[19:19 + data_len] if len(payload) >= 19 + data_len else payload[19:]
        if resp.code == 0 and resp.payload_type == 0:
            resp.url = data_bytes.decode('utf-8', errors='replace')
        elif resp.code == 0 and resp.payload_type == 1:
            resp.data = data_bytes
        else:
            resp.error_msg = data_bytes.decode('utf-8', errors='replace')
    return resp


def parse_response(raw: bytes) -> KsrResponse:
    frames = parse_ksrtcm(raw)
    if not frames:
        resp = KsrResponse()
        resp.code = -1
        resp.error_msg = "No valid KSRTCM frames found"
        return resp
    for i, f in enumerate(frames):
        if not f.crc_ok:
            resp = KsrResponse()
            resp.code = -1
            resp.error_msg = f"Frame {i} CRC-24Q mismatch"
            return resp
    if len(frames) == 1:
        full_payload = frames[0].payload
    else:
        frames.sort(key=lambda f: f.packet_index)
        full_payload = b''.join(f.payload for f in frames)
    return parse_ksr_payload(full_payload)


def format_ksr_response(resp: KsrResponse) -> str:
    lines = []
    utc_dt = datetime.fromtimestamp(resp.utc_time_ms / 1000, tz=timezone.utc)
    utc_str = utc_dt.strftime('%Y-%m-%d %H:%M:%S')
    encrypt_mode = (resp.data_info >> 13) & 0x07
    key_version = (resp.data_info >> 10) & 0x07
    lines.append(f"  data_info:    0x{resp.data_info:04X} (encryptMode={encrypt_mode}, keyVersion={key_version})")
    lines.append(f"  code:         {resp.code} ({ksr_code_desc(resp.code)})")
    lines.append(f"  payload_type: {resp.payload_type} ({'下载链接' if resp.payload_type == 0 else '直接数据'})")
    lines.append(f"  ttl_sec:      {resp.ttl_sec} s")
    lines.append(f"  utc_time:     {utc_str} (UTC)")
    if resp.code == 0:
        if resp.payload_type == 0 and resp.url:
            lines.append(f"  url_len:      {len(resp.url)}")
        elif resp.payload_type == 1 and resp.data:
            lines.append(f"  data_len:     {len(resp.data)}")
    else:
        if resp.error_msg:
            lines.append(f"  error:        {resp.error_msg}")
    return "\n".join(lines)


# ============================================================================
# 凭证生成
# ============================================================================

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
    data_to_sign[0] = 0x01
    data_to_sign[1] = 0x01
    data_to_sign[2:] = body
    mac_full = hmac.new(auth_key, bytes(data_to_sign), hashlib.sha256).digest()
    mac_16 = mac_full[:16]
    cred = bytearray(53)
    cred[0:37] = data_to_sign
    cred[37:53] = mac_16
    return bytes(cred)


def generate_sdk_cred_base64(chip_id: int, k_ver: int, auth_key: bytes, req_nonce: int = None) -> str:
    return base64url_from_bytes(generate_sdk_cred(chip_id, k_ver, auth_key, req_nonce))


def generate_ak_cred(app_key: str, device_id: str, app_secret: bytes, req_nonce: int = None) -> str:
    if req_nonce is None:
        req_nonce = int(time.time() * 1000000) & 0xFFFFFFFFFFFFFFFF
    ak_bytes = pad_to_length(app_key.encode('ascii'), 32)
    device_id_bytes = pad_to_length(device_id.encode('ascii'), 16)
    body = ak_bytes + device_id_bytes + struct.pack('>Q', req_nonce)
    data_to_sign = bytearray(2 + len(body))
    data_to_sign[0] = 0x01
    data_to_sign[1] = 0x02
    data_to_sign[2:] = body
    mac_full = hmac.new(app_secret, bytes(data_to_sign), hashlib.sha256).digest()
    mac_16 = mac_full[:16]
    cred = bytearray(len(data_to_sign) + 16)
    cred[:len(data_to_sign)] = data_to_sign
    cred[len(data_to_sign):] = mac_16
    return base64url_from_bytes(bytes(cred))


def generate_ak_sdk_cred(app_key: str, chip_id: int, k_ver: int,
                         app_secret: bytes, auth_key: bytes, req_nonce: int = None) -> str:
    sdk_cred_b64 = generate_sdk_cred_base64(chip_id, k_ver, auth_key, req_nonce)
    ak_bytes = pad_to_length(app_key.encode('ascii'), 32)
    sdk_cred_bytes = sdk_cred_b64.encode('ascii')
    body = ak_bytes + sdk_cred_bytes
    data_to_sign = bytearray(2 + len(body))
    data_to_sign[0] = 0x01
    data_to_sign[1] = 0x03
    data_to_sign[2:] = body
    mac_full = hmac.new(app_secret, bytes(data_to_sign), hashlib.sha256).digest()
    mac_16 = mac_full[:16]
    cred = bytearray(121)
    cred[0] = 0x01
    cred[1] = 0x03
    cred[2:105] = body
    cred[105:121] = mac_16
    return base64url_from_bytes(bytes(cred))


# ============================================================================
# API 请求封装
# ============================================================================

class NavEaseClient:
    """NavEase API 客户端"""

    def __init__(self, config: dict = None):
        from config import DEFAULT_CONFIG
        self.config = config or DEFAULT_CONFIG
        self.api_url = self.config['api_base_url']
        self.app_key = self.config['app_key']
        self.app_secret = self.config['app_secret'].encode('ascii')
        self.auth_key = self.config['auth_key_hex'].encode('ascii')
        self.chip_id = self.config['chip_id']
        self.device_id = self.config['device_id']
        self.k_ver = self.config['k_ver']
        self.auth_mode = self.config.get('auth_mode', 'ak_sdk')

    def resolve_device_id(self, device_id: str) -> str:
        """
        将脚本层的 device_id 转为实际注册到服务端 devices 表的值。

        - AK 模式: 直接使用原始字符串（截断到16字节）
        - AK+SDK 模式: md5(device_id)[:12] 的 hex 字符串
        """
        if self.auth_mode == 'ak_sdk':
            return hashlib.md5(device_id.encode()).hexdigest()[:12]
        else:
            return device_id[:16].strip()

    def generate_credential(self, device_id: str = None) -> str:
        """
        生成凭证

        Args:
            device_id: 指定 device_id，为 None 时使用默认值。
                       AK 模式: 直接作为 device_id 字段
                       AK+SDK 模式: 转为 int 作为 chip_id 字段（设备标识）
        """
        if self.auth_mode == 'ak_sdk':
            # AK+SDK 模式下 device_id 映射为 chip_id (int)
            cid = self.chip_id
            if device_id is not None:
                # 用 device_id 字符串的 hash 生成一个 6 字节整数
                cid = int(hashlib.md5(device_id.encode()).hexdigest()[:12], 16)
            return generate_ak_sdk_cred(
                app_key=self.app_key,
                chip_id=cid,
                k_ver=self.k_ver,
                app_secret=self.app_secret,
                auth_key=self.auth_key,
            )
        else:
            did = device_id or self.device_id
            return generate_ak_cred(
                app_key=self.app_key,
                device_id=did,
                app_secret=self.app_secret,
            )

    def request_credential(self, data_type: str, gnss_system: str,
                           lat: float = None, lon: float = None,
                           cred: str = None, device_id: str = None) -> KsrResponse:
        """
        发送鉴权请求并返回解析后的响应

        Args:
            data_type: 数据类型 (eph, epo, eph+epo 等)
            gnss_system: 卫星系统 (gps, bds, glonass, galileo, qzss)
            lat, lon: 位置坐标
            cred: 自定义凭证，为 None 时自动生成
            device_id: 指定设备ID，用于生成凭证中的设备标识
        """
        if cred is None:
            cred = self.generate_credential(device_id=device_id)

        params = {
            "data": data_type,
            "gnss": gnss_system,
            "cred": cred,
        }
        if lat is not None and lon is not None:
            params["loc"] = f"{lat},{lon}"

        try:
            response = requests.get(self.api_url, params=params, timeout=30)
        except requests.RequestException as e:
            resp = KsrResponse()
            resp.code = -1
            resp.error_msg = f"HTTP请求异常: {str(e)}"
            return resp

        if response.status_code != 200:
            resp = KsrResponse()
            resp.code = -1
            resp.error_msg = f"HTTP {response.status_code}: {response.text[:200]}"
            return resp

        return parse_response(response.content)

    def download_file(self, url: str, save_path: str, use_range: bool = False,
                      chunk_size: int = 1024) -> dict:
        """
        下载文件

        Args:
            url: 下载链接
            save_path: 保存路径
            use_range: 是否使用Range分片下载
            chunk_size: Range模式的分片大小
        Returns:
            dict: {"success": bool, "size": int, "time_sec": float, "speed_kbps": float}
        """
        os.makedirs(os.path.dirname(save_path), exist_ok=True)
        start_time = time.time()

        try:
            if not use_range:
                resp = requests.get(url, timeout=60)
                if resp.status_code == 200:
                    with open(save_path, 'wb') as f:
                        f.write(resp.content)
                    elapsed = time.time() - start_time
                    size = len(resp.content)
                    return {
                        "success": True, "size": size,
                        "time_sec": elapsed,
                        "speed_kbps": (size / 1024) / elapsed if elapsed > 0 else 0,
                    }
                elif resp.status_code in (403, 401):
                    return {"success": False, "size": 0, "time_sec": 0,
                            "speed_kbps": 0, "http_code": resp.status_code}
                else:
                    return {"success": False, "size": 0, "time_sec": 0,
                            "speed_kbps": 0, "http_code": resp.status_code}
            else:
                # Range 分片下载
                # 先获取总大小
                head_resp = requests.head(url, timeout=30)
                total_size = int(head_resp.headers.get('Content-Length', 0))
                if total_size == 0:
                    return {"success": False, "size": 0, "time_sec": 0, "speed_kbps": 0}

                downloaded = 0
                with open(save_path, 'wb') as f:
                    while downloaded < total_size:
                        end = min(downloaded + chunk_size - 1, total_size - 1)
                        headers = {"Range": f"bytes={downloaded}-{end}"}
                        resp = requests.get(url, headers=headers, timeout=30)
                        if resp.status_code in (200, 206):
                            f.write(resp.content)
                            downloaded += len(resp.content)
                        else:
                            return {"success": False, "size": downloaded,
                                    "time_sec": time.time() - start_time, "speed_kbps": 0}

                elapsed = time.time() - start_time
                return {
                    "success": True, "size": total_size,
                    "time_sec": elapsed,
                    "speed_kbps": (total_size / 1024) / elapsed if elapsed > 0 else 0,
                }

        except Exception as e:
            return {"success": False, "size": 0, "time_sec": 0,
                    "speed_kbps": 0, "error": str(e)}


# ============================================================================
# 测试结果
# ============================================================================

class TestResult:
    """单个测试用例结果"""
    def __init__(self, tc_id: str, name: str):
        self.tc_id = tc_id
        self.name = name
        self.passed = False
        self.ksr_code = -1
        self.expected_code = 0
        self.url = None
        self.error = None
        self.details = {}

    def __str__(self):
        status = "PASS" if self.passed else "FAIL"
        code_info = f"code={self.ksr_code} ({ksr_code_desc(self.ksr_code)})"
        return f"[{status}] {self.tc_id} {self.name} - {code_info}"


class TestSuite:
    """测试套件，管理测试结果输出"""

    def __init__(self, suite_name: str):
        self.suite_name = suite_name
        self.results: list[TestResult] = []
        self.start_time = time.time()

    def add_result(self, result: TestResult):
        self.results.append(result)
        # 实时输出
        status = "PASS" if result.passed else "FAIL"
        print(f"  [{status}] {result.tc_id} {result.name} "
              f"(code={result.ksr_code}, expected={result.expected_code})")
        if result.url:
            print(f"         URL: {result.url[:100]}...")
        if result.error:
            print(f"         Error: {result.error}")

    def summary(self) -> str:
        elapsed = time.time() - self.start_time
        total = len(self.results)
        passed = sum(1 for r in self.results if r.passed)
        failed = total - passed

        lines = [
            "",
            "=" * 60,
            f"测试套件: {self.suite_name}",
            "=" * 60,
            f"总计: {total}  通过: {passed}  失败: {failed}  "
            f"耗时: {elapsed:.1f}s",
            "-" * 60,
        ]

        for r in self.results:
            lines.append(str(r))

        if failed > 0:
            lines.append("")
            lines.append("失败用例详情:")
            for r in self.results:
                if not r.passed:
                    lines.append(f"  {r.tc_id} {r.name}")
                    if r.error:
                        lines.append(f"    Error: {r.error}")
                    lines.append(f"    Expected code: {r.expected_code}, Got: {r.ksr_code}")

        lines.append("=" * 60)
        return "\n".join(lines)

    def print_summary(self):
        print(self.summary())

    @property
    def all_passed(self) -> bool:
        return all(r.passed for r in self.results)


# ============================================================================
# 下载文件归类
# ============================================================================

def get_download_path(base_dir: str, data_type: str, gnss_system: str,
                      location_name: str = None) -> str:
    """
    生成下载文件保存路径，按日期/区域/系统/类型归类

    目录结构: downloads/YYYY-MM-DD/[location]/[gnss_system]/[data_type]/
    """
    today = datetime.now().strftime("%Y-%m-%d")
    parts = [base_dir, today]
    if location_name:
        parts.append(location_name)
    parts.extend([gnss_system, data_type])
    dir_path = os.path.join(*parts)
    os.makedirs(dir_path, exist_ok=True)

    timestamp = datetime.now().strftime("%H%M%S")
    filename = f"bundle_{timestamp}.bin"
    return os.path.join(dir_path, filename)
