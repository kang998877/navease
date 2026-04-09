#!/usr/bin/env python3
"""
API 并发测试：模拟多用户同时请求，验证接口稳定性。

用法:
  python concurrent_api_test.py [并发数] [每用户请求次数]
  默认: 并发数=10, 每用户请求次数=1

示例:
  python concurrent_api_test.py          # 10 个并发，每人 1 次
  python concurrent_api_test.py 20 3     # 20 个并发，每人 3 次，共 60 次请求
"""

import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

# 保证可导入 api_tests / new_test
_NAVEASE_DIR = os.path.dirname(os.path.abspath(__file__))
if _NAVEASE_DIR not in sys.path:
    sys.path.insert(0, _NAVEASE_DIR)

from new_test import (
    API_BASE_URL,
    APPKEY,
    generate_credential,
    parse_ksr_a00_response,
    KSR_HEADER_LEN,
)
import requests


def _loc_str(lat, lon):
    return f"{lat},{lon}"


def _request(params, timeout=10):
    """单次 API 请求，返回 (status_code, content, ksr_parsed)。"""
    r = requests.get(API_BASE_URL, params=params, timeout=timeout)
    content = r.content
    ksr = None
    if r.status_code == 200 and len(content) >= KSR_HEADER_LEN and not content.startswith(b'{'):
        ksr = parse_ksr_a00_response(content)
    return r.status_code, content, ksr


def one_user_request(user_id, request_index, lat=39.9, lon=116.4):
    """
    模拟单用户单次请求（鉴权获取下载链接）。使用最新 AK+SDK 鉴权，不依赖数据库。
    返回: (user_id, req_idx, status_code, latency_ms, ksr_code, got_url, error_msg)
    """
    req_nonce = int(time.time() * 1000000) + user_id * 1000 + request_index
    cred = generate_credential(req_nonce=req_nonce)
    params = {"data": "eph", "gnss": "bds", "cred": cred, "loc": _loc_str(lat, lon)}
    t0 = time.perf_counter()
    try:
        status, content, ksr = _request(params, timeout=15)
        latency_ms = (time.perf_counter() - t0) * 1000
        ksr_code = ksr.get("code") if ksr and ksr.get("valid") else None
        data = (ksr.get("data") or "") if ksr else ""
        got_url = isinstance(data, str) and data.strip().startswith("http")
        err = None if (status == 200 and ksr_code == 0 and got_url) else f"status={status} code={ksr_code}"
        return (user_id, request_index, status, latency_ms, ksr_code, got_url, err)
    except Exception as e:
        latency_ms = (time.perf_counter() - t0) * 1000
        return (user_id, request_index, None, latency_ms, None, False, str(e))


def run_concurrent_test(num_users=10, requests_per_user=1):
    """执行并发测试，返回统计结果。使用最新 APP_KEY，不依赖数据库。"""
    total_requests = num_users * requests_per_user
    results = []

    def task(user_id):
        return [
            one_user_request(user_id, idx)
            for idx in range(requests_per_user)
        ]

    print(f"并发用户数: {num_users}, 每用户请求: {requests_per_user}, 总请求数: {total_requests}")
    print("开始并发请求...")
    t_start = time.perf_counter()

    with ThreadPoolExecutor(max_workers=num_users) as executor:
        futures = [executor.submit(task, u) for u in range(num_users)]
        for fut in as_completed(futures):
            results.extend(fut.result())

    t_total = time.perf_counter() - t_start
    return _aggregate(results, t_total, total_requests)


def _aggregate(results, wall_seconds, total_requests):
    """汇总结果。"""
    ok = sum(1 for r in results if r[5] is True)  # got_url
    latencies = [r[3] for r in results if r[3] is not None]
    errors = [(r[0], r[1], r[6]) for r in results if r[6]]

    out = {
        "total": total_requests,
        "success": ok,
        "failed": total_requests - ok,
        "success_rate": ok / total_requests * 100 if total_requests else 0,
        "wall_seconds": wall_seconds,
        "rps": total_requests / wall_seconds if wall_seconds > 0 else 0,
        "latencies_ms": latencies,
        "errors": errors,
    }
    return out


def main():
    num_users = 10
    requests_per_user = 1
    if len(sys.argv) >= 2:
        try:
            num_users = int(sys.argv[1])
        except ValueError:
            pass
    if len(sys.argv) >= 3:
        try:
            requests_per_user = int(sys.argv[2])
        except ValueError:
            pass

    print("=" * 60)
    print("API 并发稳定性测试")
    print("=" * 60)
    print(f"API: {API_BASE_URL}")
    print()

    agg = run_concurrent_test(num_users, requests_per_user)
    if agg is None:
        return 1

    # 延迟统计
    lat = agg["latencies_ms"]
    if lat:
        lat.sort()
        p50 = lat[len(lat) // 2] if lat else 0
        p95 = lat[int(len(lat) * 0.95)] if len(lat) > 1 else (lat[0] if lat else 0)
        p99 = lat[int(len(lat) * 0.99)] if len(lat) > 1 else (lat[0] if lat else 0)
    else:
        p50 = p95 = p99 = 0

    print()
    print("结果汇总")
    print("-" * 60)
    print(f"  总请求数:     {agg['total']}")
    print(f"  成功(拿到URL): {agg['success']}")
    print(f"  失败:         {agg['failed']}")
    print(f"  成功率:       {agg['success_rate']:.1f}%")
    print(f"  总耗时:       {agg['wall_seconds']:.2f}s")
    print(f"  吞吐(RPS):    {agg['rps']:.1f} req/s")
    if lat:
        print(f"  延迟(ms):      min={min(lat):.0f} max={max(lat):.0f} avg={sum(lat)/len(lat):.0f} p50={p50:.0f} p95={p95:.0f} p99={p99:.0f}")
    if agg["errors"]:
        print(f"  失败样本(前5): {agg['errors'][:5]}")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
