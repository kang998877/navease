# -*- coding: utf-8 -*-
"""
解析「组合 EPO+EPH」bundle (36).bin，用现有 xh_epo 解码流程输出到 xh_epo_test_output。

bundle 为 RTCM 流（含 EPH 与 4047 EPO）；KsrtcmDecoder 只处理 4047 帧并解码为 EE 文本。

用法：
  python run_bundle36_to_xh_epo_output.py
  python run_bundle36_to_xh_epo_output.py -i "path/to/bundle (36).bin"
  python run_bundle36_to_xh_epo_output.py -i "path/to/bundle (36).bin" -o xh_epo_test_output
"""
import sys
import subprocess
from pathlib import Path

# 默认路径：均在 epo_验证 目录内
SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_BUNDLE = SCRIPT_DIR / "data" / "bundle (36).bin"
DEFAULT_OUTPUT_DIR = SCRIPT_DIR / "data" / "xh_epo_test_output"


def main():
    import argparse
    ap = argparse.ArgumentParser(
        description="解析 bundle (36).bin（组合 EPO+EPH）→ xh_epo_test_output"
    )
    ap.add_argument(
        "-i", "--input",
        default=str(DEFAULT_BUNDLE.resolve()),
        help=f"bundle 文件路径（默认: {DEFAULT_BUNDLE}）"
    )
    ap.add_argument(
        "-o", "--output-dir",
        default=str(DEFAULT_OUTPUT_DIR),
        help="输出目录（默认: epo_验证/data/xh_epo_test_output）"
    )
    args = ap.parse_args()

    bundle_path = Path(args.input)
    if not bundle_path.exists():
        print(f"[ERROR] 输入文件不存在: {bundle_path}")
        print(f"  请将 bundle (36).bin 放到 epo_验证/data/ 下，或使用 -i 指定路径")
        sys.exit(1)

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"输入: {bundle_path}")
    print(f"输出目录: {out_dir}")
    print()

    # 调用现有 xh_epo_engine_test：.bin 仅执行步骤 2（decode_from_ksrtcm → EE_decoded_*.txt）
    engine_script = SCRIPT_DIR / "xh_epo_engine_test.py"
    cmd = [
        sys.executable,
        str(engine_script),
        "--input", str(bundle_path),
        "--output-dir", str(out_dir),
    ]
    rc = subprocess.run(cmd, cwd=str(SCRIPT_DIR))
    sys.exit(rc.returncode)


if __name__ == "__main__":
    main()
