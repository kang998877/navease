# -*- coding: utf-8 -*-
"""
xh_epo_engine_test.py - EE → KSRTCM → EE 完整流程测试

支持两种输入：
  - EE 文件：执行步骤 1（编码为 KSRTCM）+ 步骤 2（解码为 EE）
  - KSRTCM 文件（.bin）：仅执行步骤 2（解码为 EE），跳过步骤 1

quant 配置和 a_ref (nav18_constants) 与 main.py 一致，从 config.py 读取。

用法：
  python xh_epo_engine_test.py --input path/to/EE.txt
  python xh_epo_engine_test.py -i path/to/ksrtcm.bin
  python xh_epo_engine_test.py -i path/to/EE.txt --output-dir ./output
"""
import sys
import argparse
import json
from pathlib import Path
from datetime import datetime

# 添加项目根目录到 Python 路径
project_root = Path(__file__).parent
# kst_rtcm 包结构：D:\navease\kst_rtcm\kst_rtcm\  → 需要将 D:\navease\kst_rtcm\ 添加到路径
kst_rtcm_parent = project_root.parent  # navease 的父目录

sys.path.insert(0, str(kst_rtcm_parent))  # 添加 kst_rtcm 包父目录
sys.path.insert(0, str(project_root))  # 添加 epo_验证 本身

from config import OUTPUT_CONFIG
from core.epo_ksrtcm_processor import EpoKsrtcmProcessor
from core.ksrtcm_decoder import KsrtcmDecoder


def main():
    parser = argparse.ArgumentParser(
        description="EE → KSRTCM → EE 完整流程测试（与 main 使用相同 quant/a_ref 配置）"
    )
    parser.add_argument(
        "--input", "-i", required=True,
        help="输入文件路径：EE 文件(.txt) 或 KSRTCM 文件(.bin)，.bin 时跳过步骤1"
    )
    parser.add_argument(
        "--output-dir", "-o", default=None,
        help="输出目录（默认：输入文件同目录下的 xh_epo_test_output）"
    )
    parser.add_argument(
        "--output-file", default=None,
        help="可选：直接指定输出 EE 文件路径（.txt）。常用于输入为 .bin 时输出到同目录同命名。"
    )
    parser.add_argument(
        "--quant-config", default=None,
        help="量化配置 JSON 路径（默认：使用 config.py 中 epo_ksrtcm.quant_config_json）"
    )
    parser.add_argument(
        "--cfg", default=None,
        help="可选：包含 nav18_constants 的 JSON（Aref/dOMGref），默认使用 config.py 中配置"
    )
    args = parser.parse_args()

    input_path = Path(args.input)
    if not input_path.exists():
        print(f"[ERROR] 输入文件不存在: {input_path}")
        sys.exit(1)

    # 根据扩展名判断：.bin 视为 KSRTCM，否则视为 EE
    is_ksrtcm_input = input_path.suffix.lower() == ".bin"

    # 输出目录：与 main 逻辑一致
    if args.output_dir:
        output_dir = Path(args.output_dir)
    else:
        output_dir = input_path.parent / "xh_epo_test_output"
    output_dir.mkdir(parents=True, exist_ok=True)

    # quant/nav18_constants/data_info 均自动从 xh_epo/ 目录下配置文件加载
    # --quant-config 可覆盖量化配置，--cfg 可覆盖 nav18_constants
    quant_config = args.quant_config or ""

    nav18_constants = None
    if args.cfg:
        cfg_path = Path(args.cfg)
        if cfg_path.exists():
            cfg_obj = json.loads(cfg_path.read_text(encoding="utf-8"))
            nav18_constants = (cfg_obj or {}).get("nav18_constants", None)
            print(f"[INFO] 使用 nav18_constants from: {args.cfg}")

    print("=" * 70)
    print("xh_epo_engine_test: EE → KSRTCM → EE")
    print("=" * 70)
    print(f"  输入文件:   {input_path} ({'KSRTCM' if is_ksrtcm_input else 'EE'})")
    print(f"  输出目录:   {output_dir}")
    print(f"  量化配置:   {quant_config}")
    print()

    timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")

    if is_ksrtcm_input:
        # 输入为 KSRTCM：跳过步骤 1，直接使用输入文件
        ksrtcm_file = input_path
        print("步骤 1: 已跳过（输入为 KSRTCM 文件）")
        print("-" * 70)
        print(f"  使用 KSRTCM: {ksrtcm_file}")
    else:
        # ── 步骤 1：_encode_ee_file 生成 KSRTCM ─────────────────────────────────
        print("步骤 1: _encode_ee_file → 生成 KSRTCM")
        print("-" * 70)

        processor = EpoKsrtcmProcessor(
            quant_config_json=quant_config,
            nav18_constants=nav18_constants,
        )

        sat_bytes_dict = processor._encode_ee_file(str(input_path))
        if not sat_bytes_dict:
            print("[ERROR] 没有成功编码任何卫星数据")
            sys.exit(1)

        sat_ids_sorted = sorted(sat_bytes_dict.keys())
        print(f"  编码完成: {len(sat_ids_sorted)} 颗卫星")

        # 构建 KSRTCM 帧并写入文件
        ksrtcm_file = output_dir / f"epo_4047_{timestamp_str}.bin"

        with open(ksrtcm_file, "wb") as fout:
            for sat_id in sat_ids_sorted:
                epo_bin = sat_bytes_dict[sat_id]
                frames = processor._build_ksrtcm_frames(epo_bin, EpoKsrtcmProcessor.DATA_INFO_DEFAULT)
                for frame in frames:
                    fout.write(frame)

        print(f"  KSRTCM 文件: {ksrtcm_file}")

    # ── 步骤 2：decode_from_ksrtcm 解析 KSRTCM，输出新 EE 文件 ─────────────
    print()
    print("步骤 2: decode_from_ksrtcm → 解析 KSRTCM，输出 EE 文件")
    print("-" * 70)

    if args.output_file:
        output_ee_file = Path(args.output_file)
        output_ee_file.parent.mkdir(parents=True, exist_ok=True)
    else:
        output_ee_file = output_dir / f"EE_decoded_{timestamp_str}.txt"

    decoder = KsrtcmDecoder(
        quant_config_json=quant_config,
        nav18_constants=nav18_constants,
    )

    result = decoder.decode_from_ksrtcm(
        ksrtcm_file=str(ksrtcm_file),
        output_file=str(output_ee_file),
        skip_crc_error=True,
    )

    print(f"  解码完成: {result['num_satellites']} 颗卫星")
    print(f"  输出 EE:  {output_ee_file}")

    print()
    print("=" * 70)
    print("[OK] 流程完成")
    print("=" * 70)
    print(f"  KSRTCM: {ksrtcm_file}")
    print(f"  新 EE:   {output_ee_file}")


if __name__ == "__main__":
    main()
