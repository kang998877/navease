#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试 EPO 解码器

从 JSON 解码为 EE.txt
"""

import sys
from pathlib import Path

# 添加 code 目录到路径
code_dir = Path(__file__).parent
sys.path.insert(0, str(code_dir))

from .epo_decoder import DifferentialDecoder


def main():
    # 输入文件
    json_file = "xh/EE/2025122103/epo_encoded.json"

    # 输出文件
    output_file = "xh/EE/2025122103/ee_decoded.txt"

    # 创建解码器
    decoder = DifferentialDecoder()

    # 解码
    print("=" * 60)
    print("EPO 差分解码器测试")
    print("=" * 60)
    print(f"输入文件: {json_file}")
    print(f"输出文件: {output_file}")
    print()

    try:
        decoder.decode_from_json(json_file, output_file)

        print("\n" + "=" * 60)
        print("解码完成！")
        print("=" * 60)

    except Exception as e:
        print(f"\n错误: {e}")
        import traceback
        traceback.print_exc()
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
