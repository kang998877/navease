#!/usr/bin/env python3
"""测试 new_test.parse_ksr_a00_response 解析"""

import sys
import struct
sys.path.insert(0, r"d:\navease\kst_rtcm\kst_rtcm\navease")

from new_test import parse_ksr_a00_response

# CRC-24Q 函数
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

# 模拟的原始数据（根据 KSR-0xA00 协议）
# 假设 URL 是 "https://example.com/test.bin"
test_url = b"https://example.com/test.bin"
url_len = len(test_url)

# KSR-0xA00 payload 结构（15字节头 + 4字节url_len + url）
# data_info: 2B, code: 2B, payload_type: 1B, ttl_sec: 2B, utc_time_ms: 8B
payload_header = b'\x00\x00'  # data_info
payload_header += b'\x00\x00'  # code = 0 (成功)
payload_header += b'\x00'     # payload_type = 0 (URL)
payload_header += b'\x58\x02'  # ttl_sec = 600
payload_header += b'\x00\x00\x00\x00\x00\x00\x00\x00'  # utc_time_ms = 0

# url_len (4字节) - 使用小端序
url_len_bytes = url_len.to_bytes(4, byteorder='little')

# KSRTCM frame 头: 0xD3 + length(2字节) + msgID_h(0xFC) + msgID_l + KSMsgID + packet_info
# payload = payload_header + url_len_bytes + url
payload = payload_header + url_len_bytes + test_url

# length 是从 msgID_h 到 payload 结束的长度
ksrtcm_data_length = len(payload) + 4  # msgID_h + msgID_l + KSMsgID + packet_info = 4
length_h = (ksrtcm_data_length >> 8) & 0x03
length_l = ksrtcm_data_length & 0xFF

# 构建 KSRTCM frame
frame = b'\xD3' + bytes([length_h, length_l])
frame += b'\xFC'       # msgID_h
frame += b'\x00'       # msgID_l (ks_msg_type=0, reserved=0)
frame += b'\x00'       # KSMsgID = 0 (请求反馈)
frame += b'\x10'       # packet_info (current_pkt=1, total_pkts=0)
frame += payload

# 添加 CRC-24Q (3字节)
crc = crc24q(frame)
frame += bytes([(crc >> 16) & 0xFF, (crc >> 8) & 0xFF, crc & 0xFF])

print(f"Test frame length: {len(frame)}")
print(f"Frame hex: {frame.hex()}")
print(f"Payload hex: {payload.hex()}")

# 测试解析 - 使用 new_test.parse_ksr_a00_response
result = parse_ksr_a00_response(frame)

print(f"\nnew_test.parse_ksr_a00_response 结果:")
print(f"  valid: {result.get('valid')}")
print(f"  code: {result.get('code')}")
print(f"  payload_type: {result.get('payload_type')}")
print(f"  url_len: {result.get('url_len')}")
print(f"  data_len: {result.get('data_len')}")
print(f"  data: {repr(result.get('data', ''))}")
print(f"  data_bytes len: {len(result.get('data_bytes', b''))}")
