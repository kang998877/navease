#!/usr/bin/env python3
"""
一键清除 dl 和 range_dl 目录下的所有文件。

用法:
  python clear_dl_dirs.py        # 直接清除
  python clear_dl_dirs.py -y     # 跳过确认
"""

import os
import sys

_NAVEASE_DIR = os.path.dirname(os.path.abspath(__file__))
DL_DIR = os.path.join(_NAVEASE_DIR, "dl")
RANGE_DL_DIR = os.path.join(_NAVEASE_DIR, "range_dl")


def clear_dir(directory):
    """删除目录下所有文件，保留目录本身。返回删除的文件数。"""
    if not os.path.isdir(directory):
        return 0
    count = 0
    for name in os.listdir(directory):
        path = os.path.join(directory, name)
        if os.path.isfile(path):
            try:
                os.remove(path)
                count += 1
            except OSError as e:
                print(f"  删除失败: {path} -> {e}")
    return count


def main():
    skip_confirm = "-y" in sys.argv or "--yes" in sys.argv
    total = 0
    for label, d in [("dl", DL_DIR), ("range_dl", RANGE_DL_DIR)]:
        if os.path.isdir(d):
            n = len([f for f in os.listdir(d) if os.path.isfile(os.path.join(d, f))])
            total += n
        else:
            n = 0
        print(f"  {label}: {d}  ({n} 个文件)")

    if total == 0:
        print("无需清除，两目录均为空。")
        return 0

    if not skip_confirm:
        r = input(f"\n确认删除以上共 {total} 个文件? (y/n): ").strip().lower()
        if r != "y" and r != "yes":
            print("已取消。")
            return 0

    print()
    c1 = clear_dir(DL_DIR)
    c2 = clear_dir(RANGE_DL_DIR)
    print(f"已清除: dl {c1} 个, range_dl {c2} 个")
    return 0


if __name__ == "__main__":
    sys.exit(main())
