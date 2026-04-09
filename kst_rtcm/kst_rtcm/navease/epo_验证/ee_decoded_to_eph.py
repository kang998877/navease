# -*- coding: utf-8 -*-
"""
将 EPO 解码结果（EE_decoded_*.txt，RINEX 3.04 星历）转为与 RTCM 解析相同的 .eph 格式（JSONL）。

便于与 EPH 解析得到的 .eph 使用同一套对比/查看逻辑。依赖 kst_rtcm 读 RINEX、navease.compare_eph_with_rinex 写 .eph。

用法:
  python ee_decoded_to_eph.py -i "data/xh_epo_test_output/epo/EE_decoded_20260313_145252.txt" -o "data/xh_epo_test_output/epo/EE_decoded_as_eph.eph"
  python ee_decoded_to_eph.py -i "epo/EE_decoded_xxx.txt"
"""
import sys
import os
import json
from pathlib import Path
from datetime import datetime

SCRIPT_DIR = Path(__file__).resolve().parent
NAVEASE_DIR = SCRIPT_DIR.parent
# kst_rtcm 包：目录结构为 navease/kst_rtcm/，需将 navease 的父目录加入路径
PROJECT_ROOT = NAVEASE_DIR  # navease 目录
KST_RTCM_PARENT = NAVEASE_DIR.parent  # kst_rtcm 的父目录

if str(KST_RTCM_PARENT) not in sys.path:
    sys.path.insert(0, str(KST_RTCM_PARENT))  # 添加 kst_rtcm 包的父目录
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))  # 添加 epo_验证 本身

# 与 dl/*.eph 一致的头部（与 compare_eph_with_rinex 一致）
_EPH_HEADER = """# EPO 解码结果 (RINEX 3.04) 转为 .eph 格式
# 源文件: {source_basename}
# 导出时间: {export_time}
# 总计星历数量: {count}
# 格式: JSONL (每行一个JSON对象)
# ========================================
# 字段说明 (GPS/BDS/GAL/QZS 通用):
#   sys      - 系统标识: G=GPS, C=BDS, E=Galileo, J=QZSS, R=GLONASS
#   prn      - 卫星号, 如 G01 E02 C06 J01
#   toe_utc  - 星历参考时刻 (UTC)
#   week     - GPS周 (无 1024 卷绕)
#   toes     - 星历参考时刻 (周内秒)
#   tocs     - 钟差参考时刻 (周内秒)
#   iode     - 星历数据龄期 (与导航电文匹配用)
#   iodc     - 钟差数据龄期 (GPS/QZS有, GAL为null)
#   af0,af1,af2 - 钟差多项式系数 (s, s/s, s/s^2)
#   e        - 轨道偏心率
#   sqrtA,A  - 长半轴平方根(m^0.5)、长半轴(m)
#   i0       - 参考时刻轨道倾角(rad)
#   OMG0     - 参考时刻升交点赤经(rad)
#   omg      - 近点角(rad)
#   M0       - 参考时刻平近点角(rad)
#   OMGd     - 升交点赤经变化率(rad/s)
#   idot     - 轨道倾角变化率(rad/s)
#   crs,crc  - 轨道半径谐波改正(m)
#   cus,cuc  - 纬度幅角谐波改正(rad)
#   cis,cic  - 倾角谐波改正(rad)
#   deln     - 平均角速度改正(rad/s)
#   tgd      - 群时延(秒), GPS L1/L2 或 单频等效
#   svh      - 卫星健康状态 (0=健康)
#   fit      - 拟合区间 (GPS: 0=4h 1=6h)
# ========================================
"""


