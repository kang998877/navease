#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
比较原始 EE.txt 和解码后的 ee_decoded.txt

计算编码/解码的精度损失
"""

import sys
from pathlib import Path
import numpy as np
from collections import defaultdict

# 添加 code 目录到路径
code_dir = Path(__file__).parent
sys.path.insert(0, str(code_dir))

from .ee_xh_cnav_parser import FlexibleNavParser


def compare_ee_files(original_file: str, decoded_file: str):
    """
    比较两个 EE.txt 文件

    Args:
        original_file: 原始文件路径
        decoded_file: 解码文件路径
    """
    print("=" * 60)
    print("EE.txt 文件比较")
    print("=" * 60)
    print(f"原始文件: {original_file}")
    print(f"解码文件: {decoded_file}")
    print()

    # 解析两个文件
    parser_orig = FlexibleNavParser()
    parser_dec = FlexibleNavParser()

    print("正在解析原始文件...")
    data_orig = parser_orig.parse_file(original_file)

    print("正在解析解码文件...")
    data_dec = parser_dec.parse_file(decoded_file)

    print()
    print(f"原始文件: {len(data_orig)} 颗卫星")
    print(f"解码文件: {len(data_dec)} 颗卫星")
    print()

    # 统计误差
    errors = defaultdict(list)

    # 遍历所有卫星
    common_sats = set(data_orig.keys()) & set(data_dec.keys())
    print(f"共同卫星: {len(common_sats)} 颗")
    print()

    for sat_id in sorted(common_sats):
        records_orig = data_orig[sat_id]
        records_dec = data_dec[sat_id]

        # 匹配相同时刻的记录
        for rec_orig in records_orig:
            # 查找相同时刻的解码记录
            rec_dec = None
            for r in records_dec:
                if r.toc == rec_orig.toc:
                    rec_dec = r
                    break

            if rec_dec is None:
                continue

            # 计算 x17 参数的误差
            for i in range(17):
                diff = rec_dec.x17[i] - rec_orig.x17[i]
                errors[i].append(diff)

    # 输出误差统计
    print("=" * 60)
    print("参数误差统计")
    print("=" * 60)
    print()

    param_names = [
        "a (m)",
        "a_dot (m/s)",
        "e",
        "i (rad)",
        "Omega (rad)",
        "omega (rad)",
        "M0 (rad)",
        "Delta_n (rad/s)",
        "Delta_n_dot (rad/s²)",
        "Omegadot (rad/s)",
        "IDOT (rad/s)",
        "Cuc (rad)",
        "Cus (rad)",
        "Cic (rad)",
        "Cis (rad)",
        "Crc (m)",
        "Crs (m)"
    ]

    for i in range(17):
        if len(errors[i]) == 0:
            continue

        err_array = np.array(errors[i])
        mean_err = np.mean(err_array)
        std_err = np.std(err_array)
        max_err = np.max(np.abs(err_array))
        rms_err = np.sqrt(np.mean(err_array ** 2))

        print(f"Brd[{i:2d}] {param_names[i]:20s}:")
        print(f"  样本数: {len(errors[i])}")
        print(f"  均值:   {mean_err:12.6e}")
        print(f"  标准差: {std_err:12.6e}")
        print(f"  最大值: {max_err:12.6e}")
        print(f"  RMS:    {rms_err:12.6e}")
        print()

    return errors


def main():
    # 文件路径
    original_file = "xh/EE/2025122103/ee.txt"
    decoded_file = "xh/EE/2025122103/ee_decoded.txt"

    try:
        errors = compare_ee_files(original_file, decoded_file)

        print("=" * 60)
        print("比较完成！")
        print("=" * 60)

    except Exception as e:
        print(f"\n错误: {e}")
        import traceback
        traceback.print_exc()
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
