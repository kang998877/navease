# -*- coding: utf-8 -*-
"""
快速解析 bundle 文件，统计 EPO(4047) 与 EPH(1019/1020/1042/1044/1046) 消息数量，
判断是「EPO+EPH 组合」还是「仅 EPH」。
"""
import sys
from pathlib import Path

# EPO: 4047 (KSRTCM)
# EPH: 1019=GPS, 1020=GLONASS, 1042=BDS, 1044=QZSS, 1046=Galileo
EPO_MSG_ID = 4047
EPH_MSG_IDS = {1019, 1020, 1042, 1044, 1046}


def crc24q(data: bytes) -> int:
    crc = 0
    for b in data:
        crc ^= (b << 16)
        for _ in range(8):
            if crc & 0x800000:
                crc = (crc << 1) ^ 0x1864CFB
            else:
                crc = crc << 1
            crc &= 0xFFFFFF
    return crc


def inspect_bundle(bin_path: str) -> dict:
    raw = Path(bin_path).read_bytes()
    n = len(raw)
    counts = {"epo": 0, "eph": 0, "other": 0}
    by_type = {}
    i = 0
    while i + 6 <= n:
        if raw[i] != 0xD3:
            i += 1
            continue
        length = ((raw[i + 1] & 0x03) << 8) | raw[i + 2]
        total = 3 + length + 3
        if i + total > n:
            break
        frame = raw[i : i + total]
        crc_calc = crc24q(frame[:-3])
        crc_recv = (frame[-3] << 16) | (frame[-2] << 8) | frame[-1]
        if crc_calc != crc_recv:
            i += 1
            continue
        msg_id = ((frame[3] << 4) | (frame[4] >> 4)) & 0xFFF
        by_type[msg_id] = by_type.get(msg_id, 0) + 1
        if msg_id == EPO_MSG_ID:
            counts["epo"] += 1
        elif msg_id in EPH_MSG_IDS:
            counts["eph"] += 1
        else:
            counts["other"] += 1
        i += total

    return {
        "file_size": n,
        "counts": counts,
        "by_type": by_type,
        "total": counts["epo"] + counts["eph"] + counts["other"],
    }


def main():
    bin_path = sys.argv[1] if len(sys.argv) > 1 else r"C:\Users\52860\Desktop\kst_rtcm\navease\epo_验证\data\bundle (37).bin"
    if not Path(bin_path).exists():
        print(f"[ERROR] 文件不存在: {bin_path}")
        sys.exit(1)

    r = inspect_bundle(bin_path)
    total = r["total"]
    counts = r["counts"]

    print("=" * 60)
    print(f"bundle 内容分析: {Path(bin_path).name}")
    print("=" * 60)
    print(f"文件大小: {r['file_size']} 字节")
    print(f"有效 RTCM 消息数: {total}")
    print()
    print("按类型统计:")
    print(f"  EPO (4047):     {counts['epo']} 条")
    print(f"  EPH (1019/1042/...): {counts['eph']} 条")
    print(f"  其他:           {counts['other']} 条")
    if r["by_type"]:
        print()
        print("各消息 ID 数量:")
        for mid in sorted(r["by_type"].keys()):
            label = "EPO" if mid == EPO_MSG_ID else ("EPH" if mid in EPH_MSG_IDS else "其他")
            print(f"  {mid} ({label}): {r['by_type'][mid]}")
    print()
    if counts["epo"] > 0 and counts["eph"] > 0:
        print("结论: 组合数据 (EPO + EPH)")
    elif counts["epo"] > 0:
        print("结论: 仅 EPO 数据")
    elif counts["eph"] > 0:
        print("结论: 仅 EPH 数据")
    else:
        print("结论: 无 EPO/EPH 消息或解析未识别")
    print("=" * 60)


if __name__ == "__main__":
    main()
