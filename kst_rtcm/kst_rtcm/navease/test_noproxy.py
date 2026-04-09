#!/usr/bin/env python3
"""测试绕过代理"""
import requests
import os

# 禁用系统代理
session = requests.Session()
session.trust_env = False

url = 'http://192.168.20.8:8091/v1/credential'
print('Testing direct access (trust_env=False):', url)
try:
    r = session.get(url, params={'data': 'eph', 'gnss': 'bds'}, timeout=10)
    print('Status:', r.status_code)
    print('Content[:200]:', r.content[:200])
except Exception as e:
    print('Error:', e)
