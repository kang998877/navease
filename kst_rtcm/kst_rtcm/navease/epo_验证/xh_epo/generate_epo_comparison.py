#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生成 EPO 编码/解码的比较报告

直接比较原始 EE.txt 和解码后的 ee_decoded.txt，
计算位置误差并生成图形化报告
"""

import sys
from pathlib import Path
import numpy as np
import pandas as pd
from datetime import datetime, timedelta
from collections import defaultdict
import json

# 添加 code 目录到路径
code_dir = Path(__file__).parent
sys.path.insert(0, str(code_dir))

from .ee_xh_cnav_parser import FlexibleNavParser
from .nav18_position_calculator import Nav18PositionCalculator, Nav18Constants


def calculate_position_errors(original_file: str, decoded_file: str, output_dir: str):
    """
    计算位置误差

    Args:
        original_file: 原始 EE.txt 文件
        decoded_file: 解码后的 EE.txt 文件
        output_dir: 输出目录
    """
    print("=" * 60)
    print("EPO 编码/解码位置误差分析")
    print("=" * 60)
    print(f"原始文件: {original_file}")
    print(f"解码文件: {decoded_file}")
    print(f"输出目录: {output_dir}")
    print()

    # 解析两个文件
    print("正在解析原始文件...")
    parser_orig = FlexibleNavParser()
    data_orig = parser_orig.parse_file(original_file)

    print("正在解析解码文件...")
    parser_dec = FlexibleNavParser()
    data_dec = parser_dec.parse_file(decoded_file)

    print()
    print(f"原始文件: {len(data_orig)} 颗卫星, {sum(len(r) for r in data_orig.values())} 条记录")
    print(f"解码文件: {len(data_dec)} 颗卫星, {sum(len(r) for r in data_dec.values())} 条记录")
    print()

    # 创建位置计算器（配置各系统的常量）
    constants_by_sys = {
        'G': Nav18Constants(aref_m=26559710.0, domgref_radps=0.0),
        'C': Nav18Constants(aref_m=42162200.0, domgref_radps=0.0),
        'E': Nav18Constants(aref_m=29599800.0, domgref_radps=0.0),
        'R': Nav18Constants(aref_m=25508000.0, domgref_radps=0.0),
        'J': Nav18Constants(aref_m=42164200.0, domgref_radps=0.0),
    }
    calc = Nav18PositionCalculator(constants_by_sys=constants_by_sys)

    # 存储误差数据
    error_records = []

    # 遍历所有卫星
    common_sats = sorted(set(data_orig.keys()) & set(data_dec.keys()))
    print(f"共同卫星: {len(common_sats)} 颗")
    print()

    total_comparisons = 0
    for sat_id in common_sats:
        records_orig = data_orig[sat_id]
        records_dec = data_dec[sat_id]

        print(f"处理 {sat_id}... ", end='', flush=True)

        comparisons = 0
        # 对于每个原始记录，找到最接近的解码记录
        for rec_orig in records_orig:
            # 查找时间最接近的解码记录（允许几小时的时间差，因为时间戳可能有量化误差）
            best_match = None
            min_time_diff = timedelta(hours=24)

            for rec_dec in records_dec:
                time_diff = abs(rec_dec.toc - rec_orig.toc)
                if time_diff < min_time_diff:
                    min_time_diff = time_diff
                    best_match = rec_dec

            # 允许最多 4 小时的时间差（历元间隔是 8 小时）
            if best_match is None or min_time_diff > timedelta(hours=4):
                continue

            # 计算位置（使用 toe 时刻）
            try:
                pos_orig = calc.calc(sat_id, rec_orig, rec_orig.toe)
                pos_dec = calc.calc(sat_id, best_match, best_match.toe)

                # 计算误差 (position 是一个 3 元素数组 [x, y, z])
                dx = pos_dec.position[0] - pos_orig.position[0]
                dy = pos_dec.position[1] - pos_orig.position[1]
                dz = pos_dec.position[2] - pos_orig.position[2]

                # 3D 误差
                error_3d = np.sqrt(dx**2 + dy**2 + dz**2)

                # 记录误差
                error_records.append({
                    'satellite': sat_id,
                    'time': rec_orig.toc,
                    'time_diff_sec': min_time_diff.total_seconds(),
                    'dx': dx,
                    'dy': dy,
                    'dz': dz,
                    'error_3d': error_3d
                })

                comparisons += 1

            except Exception as e:
                # 打印第一个错误以便调试
                if comparisons == 0 and sat_id == 'G01':
                    print(f"\n调试: {sat_id} 位置计算失败: {e}")
                    import traceback
                    traceback.print_exc()
                continue

        print(f"{comparisons} 个比较点")
        total_comparisons += comparisons

    print()
    print(f"总计: {total_comparisons} 个比较点")
    print()

    # 转换为 DataFrame
    df = pd.DataFrame(error_records)

    if len(df) == 0:
        print("错误: 没有找到可比较的数据点")
        return

    # 创建输出目录
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    # 保存详细误差数据
    error_details_file = output_path / "error_details.csv"
    df.to_csv(error_details_file, index=False)
    print(f"保存详细误差数据: {error_details_file}")

    # 计算统计信息
    stats = {
        'total_comparisons': total_comparisons,
        'total_satellites': len(common_sats),
        'error_3d': {
            'mean': float(df['error_3d'].mean()),
            'std': float(df['error_3d'].std()),
            'min': float(df['error_3d'].min()),
            'max': float(df['error_3d'].max()),
            'median': float(df['error_3d'].median()),
            'rms': float(np.sqrt((df['error_3d']**2).mean())),
            'percentile_95': float(df['error_3d'].quantile(0.95)),
            'percentile_99': float(df['error_3d'].quantile(0.99))
        },
        'dx': {
            'mean': float(df['dx'].mean()),
            'std': float(df['dx'].std()),
            'rms': float(np.sqrt((df['dx']**2).mean()))
        },
        'dy': {
            'mean': float(df['dy'].mean()),
            'std': float(df['dy'].std()),
            'rms': float(np.sqrt((df['dy']**2).mean()))
        },
        'dz': {
            'mean': float(df['dz'].mean()),
            'std': float(df['dz'].std()),
            'rms': float(np.sqrt((df['dz']**2).mean()))
        }
    }

    # 按卫星统计
    stats['by_satellite'] = {}
    for sat_id in common_sats:
        sat_df = df[df['satellite'] == sat_id]
        if len(sat_df) > 0:
            stats['by_satellite'][sat_id] = {
                'count': len(sat_df),
                'error_3d_mean': float(sat_df['error_3d'].mean()),
                'error_3d_max': float(sat_df['error_3d'].max()),
                'error_3d_rms': float(np.sqrt((sat_df['error_3d']**2).mean()))
            }

    # 保存统计信息
    stats_file = output_path / "error_statistics.json"
    with open(stats_file, 'w', encoding='utf-8') as f:
        json.dump(stats, f, indent=2, ensure_ascii=False)
    print(f"保存统计信息: {stats_file}")

    # 输出统计摘要
    print()
    print("=" * 60)
    print("误差统计摘要")
    print("=" * 60)
    print(f"比较点数: {total_comparisons}")
    print(f"卫星数量: {len(common_sats)}")
    print()
    print("3D 位置误差 (米):")
    print(f"  均值:     {stats['error_3d']['mean']:10.6f}")
    print(f"  标准差:   {stats['error_3d']['std']:10.6f}")
    print(f"  RMS:      {stats['error_3d']['rms']:10.6f}")
    print(f"  最小值:   {stats['error_3d']['min']:10.6f}")
    print(f"  中位数:   {stats['error_3d']['median']:10.6f}")
    print(f"  最大值:   {stats['error_3d']['max']:10.6f}")
    print(f"  95%分位: {stats['error_3d']['percentile_95']:10.6f}")
    print(f"  99%分位: {stats['error_3d']['percentile_99']:10.6f}")
    print()
    print("分量误差 RMS (米):")
    print(f"  X: {stats['dx']['rms']:10.6f}")
    print(f"  Y: {stats['dy']['rms']:10.6f}")
    print(f"  Z: {stats['dz']['rms']:10.6f}")
    print()

    return df, stats


def main():
    # 文件路径
    original_file = "xh/EE/2025122103/ee.txt"
    decoded_file = "xh/EE/2025122103/ee_decoded.txt"
    output_dir = "report/epo_comparison"

    try:
        df, stats = calculate_position_errors(original_file, decoded_file, output_dir)

        print("=" * 60)
        print("分析完成！")
        print("=" * 60)
        print(f"输出目录: {output_dir}")

    except Exception as e:
        print(f"\n错误: {e}")
        import traceback
        traceback.print_exc()
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
