#!/usr/bin/env python3
"""
CDN Range下载测试脚本
用于测试通过CDN URL进行分片下载（模拟芯片1KB分片加载）。
跑完 test 后自动以每次 1KB 的 Range 方式下载完整数据。
"""

import os
import requests
import sys

def download_with_range(url, start_byte, end_byte, quiet=False):
    """
    使用 Range 头下载指定字节范围的数据。

    Args:
        url: CDN URL（包含 auth_key）
        start_byte: 起始字节位置（从 0 开始）
        end_byte: 结束字节位置（包含）
        quiet: 为 True 时不打印请求/响应详情（用于批量分片下载）

    Returns:
        tuple: (status_code, data, headers)
    """
    headers = {'Range': f'bytes={start_byte}-{end_byte}'}

    if not quiet:
        print(f"\n{'='*60}")
        print(f"请求Range: bytes={start_byte}-{end_byte}")
        print(f"预期下载: {end_byte - start_byte + 1} 字节")

    try:
        response = requests.get(url, headers=headers, timeout=10)

        if not quiet:
            print(f"响应状态码: {response.status_code}")
            print(f"实际下载: {len(response.content)} 字节")
            if 'Content-Range' in response.headers:
                print(f"Content-Range: {response.headers['Content-Range']}")
            if 'Content-Length' in response.headers:
                print(f"Content-Length: {response.headers['Content-Length']}")
            if 'Accept-Ranges' in response.headers:
                print(f"Accept-Ranges: {response.headers['Accept-Ranges']}")

        return response.status_code, response.content, response.headers

    except Exception as e:
        print(f"❌ 下载失败: {e}")
        return None, None, None


def download_file_in_chunks(url, chunk_size=1024, save_path=None, verbose=True):
    """
    通过 Range 分片下载整个文件（每次 1KB）。

    Args:
        url: CDN URL
        chunk_size: 每次下载的字节数（默认 1024，即 1KB）
        save_path: 可选，下载完成后保存到该文件路径
        verbose: 是否打印每片下载信息（默认 True）

    Returns:
        list: 各片数据的列表；若失败返回 None
    """
    print(f"\n{'='*60}")
    print(f"开始 Range 分片下载（每片 {chunk_size} 字节 = 1KB）")
    print(f"URL: {url}")

    try:
        head_response = requests.head(url, timeout=10)
        if 'Content-Length' not in head_response.headers:
            print("⚠️  无法获取文件大小，中止下载")
            return None
        total_size = int(head_response.headers['Content-Length'])
        print(f"文件总大小: {total_size} 字节 ({total_size/1024:.2f} KB)")
    except Exception as e:
        print(f"❌ HEAD 请求失败: {e}")
        return None

    downloaded_chunks = []
    current_byte = 0
    chunk_number = 1

    while current_byte < total_size:
        end_byte = min(current_byte + chunk_size - 1, total_size - 1)

        if verbose:
            print(f"\n--- 第 {chunk_number} 片 ---")
        status, data, headers = download_with_range(url, current_byte, end_byte, quiet=verbose)

        if status == 206:
            if verbose:
                print(f"[OK] 成功下载第 {chunk_number} 片")
            downloaded_chunks.append(data)
            current_byte = end_byte + 1
            chunk_number += 1
        elif status == 200:
            print("[WARN] 服务器不支持 Range，返回了完整文件")
            downloaded_chunks.append(data)
            break
        else:
            print(f"[FAIL] 下载失败，状态码: {status}")
            return None

    total_downloaded = sum(len(c) for c in downloaded_chunks)
    print(f"\n{'='*60}")
    print("下载完成!")
    print(f"总片数: {len(downloaded_chunks)}")
    print(f"总字节数: {total_downloaded}")
    print(f"完整性: {'OK' if total_downloaded == total_size else 'WARN'}")

    if save_path:
        try:
            with open(save_path, 'wb') as f:
                for c in downloaded_chunks:
                    f.write(c)
            print(f"已保存到: {save_path}")
        except Exception as e:
            print(f"[FAIL] 保存文件失败: {e}")

    return downloaded_chunks


def test_single_range(url):
    """测试单个Range请求"""
    print(f"\n{'#'*60}")
    print(f"# 测试1: 单个Range请求（下载前1KB）")
    print(f"{'#'*60}")
    
    status, data, headers = download_with_range(url, 0, 1023)
    
    if status == 206:
        print(f"\n✅ Range下载成功!")
        print(f"数据预览（前32字节）: {data[:32].hex()}")
    elif status == 200:
        print(f"\n⚠️  服务器返回完整文件（不支持Range）")
        print(f"文件大小: {len(data)} 字节")
    else:
        print(f"\n❌ 下载失败")


def test_multiple_ranges(url):
    """测试多个Range请求（模拟芯片分片加载）"""
    print(f"\n{'#'*60}")
    print(f"# 测试2: 多片Range请求（模拟芯片1KB分片）")
    print(f"{'#'*60}")
    
    # 下载前3片，每片1KB
    for i in range(3):
        start = i * 1024
        end = start + 1023
        print(f"\n--- 下载第 {i+1} 片 ---")
        status, data, headers = download_with_range(url, start, end)
        
        if status == 206:
            print(f"✅ 第 {i+1} 片下载成功")
        else:
            print(f"❌ 第 {i+1} 片下载失败")
            break


def main():
    # 测试URL
    test_url = "http://dl.navease.kisilicon.com/navease/R1/bundle/v1/C/S0001/codec0/1772604036/bundle.bin?auth_key=1772605112-0-0-ab14e0b9c58198381e33c9d4ce7b64a4"
    
    print("="*60)
    print("CDN Range下载测试")
    print("="*60)
    print(f"测试URL: {test_url}")
    
    # 如果命令行提供了URL，使用命令行的
    if len(sys.argv) > 1:
        test_url = sys.argv[1]
        print(f"使用命令行URL: {test_url}")
    
    # 测试1: 单个 Range 请求
    test_single_range(test_url)

    # 测试2: 多个 Range 请求
    test_multiple_ranges(test_url)

    # 测试完成后自动以 Range 方式下载完整数据，每次 1KB
    print(f"\n{'#'*60}")
    print(f"# 测试3: 完整分片下载（每片 1KB）")
    print(f"{'#'*60}")

    save_path = os.path.join(os.path.dirname(__file__), "data_range_downloaded.bin")
    if len(sys.argv) > 2:
        save_path = sys.argv[2]
    download_file_in_chunks(test_url, chunk_size=1024, save_path=save_path, verbose=True)

    print(f"\n{'='*60}")
    print("测试完成!")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
