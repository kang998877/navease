#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试 EPO 差分编码器

基于 xh/EE/2025122103/ee.txt 进行测试
"""

import sys
from pathlib import Path

# 添加 code 目录到路径
code_dir = Path(__file__).parent
sys.path.insert(0, str(code_dir))

from .epo_encoder import DifferentialEncoder
from .epo_data_structures import EPOConfig, OverflowStrategy


def main():
    # 输入文件
    ee_file = "xh/EE/2025122103/ee.txt"

    # 输出目录
    output_dir = "xh/EE/2025122103"

    # 配置
    config = EPOConfig(
        version=1,
        overflow_strategy=OverflowStrategy.REPORT_ERROR,  # 溢出直接跳过该卫星
        byte_alignment=False,
        verbose=True
    )

    # 创建编码器
    encoder = DifferentialEncoder(config)

    # 编码
    print("=" * 60)
    print("EPO 差分编码器测试")
    print("=" * 60)
    print(f"输入文件: {ee_file}")
    print(f"输出目录: {output_dir}")
    print()

    try:
        stats = encoder.encode_from_file(ee_file, output_dir)

        print("\n" + "=" * 60)
        print("编码统计")
        print("=" * 60)
        print(f"卫星数量: {stats['num_satellites']}")
        print(f"原始大小: {stats['original_size_bytes']:,} bytes ({stats['original_size_bytes']/1024:.1f} KB)")
        print(f"压缩大小: {stats['compressed_size_bytes']:,.1f} bytes ({stats['compressed_size_bytes']/1024:.1f} KB)")
        print(f"压缩率: {stats['compression_ratio']:.1f}:1")
        print(f"溢出次数: {stats['overflow_count']}")

        if stats['overflow_count'] > 0:
            print("\n溢出详情（前10个）:")
            for detail in stats['overflow_details'][:10]:
                print(f"  {detail['satellite']} - {detail['parameter']}: "
                      f"value={detail['value']:.3e}, range={detail['range']}")

        print("\n每颗卫星统计（前5个）:")
        for i, (sat_id, sat_stats) in enumerate(list(stats['per_satellite'].items())[:5]):
            print(f"  {sat_id}: {sat_stats['num_epochs']} epochs, "
                  f"{sat_stats['total_bytes']:.1f} bytes")

        print("\n" + "=" * 60)
        print("测试完成！")
        print("=" * 60)

    except Exception as e:
        print(f"\n错误: {e}")
        import traceback
        traceback.print_exc()
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
