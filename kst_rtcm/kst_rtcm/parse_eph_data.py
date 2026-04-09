#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
使用现有 rtcm_checker 的 RTCM3Parser 解析 eph_data 目录下的 4 个 .bin 文件，
提取其中的星历并保存为 .eph（JSONL）和 .rtcm3（二进制）。
"""

import os
import sys

# 将上级目录加入 path，使 from kst_rtcm.xxx 可用（与 rtcm_checker 一致）
_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _root not in sys.path:
    sys.path.insert(0, _root)

from rtcm_checker import RTCM3Parser


def main():
    eph_data_dir = os.path.join(os.path.dirname(__file__), "eph_data", "3.3")
    if not os.path.isdir(eph_data_dir):
        print(f"目录不存在: {eph_data_dir}")
        return 1

    # 待解析的 3.3 文件夹内三个 .bin 文件
    bin_files = [
        "bundle.bin",
        "bundle (1).bin",
        "bundle (2).bin",
    ]

    for name in bin_files:
        path = os.path.join(eph_data_dir, name)
        if not os.path.isfile(path):
            print(f"跳过（文件不存在）: {path}")
            continue

        base_name = os.path.splitext(path)[0]
        eph_file = base_name + ".eph"
        rtcm3_file = base_name + ".rtcm3"
        warning_file = base_name + "_rtcm_parse.war"

        print(f"\n{'='*60}")
        print(f"解析: {path}")
        print(f"星历输出: {eph_file}")
        print(f"RTCM3 输出: {rtcm3_file}")

        parser = RTCM3Parser()
        parser.debug = False
        parser.set_warning_file(warning_file)
        parser.set_eph_file(eph_file)
        parser.set_rtcm3_file(rtcm3_file)

        msg_counts, msg_timestamps, crc_error_counts, ignored_incomplete = parser.parse_file(path)

        total_ok = sum(msg_counts.values())
        total_crc = sum(crc_error_counts.values())
        print(f"有效消息: {total_ok}, CRC 错误: {total_crc}, 星历条数: {len(parser.eph_data)}")
        if msg_counts:
            print("  消息类型统计:", dict(msg_counts))

    print(f"\n{'='*60}")
    print("全部完成。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