def load_rinex_eph(rnx_path):
    """用 kst_rtcm 读 RINEX 星历，返回与 .eph 字段对齐的 list of dict。"""
    from kst_rtcm.rinex import rnxdec
    from kst_rtcm.gnss import Nav, uGNSS, sat2prn, sat2id, time2epoch, gpst2utc

    nav = Nav()
    dec = rnxdec()
    dec.decode_nav(str(rnx_path), nav)
    allowed = (uGNSS.GPS, uGNSS.BDS, uGNSS.GAL, uGNSS.QZS)
    out = []
    for eph in nav.eph:
        sys_id, _ = sat2prn(eph.sat)
        if sys_id not in allowed:
            continue
        prn_str = sat2id(eph.sat)
        if prn_str == -1:
            continue
        toe = getattr(eph, "toe", None)
        toe_str = None
        if toe is not None and hasattr(toe, "time") and getattr(toe, "time", 0) != 0:
            try:
                ep = time2epoch(gpst2utc(toe))
                toe_str = f"{ep[0]:04d}-{ep[1]:02d}-{ep[2]:02d} {ep[3]:02d}:{ep[4]:02d}:{int(ep[5]):02d}"
            except Exception:
                toe_str = None
        rec = {
            "sys": prn_str[0],
            "prn": prn_str,
            "toe_utc": toe_str,
            "week": getattr(eph, "week", None),
            "toes": getattr(eph, "toes", None),
            "tocs": getattr(eph, "tocs", None),
            "iode": getattr(eph, "iode", None),
            "iodc": getattr(eph, "iodc", None),
            "af0": getattr(eph, "af0", None),
            "af1": getattr(eph, "af1", None),
            "af2": getattr(eph, "af2", None),
            "e": getattr(eph, "e", None),
            "sqrtA": (getattr(eph, "A", 0) ** 0.5) if getattr(eph, "A", 0) > 0 else None,
            "A": getattr(eph, "A", None),
            "i0": getattr(eph, "i0", None),
            "OMG0": getattr(eph, "OMG0", None),
            "omg": getattr(eph, "omg", None),
            "M0": getattr(eph, "M0", None),
            "OMGd": getattr(eph, "OMGd", None),
            "idot": getattr(eph, "idot", None),
            "crs": getattr(eph, "crs", None),
            "crc": getattr(eph, "crc", None),
            "cus": getattr(eph, "cus", None),
            "cuc": getattr(eph, "cuc", None),
            "cis": getattr(eph, "cis", None),
            "cic": getattr(eph, "cic", None),
            "deln": getattr(eph, "deln", None),
            "tgd": getattr(eph, "tgd", None),
            "tgd_b": getattr(eph, "tgd_b", None),
            "svh": getattr(eph, "svh", None),
            "fit": getattr(eph, "fit", 0),
        }
        out.append(rec)
    return out


def export_to_eph(rinex_list, out_path, source_basename="EE_decoded.txt"):
    """将星历列表写成 .eph JSONL。"""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    export_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    header = _EPH_HEADER.format(
        source_basename=source_basename,
        export_time=export_time,
        count=len(rinex_list),
    )
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(header)
        for rec in rinex_list:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return str(out_path)


def main():
    import argparse
    ap = argparse.ArgumentParser(description="EE_decoded (RINEX 3.04) → .eph JSONL")
    ap.add_argument("-i", "--input", required=True, help="EE_decoded_*.txt 或任意 RINEX 3 星历文件")
    ap.add_argument("-o", "--output", default=None, help="输出 .eph 路径（默认：与输入同目录，文件名 *_as_eph.eph）")
    args = ap.parse_args()

    ee_path = Path(args.input)
    if not ee_path.exists():
        print(f"[ERROR] 文件不存在: {ee_path}")
        sys.exit(1)

    if args.output:
        eph_path = Path(args.output)
    else:
        eph_path = ee_path.parent / (ee_path.stem + "_as_eph.eph")

    print(f"输入 (RINEX): {ee_path}")
    print(f"输出 (.eph): {eph_path}")

    try:
        rinex_list = load_rinex_eph(ee_path)
    except Exception as e:
        print(f"[ERROR] 读取 RINEX 失败: {e}")
        sys.exit(1)

    if not rinex_list:
        print("[WARN] 未解析到任何星历记录")
    else:
        export_to_eph(rinex_list, eph_path, source_basename=ee_path.name)
        print(f"[OK] 已写入 {len(rinex_list)} 条星历 → {eph_path}")
    sys.exit(0)


if __name__ == "__main__":
    main()
