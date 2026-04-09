#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
完整的编码-解码测试流程

流程:
1. 读取 EE.txt (预报星历)
2. 编码 + 量化 → 二进制文件
3. 解码 + 反量化 → 新的 EE.txt
4. 比较位置误差

使用方式:
  # 方式1: 作为模块运行 (推荐)
  cd D:\NAVEASY\EPH_CALC
  python -m code.xh_epo.test_full_encode_decode --input "D:\NAVEASY\EPH_CALC\xh\EE\2025122103\EE_raw_new0112.txt"

  # 方式2: 直接运行
  cd D:\NAVEASY\EPH_CALC\code\xh_epo
  python test_full_encode_decode.py --input "D:\NAVEASY\EPH_CALC\xh\EE\2025122103\EE_raw_new0112.txt"
"""

import sys
from pathlib import Path

# 检测运行方式
# __name__ == "__main__" 表示直接运行
# 父目录名为 "xh_epo" 表示在 xh_epo 目录下直接运行
_is_direct_run = (__name__ == "__main__") and (Path(__file__).parent.name == "xh_epo")

# 设置导入路径
_workspace_root = Path(__file__).resolve().parent
while _workspace_root.name and not (_workspace_root / "__init__.py").exists():
    _workspace_root = _workspace_root.parent
_code_dir = _workspace_root / "code"
_xh_epo_dir = _code_dir / "xh_epo"

# 添加必要的路径到 sys.path
if str(_workspace_root) not in sys.path:
    sys.path.insert(0, str(_workspace_root))  # 添加 NAVEASY\EPH_CALC
if str(_code_dir) not in sys.path:
    sys.path.insert(0, str(_code_dir))  # 添加 NAVEASY\EPH_CALC\code

import argparse
import numpy as np
import json
from datetime import timedelta

# 直接运行时使用绝对导入，否则使用相对导入
if _is_direct_run:
    # 直接运行: 使用绝对导入 (从 code 包导入)
    from code.xh_epo.epo_encoder import DifferentialEncoder
    from code.xh_epo.epo_data_structures import EPOConfig
    from code.xh_epo.epo_decoder import BinaryDecoder
    from code.xh_epo.ee_xh_cnav_parser import FlexibleNavParser
    from code.xh_epo.nav18_position_calculator import Nav18PositionCalculator
else:
    # 作为模块运行: 使用相对导入
    from .xh_epo.epo_encoder import DifferentialEncoder
    from .xh_epo.epo_data_structures import EPOConfig
    from .xh_epo.epo_decoder import BinaryDecoder
    from .xh_epo.ee_xh_cnav_parser import FlexibleNavParser
    from .xh_epo.nav18_position_calculator import Nav18PositionCalculator


def main():
    """完整的编码-解码测试"""

    ap = argparse.ArgumentParser(description="完整的 EPO 编码-解码测试（EE -> bin -> EE，并对比位置误差）")
    ap.add_argument("--input", default="xh/EE/2025122103/EE_raw_new0112.txt", help="输入EE文件（建议用 EE_raw.txt 验证）")
    ap.add_argument("--output-dir", default=None, help="输出目录（默认: 输入同目录下 v_claude）")
    ap.add_argument("--decoded-name", default="ee_cld.txt", help="解码输出文件名")
    ap.add_argument("--quant-config", default="",
                    help="量化配置文件路径（默认: 自动使用 xh_epo/quant_cfg.json）")
    ap.add_argument("--cfg", default="xh_ee.json", help="可选：从该JSON读取 nav18_constants（Aref/dOMGref），保证编解码一致")
    args = ap.parse_args()

    input_file = args.input
    in_path = Path(input_file)
    if args.output_dir:
        output_dir = args.output_dir
    else:
        # 避免覆盖你手工替换后的EE导致“自检全0”的误判
        output_dir = str(in_path.parent / "v_claude")
    decoded_file = f"{output_dir}/{args.decoded_name}"

    print("=" * 80)
    print("完整的 EPO 编码-解码测试")
    print("=" * 80)
    print(f"\n输入文件: {input_file}")
    print(f"输出目录: {output_dir}\n")

    # ========== 步骤 1: 编码 ==========
    print("步骤 1: 编码 EE.txt → 二进制文件")
    print("-" * 80)

    config = EPOConfig(
        quant_config_json=args.quant_config,
    )
    # 可选：从 cfg 读取 nav18_constants
    try:
        cfg_path = Path(args.cfg)
        if cfg_path.exists():
            import json as _json
            from nav18_constants_provider import build_provider_from_nav18_constants_section
            cfg_obj = _json.loads(cfg_path.read_text(encoding="utf-8"))
            nav18_section = (cfg_obj or {}).get("nav18_constants", {}) or {}
            config.nav18_constants = build_provider_from_nav18_constants_section(nav18_section)
    except Exception:
        pass
    encoder = DifferentialEncoder(config)

    try:
        stats = encoder.encode_from_file(input_file, output_dir)
        print(f"[OK] 编码成功")
        print(f"  卫星数量: {stats['num_satellites']}")
        print(f"  原始大小: {stats['original_size_bytes']:,} 字节")
        print(f"  压缩大小: {stats['compressed_size_bytes']:,.0f} 字节")
        print(f"  压缩比: {stats['compression_ratio']:.2f}:1")
        print(f"  溢出数量: {stats['overflow_count']}")
        print(f"  二进制溢出: {stats['bin_overflow_count']}")
    except Exception as e:
        print(f"[ERROR] 编码失败: {e}")
        import traceback
        traceback.print_exc()
        return 1

    # ========== 步骤 2: 解码 ==========
    print(f"\n步骤 2: 二进制文件 → 解码为 EE.txt")
    print("-" * 80)

    bin_file = f"{output_dir}/epo_compressed.bin"
    decoder = BinaryDecoder(
        quant_config_json=args.quant_config,
        nav18_constants=config.nav18_constants,
    )

    try:
        decoder.decode_from_binary(bin_file, decoded_file)
        print(f"[OK] 解码成功")
    except Exception as e:
        print(f"[ERROR] 解码失败: {e}")
        import traceback
        traceback.print_exc()
        return 1

    # ========== 步骤 3: 位置误差分析 ==========
    print(f"\n步骤 3: 位置误差分析")
    print("-" * 80)
    print(f'input_file: {input_file}')
    print(f'decoded_file: {decoded_file}')

    # 解析文件
    # 注意：FlexibleNavParser 内部有状态（会缓存/累积解析结果）。
    # 为避免“同一个 parser 连续 parse 两个文件导致数据混在一起”的问题，
    # 这里使用两个独立实例分别解析原始与解码文件。
    parser_orig = FlexibleNavParser()
    nav_orig = parser_orig.parse_file(input_file)
    parser_dec = FlexibleNavParser()
    nav_dec = parser_dec.parse_file(decoded_file)

    print(f"原始文件: {len(nav_orig)} 颗卫星")
    print(f"解码文件: {len(nav_dec)} 颗卫星")

    # 配置常量：统一从 EPOConfig.nav18_constants 读取（保证编码/解码/传播一致）
    calc = Nav18PositionCalculator(constants_provider=config.nav18_constants)

    # 统计位置误差 (toe, toe-4h, toe+4h)
    errors_3d_toe = []
    errors_3d_toe_minus_4h = []
    errors_3d_toe_plus_4h = []

    # 保存中间结果
    intermediate_results = []

    for sat_id in sorted(nav_orig.keys()):
        if sat_id not in nav_dec:
            continue

        recs_orig = nav_orig[sat_id]
        recs_dec = nav_dec[sat_id]

        if len(recs_orig) != len(recs_dec):
            print(f"警告: {sat_id} 历元数量不匹配")
            continue

        for rec_orig, rec_dec in zip(recs_orig, recs_dec):
            try:
                toe = rec_orig.toe

                # 判断 toe 是 datetime 还是数值
                if isinstance(toe, (int, float)):
                    # 如果是数值(秒),直接加减
                    toe_minus_4h = toe - 4 * 3600  # toe - 4小时
                    toe_plus_4h = toe + 4 * 3600   # toe + 4小时
                else:
                    # 如果是 datetime,使用 timedelta
                    toe_minus_4h = toe - timedelta(hours=4)
                    toe_plus_4h = toe + timedelta(hours=4)

                # 计算 toe 时刻
                result_orig_toe = calc.calc(sat_id, rec_orig, toe)
                result_dec_toe = calc.calc(sat_id, rec_dec, toe)

                # 计算 toe - 4h 时刻
                result_orig_minus = calc.calc(sat_id, rec_orig, toe_minus_4h)
                result_dec_minus = calc.calc(sat_id, rec_dec, toe_minus_4h)

                # 计算 toe + 4h 时刻
                result_orig_plus = calc.calc(sat_id, rec_orig, toe_plus_4h)
                result_dec_plus = calc.calc(sat_id, rec_dec, toe_plus_4h)

                # toe 时刻误差
                pos_orig_toe = result_orig_toe.position
                pos_dec_toe = result_dec_toe.position
                dx_toe = pos_dec_toe[0] - pos_orig_toe[0]
                dy_toe = pos_dec_toe[1] - pos_orig_toe[1]
                dz_toe = pos_dec_toe[2] - pos_orig_toe[2]
                error_3d_toe = np.sqrt(dx_toe**2 + dy_toe**2 + dz_toe**2)
                errors_3d_toe.append(error_3d_toe)

                # toe - 4h 时刻误差
                pos_orig_minus = result_orig_minus.position
                pos_dec_minus = result_dec_minus.position
                dx_minus = pos_dec_minus[0] - pos_orig_minus[0]
                dy_minus = pos_dec_minus[1] - pos_orig_minus[1]
                dz_minus = pos_dec_minus[2] - pos_orig_minus[2]
                error_3d_minus = np.sqrt(dx_minus**2 + dy_minus**2 + dz_minus**2)
                errors_3d_toe_minus_4h.append(error_3d_minus)

                # toe + 4h 时刻误差
                pos_orig_plus = result_orig_plus.position
                pos_dec_plus = result_dec_plus.position
                dx_plus = pos_dec_plus[0] - pos_orig_plus[0]
                dy_plus = pos_dec_plus[1] - pos_orig_plus[1]
                dz_plus = pos_dec_plus[2] - pos_orig_plus[2]
                error_3d_plus = np.sqrt(dx_plus**2 + dy_plus**2 + dz_plus**2)
                errors_3d_toe_plus_4h.append(error_3d_plus)

                # 保存中间结果
                # 将 datetime 转换为字符串以便 JSON 序列化
                toe_str = toe.isoformat() if hasattr(toe, 'isoformat') else toe
                toe_minus_str = toe_minus_4h.isoformat() if hasattr(toe_minus_4h, 'isoformat') else toe_minus_4h
                toe_plus_str = toe_plus_4h.isoformat() if hasattr(toe_plus_4h, 'isoformat') else toe_plus_4h

                # 转换位置数据为列表(如果是 numpy 数组)
                def to_list(pos):
                    if hasattr(pos, 'tolist'):
                        return pos.tolist()
                    return list(pos)

                intermediate_results.append({
                    'sat_id': sat_id,
                    'toe': toe_str,
                    'toe_minus_4h': {
                        'time': toe_minus_str,
                        'pos_orig': to_list(pos_orig_minus),
                        'pos_dec': to_list(pos_dec_minus),
                        'error_3d': float(error_3d_minus),
                        'dx': float(dx_minus),
                        'dy': float(dy_minus),
                        'dz': float(dz_minus)
                    },
                    'toe_epoch': {
                        'time': toe_str,
                        'pos_orig': to_list(pos_orig_toe),
                        'pos_dec': to_list(pos_dec_toe),
                        'error_3d': float(error_3d_toe),
                        'dx': float(dx_toe),
                        'dy': float(dy_toe),
                        'dz': float(dz_toe)
                    },
                    'toe_plus_4h': {
                        'time': toe_plus_str,
                        'pos_orig': to_list(pos_orig_plus),
                        'pos_dec': to_list(pos_dec_plus),
                        'error_3d': float(error_3d_plus),
                        'dx': float(dx_plus),
                        'dy': float(dy_plus),
                        'dz': float(dz_plus)
                    }
                })

            except Exception as e:
                print(f"警告: {sat_id} 位置计算失败: {e}")
                continue

    # 保存中间结果到 JSON 文件
    results_file = f"{output_dir}/position_comparison_results.json"
    with open(results_file, 'w', encoding='utf-8') as f:
        json.dump(intermediate_results, f, indent=2, ensure_ascii=False)
    print(f"\n中间结果已保存到: {results_file}")

    # 输出统计
    def print_error_stats(errors, title):
        if errors:
            print(f"\n{title} (样本数: {len(errors)}):")
            print(f"  平均: {np.mean(errors):.3f} m")
            print(f"  中位数: {np.median(errors):.3f} m")
            print(f"  最大: {np.max(errors):.3f} m")
            print(f"  最小: {np.min(errors):.6f} m")
            print(f"  标准差: {np.std(errors):.3f} m")

            # 误差分布
            print(f"\n  误差分布:")
            bins = [0, 0.1, 0.5, 1.0, 2.0, 5.0, 10.0, float('inf')]
            labels = ['<0.1m', '0.1-0.5m', '0.5-1m', '1-2m', '2-5m', '5-10m', '>10m']
            for i in range(len(bins)-1):
                count = sum(1 for e in errors if bins[i] <= e < bins[i+1])
                pct = 100.0 * count / len(errors)
                print(f"    {labels[i]:>10s}: {count:5d} ({pct:5.1f}%)")

    print_error_stats(errors_3d_toe_minus_4h, "位置误差统计 (toe - 4小时)")
    print_error_stats(errors_3d_toe, "位置误差统计 (toe)")
    print_error_stats(errors_3d_toe_plus_4h, "位置误差统计 (toe + 4小时)")

    print("\n" + "=" * 80)
    print("测试完成！")
    print("=" * 80)

    return 0


if __name__ == "__main__":
    sys.exit(main())
