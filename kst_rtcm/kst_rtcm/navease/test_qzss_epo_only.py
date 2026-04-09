#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
仅测试 QZSS 的 EPO：请求 credential → 获取 bundle URL → 普通下载 .bin → 用 xh_epo_engine_test.py 解码为 EE 文本。

特点：
- 不使用 range_dl（只走正常下载）
- 输出与原始数据同目录同命名：xxx.bin -> xxx.txt
- 自动对不同位置的 .bin 做 SHA256 分组，便于判断是否为同一份数据
"""

import argparse
import base64
import hashlib
import hmac
import os
import struct
import subprocess
import sys
import time
from dataclasses import dataclass

import requests

from new_test import API_BASE_URL, parse_ksr_a00_response, KSR_HEADER_LEN


# =============================================================================
# 最新鉴权：AK+SDK（auth_method=0x03），与 test_beijing_gnss2.py 保持一致
# =============================================================================
APP_KEY = "uqwfdkL65O9w1CHNpf5K09qAmGP8GsAK"
APP_SECRET_RAW = "KytHPzUKZs6YXeFEDGT4tCNWVUFxMkAA"  # 32 位 ASCII 明文
AUTH_KEY_HEX = "01234567890123456789012345678901"  # 32 字节 authkey（按 ASCII 字节串使用）

DEFAULT_CHIP_ID = 0x010203040507
DEFAULT_K_VER = 0


def _pad_to_length(data: bytes, length: int) -> bytes:
    if len(data) >= length:
        return data[:length]
    return data + b" " * (length - len(data))


def _base64url_from_bytes(data: bytes) -> str:
    b64 = base64.b64encode(data).decode("ascii")
    return b64.rstrip("=").replace("+", "-").replace("/", "_")


def _generate_sdk_cred_bytes(chip_id: int, k_ver: int, auth_key: bytes, req_nonce: int | None = None) -> bytes:
    if req_nonce is None:
        req_nonce = int(time.time() * 1000000) & 0xFFFFFFFFFFFFFFFF

    body = bytearray(35)
    body[0:6] = chip_id.to_bytes(6, byteorder="big")
    body[6] = k_ver & 0xFF
    struct.pack_into(">Q", body, 7, req_nonce)

    data_to_sign = bytearray(2 + len(body))
    data_to_sign[0] = 0x01
    data_to_sign[1] = 0x01
    data_to_sign[2:] = body
    mac_16 = hmac.new(auth_key, bytes(data_to_sign), hashlib.sha256).digest()[:16]

    cred = bytearray(53)
    cred[0:37] = data_to_sign
    cred[37:53] = mac_16
    return bytes(cred)


def _generate_sdk_cred_b64(chip_id: int, k_ver: int, auth_key: bytes, req_nonce: int | None = None) -> str:
    return _base64url_from_bytes(_generate_sdk_cred_bytes(chip_id, k_ver, auth_key, req_nonce))


def _make_credential(
    app_key: str = APP_KEY,
    app_secret_raw: str = APP_SECRET_RAW,
    auth_key_hex: str = AUTH_KEY_HEX,
    chip_id: int = DEFAULT_CHIP_ID,
    k_ver: int = DEFAULT_K_VER,
    req_nonce: int | None = None,
) -> str:
    app_secret = app_secret_raw.encode("ascii")
    auth_key = auth_key_hex.encode("ascii")
    sdk_b64 = _generate_sdk_cred_b64(chip_id, k_ver, auth_key, req_nonce)
    body = _pad_to_length(app_key.encode("ascii"), 32) + sdk_b64.encode("ascii")

    data_to_sign = bytearray(2 + len(body))
    data_to_sign[0] = 0x01
    data_to_sign[1] = 0x03
    data_to_sign[2:] = body
    mac_16 = hmac.new(app_secret, bytes(data_to_sign), hashlib.sha256).digest()[:16]

    cred = bytearray(121)
    cred[0:2 + len(body)] = data_to_sign
    cred[2 + len(body) : 2 + len(body) + 16] = mac_16
    return _base64url_from_bytes(bytes(cred))


def _loc_str(lat: float, lon: float) -> str:
    return f"{lat},{lon}"


def _request_qzss_epo(api_base_url: str, loc_name: str, lat: float, lon: float) -> tuple[int, dict | None, bytes]:
    cred = _make_credential()
    params = {"data": "epo", "gnss": "qzss", "cred": cred, "loc": _loc_str(lat, lon)}
    r = requests.get(api_base_url, params=params, timeout=20)
    content = r.content
    ksr = None
    if r.status_code == 200 and len(content) >= KSR_HEADER_LEN and not content.startswith(b"{"):
        ksr = parse_ksr_a00_response(content)
    if ksr and ksr.get("valid"):
        code = ksr.get("code")
        data = (ksr.get("data") or "").strip()
        print(f"[{loc_name}] HTTP={r.status_code} KSR={code} TTL={ksr.get('ttl_sec')} data={(data[:90] + '...') if len(data) > 90 else data}")
    else:
        print(f"[{loc_name}] HTTP={r.status_code} 响应前200字节: {content[:200]}")
    return r.status_code, ksr, content


def _safe_name(s: str) -> str:
    bad = '\\/:*?"<>|'
    for ch in bad:
        s = s.replace(ch, "_")
    s = "_".join(s.split())
    return s or "unknown"


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def _download(url: str, out_bin: str) -> bool:
    try:
        os.makedirs(os.path.dirname(out_bin) or ".", exist_ok=True)
        r = requests.get(url, timeout=60)
        r.raise_for_status()
        with open(out_bin, "wb") as f:
            f.write(r.content)
        print(f"  下载完成: {out_bin} ({len(r.content)} bytes)")
        return True
    except Exception as e:
        print(f"  下载失败: {e}")
        return False


def _parse_epo_bin_to_txt(bin_path: str, out_txt: str) -> bool:
    script = os.path.join(os.path.dirname(__file__), "epo_验证", "xh_epo_engine_test.py")
    if not os.path.isfile(script):
        print(f"  解析失败：找不到脚本 {script}")
        return False
    argv = [
        sys.executable,
        script,
        "--input",
        os.path.abspath(bin_path),
        "--output-dir",
        os.path.dirname(os.path.abspath(bin_path)),
        "--output-file",
        os.path.abspath(out_txt),
    ]
    try:
        subprocess.run(argv, cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), check=True)
        print(f"  解析完成: {bin_path} -> {out_txt}")
        return True
    except subprocess.CalledProcessError as e:
        print(f"  解析脚本退出码: {e.returncode}")
        return False
    except Exception as e:
        print(f"  解析失败: {e}")
        return False


@dataclass(frozen=True)
class Location:
    name: str
    lat: float
    lon: float


DEFAULT_LOCATIONS = [
    Location("北京", 39.9, 116.4),
    Location("上海", 31.2, 121.5),
    Location("纽约", 40.7, -74.0),
    Location("伦敦", 51.5, -0.1),
    Location("东京", 35.7, 139.7),
    Location("南极", -90.0, 0.0),
    Location("北极", 90.0, 0.0),
    Location("太平洋公海", 0.0, -160.0),
    Location("大西洋公海", 10.0, -30.0),
    Location("复活节岛附近", -27.1, -109.4),
    Location("马尔代夫附近", 3.2, 73.0),
]


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="QZSS EPO only: download + parse (no range_dl)")
    p.add_argument("--out-dir", default=os.path.join(os.path.dirname(__file__), "dl"), help="输出目录（默认 navease/dl）")
    p.add_argument("--api-base-url", default=API_BASE_URL, help="覆盖 API_BASE_URL")
    p.add_argument("--only-antarctica", action="store_true", help="仅测试南极（用于复测异常点）")
    args = p.parse_args(argv)

    out_dir = os.path.normpath(os.path.abspath(args.out_dir))
    locs = [Location("南极", -90.0, 0.0)] if args.only_antarctica else DEFAULT_LOCATIONS

    print("=" * 70)
    print("QZSS EPO only (no range_dl)")
    print("=" * 70)
    print(f"API: {args.api_base_url}")
    print(f"输出目录: {out_dir}")
    print(f"位置数: {len(locs)}")

    bins: list[str] = []
    for loc in locs:
        status, ksr, _ = _request_qzss_epo(args.api_base_url, loc.name, loc.lat, loc.lon)
        if not (ksr and ksr.get("valid") and ksr.get("code") == 0):
            continue
        url = (ksr.get("data") or "").strip()
        if not url.startswith("http"):
            continue
        base = f"QZSS_EPO_{_safe_name(loc.name)}"
        out_bin = os.path.join(out_dir, base + ".bin")
        out_txt = os.path.join(out_dir, base + ".txt")
        if _download(url, out_bin):
            bins.append(out_bin)
            _parse_epo_bin_to_txt(out_bin, out_txt)
        time.sleep(0.2)

    if not bins:
        print("\n未成功获得任何 QZSS EPO 数据。")
        return 1

    print("\n" + "=" * 70)
    print("SHA256 分组（用于判断不同位置是否同一份数据）")
    print("=" * 70)
    groups: dict[str, list[tuple[str, int]]] = {}
    for b in bins:
        h = _sha256_file(b)
        sz = os.path.getsize(b)
        groups.setdefault(h, []).append((os.path.basename(b), sz))
    for h, items in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        sizes = sorted({sz for _, sz in items})
        print(f"SHA256={h}  count={len(items)}  size={','.join(str(s) for s in sizes)}")
        for name, sz in sorted(items):
            print(f"  - {name}  ({sz} bytes)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

