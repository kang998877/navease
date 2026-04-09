#!/usr/bin/env python3
"""测试 base.py 的 NavEaseClient"""

import sys
sys.path.insert(0, r"d:\navease\kst_rtcm\kst_rtcm\navease")

from base import NavEaseClient
from config import DEFAULT_CONFIG

# 创建客户端
client = NavEaseClient()

# 测试请求
result = client.request_credential("eph", "bds", lat=39.9, lon=116.4)

print(f"NavEaseClient 结果:")
print(f"  code: {result.code}")
print(f"  payload_type: {result.payload_type}")
print(f"  url: {result.url}")
print(f"  data len: {len(result.data)}")
print(f"  error_msg: {result.error_msg}")
