# -*- coding: utf-8 -*-
"""
极端位置测试结果：解析文件夹内 .bin → .eph，再与同目录标准星历对比，输出结果到 compare_result.txt。

文件夹内需包含：
  - 极端位置测试下载的 .bin 文件（或已解析好的 .eph）
  - 标准星历 .rnx / .rnxn（至少一个）

用法:
  python run_extreme_location_compare.py "dl/3.13极端位置测试"
  python run_extreme_location_compare.py "path/to/your_folder"
  python run_extreme_location_compare.py "path/to/folder" --no-parse   # 已有 .eph 时跳过解析
"""
import os
import sys
import glob
import subprocess

_NAVEASE_DIR = os.path.dirname(os.path.abspath(__file__))
if _NAVEASE_DIR not in sys.path:
    sys.path.insert(0, _NAVEASE_DIR)


def main():
    import argparse
    ap = argparse.ArgumentParser(
        description="解析极端位置文件夹内 .bin 为 .eph，并与标准星历对比，输出 compare_result.txt"
    )
    ap.add_argument(
        "folder",
        nargs="?",
        default=os.path.join(_NAVEASE_DIR, "dl", "3.13极端位置测试"),
        help="存放极端位置测试结果及标准星历的目录（默认: dl/3.13极端位置测试）",
    )
    ap.add_argument(
        "--no-parse",
        action="store_true",
        help="跳过 .bin 解析，仅对已有 .eph 做对比",
    )
    args = ap.parse_args()

    folder = os.path.normpath(os.path.abspath(args.folder))
    if not os.path.isdir(folder):
        print(f"[ERROR] 目录不存在: {folder}")
        sys.exit(1)

    # 1) 解析目录下所有 .bin → .eph（除非 --no-parse）
    if not args.no_parse:
        bins = glob.glob(os.path.join(folder, "*.bin"))
        if bins:
            print("=" * 60)
            print("步骤 1: 解析 .bin → .eph")
            print("=" * 60)
            from api_tests import _parse_bin_to_eph_rtcm3
            for b in sorted(bins):
                _parse_bin_to_eph_rtcm3(b)
        else:
            print("目录下无 .bin 文件，跳过解析。")
    else:
        print("已指定 --no-parse，跳过 .bin 解析。")

    # 2) 检查是否有 .eph 和标准星历
    eph_list = glob.glob(os.path.join(folder, "*.eph"))
    eph_list = [p for p in eph_list if os.path.basename(p) != "BRDC00WRD_eph.eph"]
    rnx_list = glob.glob(os.path.join(folder, "*.rnx")) + glob.glob(os.path.join(folder, "*.rnxn"))
    if not eph_list:
        print(f"[ERROR] 目录下无 .eph 文件: {folder}")
        sys.exit(1)
    if not rnx_list:
        print(f"[WARN] 目录下无标准星历 .rnx/.rnxn，将使用脚本默认 RINEX（若存在）。")

    # 3) 调用 compare_eph_with_rinex --dir <folder>，结果写入 folder/compare_result.txt
    compare_script = os.path.join(_NAVEASE_DIR, "compare_eph_with_rinex.py")
    out_file = os.path.join(folder, "compare_result.txt")
    cmd = [
        sys.executable,
        compare_script,
        "--dir", folder,
        "--output", out_file,
    ]
    print()
    print("=" * 60)
    print("步骤 2: 与标准星历对比")
    print("=" * 60)
    print(f"  目录: {folder}")
    print(f"  .eph 数量: {len(eph_list)}")
    print(f"  结果文件: {out_file}")
    print()
    rc = subprocess.run(cmd, cwd=_NAVEASE_DIR)
    if rc.returncode == 0:
        print(f"\n[OK] 对比完成，结果已写入: {out_file}")
    sys.exit(rc.returncode)


if __name__ == "__main__":
    main()
