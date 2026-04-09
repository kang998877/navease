#!/usr/bin/env python3
"""
用 BRDC00WRD 标准星历与 Navease 获取的星历做对比。支持 GPS(G)、BDS(C)、Galileo(E)、QZSS(J)，按 (prn, toes)/(prn, iode) 匹配后逐字段比较。

BRDC00WRD_S_20260630000_01D_MN.rnx:
  - 2026063 = 2026 年第 63 天 = 2026-03-04
  - RINEX 3.05 Mixed NAV，来源为 IGS 等站的 RTCM 流汇总，每 15 分钟更新
  - 可作为“参考真值”与 Navease API 下发的星历对比

用法:
  python compare_eph_with_rinex.py [选项]           # 默认：对 dl/ 下全部 .eph 与标准星历对比
  python compare_eph_with_rinex.py [你的.eph文件] [选项]   # 仅对比指定文件

选项:
  --strict    容差设为 0，仅当完全相等才判为一致（用于看是“完全一致”还是“容差内一致”）
  --show-diff 对比结束后打印各字段的实际最大绝对差（便于了解容差设置依据）
  --detail    全部对比模式下同时输出每个文件的「你的行号 / 标准行号」明细表
  --export-rinex [路径]  将标准 RINEX 星历转为与 .eph 相同的 JSONL 格式并写入新文件，默认 dl/BRDC00WRD_eph.eph
  --rinex <路径>        指定标准星历 RINEX 文件（默认 navease/BRDC00WRD_S_20260640000_01D_MN.rnx）
  --output <路径>       将对比结果同时写入该文件（UTF-8），避免终端重定向乱码
"""

import os
import sys
import json
from datetime import datetime

# 项目根及其父目录加入 path，便于从 navease 运行时 import kst_rtcm（包名=项目根文件夹名）
_ROOT = os.path.normpath(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_PARENT = os.path.normpath(os.path.dirname(_ROOT))
for _p in (_PARENT, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

NAVEASE_DIR = os.path.dirname(os.path.abspath(__file__))
# 默认标准星历（可被 --rinex 覆盖）
RINEX_FILE = os.path.join(NAVEASE_DIR, "BRDC00WRD_S_20260640000_01D_MN.rnx")

# 与 dl/*.eph 一致的头部说明（用于导出标准星历为 .eph 格式）
_EPH_HEADER = """# 标准星历 (RINEX) 转为对比用 .eph 格式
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
# BDS 独有: tgd_b - B3 频点群时延(s)
# GAL 独有: dvs   - 数据/信号健康
# ========================================
"""


def export_rinex_to_eph(rinex_list, out_path, source_basename="BRDC00WRD_xxx.rnx",
                        rnx_line_by_toes=None, rnx_line_by_iode=None):
    """将 RINEX 解析得到的星历列表写成与 dl/*.eph 相同格式的 JSONL 文件，便于后续查看与对比。
    若提供 rnx_line_by_toes / rnx_line_by_iode，会同时生成行号对应表文件 *.eph.lines。"""
    out_path = os.path.normpath(os.path.abspath(out_path))
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    export_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    header = _EPH_HEADER.format(
        source_basename=source_basename,
        export_time=export_time,
        count=len(rinex_list),
    )
    header_line_count = len(header.splitlines())
    # 若有行号对应表，先写入说明行，再写数据；第一条数据行号 = 头部行数 + 1（或 +2 若含对应表说明行）
    will_write_line_ref = (rnx_line_by_toes is not None or rnx_line_by_iode is not None)
    first_data_line = header_line_count + 1
    if will_write_line_ref:
        first_data_line += 1

    mapping = []
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(header)
        if will_write_line_ref:
            f.write("# 行号对应表: 见同目录下 {}\n".format(os.path.basename(out_path) + ".lines"))
        for i, rec in enumerate(rinex_list):
            eph_line_no = first_data_line + i
            prn = rec.get("prn") or ""
            toes = rec.get("toes")
            iode = rec.get("iode")
            toe_utc = rec.get("toe_utc") or ""
            rinex_line = None
            if rnx_line_by_toes is not None and toes is not None:
                toes_key = int(toes) if isinstance(toes, (int, float)) else toes
                rinex_line = rnx_line_by_toes.get((prn, toes_key))
            if rinex_line is None and rnx_line_by_iode is not None and iode is not None:
                iode_key = int(iode) if isinstance(iode, (int, float)) else iode
                rinex_line = rnx_line_by_iode.get((prn, iode_key))
            mapping.append((eph_line_no, rinex_line, prn, toe_utc))
            line = json.dumps(rec, ensure_ascii=False)
            f.write(line + "\n")

    # 行号对应表：同目录下 同名.eph.lines
    lines_file = out_path + ".lines"
    if (rnx_line_by_toes is not None or rnx_line_by_iode is not None) and mapping:
        lines_basename = os.path.basename(lines_file)
        with open(lines_file, "w", encoding="utf-8") as f:
            f.write("# 转化格式后的行号对应表：.eph 文件行号 <-> 标准 RINEX 文件行号\n")
            f.write("# 源 RINEX: {}\n".format(source_basename))
            f.write("# 导出 .eph: {}\n".format(os.path.basename(out_path)))
            f.write("#\n")
            f.write("本文件(.eph)行号\tRINEX行号\tPRN\ttoe_utc (UTC)\n")
            for eph_line_no, rinex_line, prn, toe_utc in mapping:
                rnx_str = str(rinex_line) if rinex_line is not None else ""
                f.write("{}\t{}\t{}\t{}\n".format(eph_line_no, rnx_str, prn, toe_utc))

    return out_path


def _rnx_flt(line, c):
    """从 RINEX 数据行取第 c 列浮点（列宽 19，起始偏移 4）。"""
    if c < 0 or len(line) < 19 * (c + 1) + 4:
        return 0.0
    u = line[19 * c + 4 : 19 * (c + 1) + 4]
    if not u or u.isspace():
        return 0.0
    return float(u.replace("D", "E"))


# 支持的星历系统：G=GPS, C=BDS, E=Galileo, J=QZSS（RINEX 3 中均为 8 行/块）
_SUPPORTED_SYS = ("G", "C", "E", "J")


def scan_rinex_eph_line_numbers(rnx_path):
    """
    扫描 RINEX 文件，找出每个星历块（GPS/BDS/GAL/QZSS）的起始行号。
    返回 (prn, toes) -> line_no, (prn, iode) -> line_no。
    每块 8 行：首行 Gxx/Cxx/Exx/Jxx + toc + af0 af1 af2，第 2 行含 iode，第 4 行含 toes。
    """
    by_toes = {}
    by_iode = {}
    with open(rnx_path, "r", encoding="utf-8", errors="replace") as f:
        line_no = 0
        for line in f:
            line_no += 1
            if len(line) < 3 or line[0] not in _SUPPORTED_SYS or not line[1:3].strip().isdigit():
                continue
            # 块首行，如 "G01 2026 ..." / "C19 ..." / "E02 ..." / "J01 ..."
            prn = line[0] + line[1:3].strip().zfill(2)
            try:
                # 读第 2 行 -> iode (第 1 列)
                line1 = next(f, None)
                line_no += 1
                line2 = next(f, None)
                line_no += 1
                line3 = next(f, None)
                line_no += 1
                line4 = next(f, None)
                line_no += 1
                line5 = next(f, None)
                line_no += 1
                line6 = next(f, None)
                line_no += 1
                line7 = next(f, None)
                line_no += 1
                if line1 is None or line3 is None:
                    break
                iode = int(_rnx_flt(line1, 0))
                toes = int(_rnx_flt(line3, 0))
            except (ValueError, StopIteration):
                continue
            block_start = line_no - 7  # 当前 line_no 已加过 7 次，块首行 = line_no - 7
            by_toes[(prn, toes)] = block_start
            by_iode[(prn, iode)] = block_start
    return by_toes, by_iode


def load_rinex_eph(rnx_path):
    """用 kst_rtcm 读 RINEX，保留 GPS/BDS/Galileo/QZSS，返回 list of dict (与 .eph 字段对齐)。"""
    from kst_rtcm.rinex import rnxdec
    from kst_rtcm.gnss import Nav, uGNSS, sat2prn, sat2id, time2epoch, gpst2utc

    nav = Nav()
    dec = rnxdec()
    dec.decode_nav(rnx_path, nav)
    # 只保留 GPS / BDS / Galileo / QZSS（均为 Kepler 轨根，结构一致）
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
        }
        out.append(rec)
    return out


def load_jsonl_eph(eph_path):
    """读 .eph JSONL，返回 list of (文件行号, dict)。行号为该条 JSON 在文件中的行号（从 1 计）。"""
    rows = []
    with open(eph_path, "r", encoding="utf-8") as f:
        for line_no, line in enumerate(f, start=1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            rows.append((line_no, json.loads(line)))
    return rows


def _eph_content_fingerprint(eph_path):
    """用于检测多文件是否内容完全一致：仅对数据行（以 { 开头）做排序后取哈希。"""
    data_lines = []
    with open(eph_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line.startswith("{"):
                data_lines.append(line)
    return hash(tuple(sorted(data_lines)))


def key_eph(rec):
    """匹配键: (prn, toes) 或 (prn, iode)。"""
    prn = rec.get("prn") or ""
    toes = rec.get("toes")
    iode = rec.get("iode")
    return (prn, toes, iode)


def build_index(recs):
    """(prn, toes) -> rec; (prn, iode) -> rec 多个时保留第一个。"""
    by_toes = {}
    by_iode = {}
    for r in recs:
        k = (r.get("prn"), r.get("toes"), r.get("iode"))
        by_toes[(k[0], k[1])] = r
        by_iode[(k[0], k[2])] = r
    return by_toes, by_iode


def get_all_eph_files():
    """返回 dl/ 下全部 .eph 文件路径，按文件名排序。排除标准星历的 .eph 导出（该文件即 RINEX 的格式转换，不参与与标准对比）。"""
    import glob
    dl = os.path.join(NAVEASE_DIR, "dl")
    pat = os.path.join(dl, "*.eph")
    found = glob.glob(pat)
    # 标准星历导出文件：本身就是 RINEX 转的，拿来和 RINEX 比没有意义
    standard_eph_name = "BRDC00WRD_eph.eph"
    found = [p for p in found if os.path.basename(p) != standard_eph_name]
    found.sort(key=os.path.basename)
    return [(i, path) for i, path in enumerate(found)]


# 各系统周数翻转周期（周差为该周期整数倍视为同一周）
# GPS/QZSS: 10-bit 周 → 1024; Galileo: RINEX 常用 1024 与 GPS 对齐; BDS: 13-bit → 8192
WEEK_ROLLOVER = {"G": 1024, "J": 1024, "E": 1024, "C": 8192}


def compare_week(v_ours, v_rnx, sys, tol_abs=0):
    """考虑周翻转的 week 比较：差值为 rollover 的整数倍则判为一致。"""
    if v_ours is None and v_rnx is None:
        return True, None
    if v_ours is None or v_rnx is None:
        return False, f"一方为 None: ours={v_ours} rnx={v_rnx}"
    try:
        a, b = int(float(v_ours)), int(float(v_rnx))
    except (TypeError, ValueError):
        return (v_ours == v_rnx), None
    roll = WEEK_ROLLOVER.get(sys if isinstance(sys, str) else (sys or "G"), 1024)
    # 差值为 roll 的整数倍即同一周
    if (a - b) % roll == 0:
        return True, None
    return False, f"week: ours={a} rnx={b} (rollover={roll})"


def compare_one(name, v_ours, v_rnx, tol_abs, tol_rel=1e-6):
    if v_ours is None and v_rnx is None:
        return True, None
    if v_ours is None or v_rnx is None:
        # 可选字段：一方缺失(None)、另一方为 0 时视为一致（如 tgd_b 在 GPS/GAL/QZSS 中 .eph 无此键而 RINEX 导出为 0.0）
        try:
            other = v_rnx if v_ours is None else v_ours
            if other is not None and float(other) == 0.0:
                return True, None
        except (TypeError, ValueError):
            pass
        return False, f"一方为 None: ours={v_ours} rnx={v_rnx}"
    try:
        a, b = float(v_ours), float(v_rnx)
    except (TypeError, ValueError):
        return (v_ours == v_rnx), None
    if abs(a - b) <= tol_abs:
        return True, None
    if tol_rel and abs(b) > 1e-20 and abs((a - b) / b) <= tol_rel:
        return True, None
    return False, f"{name}: ours={a} rnx={b} diff={a-b}"


def run_compare_one_file(eph_file, rnx_by_toes, rnx_by_iode, rnx_line_by_toes, rnx_line_by_iode,
                         all_fields, tol_rel, use_strict, show_diff, verbose=True, rnx_prn_set=None):
    """
    对单个 .eph 文件与已加载的 RINEX 索引做对比。
    返回 (match_count, diff_count, miss_count, time_mismatch_count, matched_lines, max_diffs, ours_len)。
    matched_lines 每项为 (line_no, prn, toe_utc, status, rinex_line_no, reason)。未找到时 reason 为说明文字；不匹配时 reason 含 "字段: xxx" 及 "原始: name: ours=... rnx=... diff=..." 便于手动对比。
    verbose: 是否打印「未在 RINEX 中找到」等单条差异（批量时设为 False）。
    rnx_prn_set: RINEX 中出现的全部 PRN 集合，用于区分「无该 PRN」与「有 PRN 但历元/IOD 不匹配」。
    """
    ours_list = load_jsonl_eph(eph_file)
    match_count = 0
    miss_count = 0
    diff_count = 0
    time_mismatch_count = 0
    matched_lines = []
    max_diffs = {}
    for line_no, rec in ours_list:
        prn = rec.get("prn")
        toes = rec.get("toes")
        iode = rec.get("iode")
        toe_utc = rec.get("toe_utc") or ""
        rnx_rec = rnx_by_toes.get((prn, toes)) or rnx_by_iode.get((prn, iode))
        rinex_line_no = rnx_line_by_toes.get((prn, toes)) or rnx_line_by_iode.get((prn, iode))
        if rnx_rec is None:
            miss_count += 1
            if rnx_prn_set is not None:
                if prn not in rnx_prn_set:
                    miss_reason = "RINEX中无该PRN"
                else:
                    miss_reason = "RINEX中有该PRN但(prn,toes)与(prn,iode)均无匹配"
            else:
                miss_reason = ""
            matched_lines.append((line_no, prn, toe_utc, "未找到", None, miss_reason))
            if verbose and miss_count <= 3:
                print(f"  未在 RINEX 中找到: {prn} toes={toes} iode={iode} (你的文件第 {line_no} 行)")
            continue
        ok = True
        time_ok = True
        failed_fields = []  # 字段名
        failed_raw = []     # 原始信息 "name: ours=... rnx=... diff=..." 便于手动对比
        sys = (rec.get("sys") or (prn[0] if prn else None))
        for name, tol in all_fields:
            v_ours = rec.get(name)
            v_rnx = rnx_rec.get(name)
            if show_diff and v_ours is not None and v_rnx is not None:
                try:
                    if name == "week" and sys:
                        roll = WEEK_ROLLOVER.get(sys, 1024)
                        a, b = int(float(v_ours)), int(float(v_rnx))
                        diff = (a - b) % roll
                        d = min(diff, (roll - diff) % roll)  # 周翻转下的最小差
                        max_diffs[name] = max(max_diffs.get(name, 0), d)
                    else:
                        d = abs(float(v_ours) - float(v_rnx))
                        max_diffs[name] = max(max_diffs.get(name, 0), d)
                except (TypeError, ValueError):
                    pass
            if name == "week":
                cok, msg = compare_week(v_ours, v_rnx, sys, tol)
            else:
                cok, msg = compare_one(name, v_ours, v_rnx, tol, tol_rel=tol_rel)
            if not cok:
                ok = False
                failed_fields.append(name)
                if msg:
                    failed_raw.append(msg)
                if name in ("week", "toes"):
                    time_ok = False
                if verbose and diff_count < 5:
                    print(f"  不匹配 {prn} (第 {line_no} 行): {msg}")
        if not time_ok:
            time_mismatch_count += 1
        if ok:
            match_count += 1
            matched_lines.append((line_no, prn, toe_utc, "一致", rinex_line_no, None))
        else:
            diff_count += 1
            # 先写字段名，再写原始 ours/rnx/diff 便于手动对比
            mismatch_reason = "字段: " + ", ".join(failed_fields) if failed_fields else None
            if failed_raw:
                mismatch_reason = (mismatch_reason or "") + " | 原始: " + " | ".join(failed_raw)
            matched_lines.append((line_no, prn, toe_utc, "不匹配", rinex_line_no, mismatch_reason))
    return (match_count, diff_count, miss_count, time_mismatch_count,
            matched_lines, max_diffs, len(ours_list))


def main():
    argv = [a for a in sys.argv[1:] if a.startswith("--")]
    # 排除 --rinex / --output 的取值，避免被当作 .eph 文件
    args = []
    skip_next = False
    for a in sys.argv[1:]:
        if skip_next:
            skip_next = False
            continue
        if a.startswith("--"):
            if a in ("--rinex", "--output", "--dir"):
                skip_next = True
            continue
        args.append(a)
    # 可选：指定标准星历 RINEX 文件（默认 BRDC00WRD_S_20260640000_01D_MN.rnx）
    rinex_file = RINEX_FILE
    for i, a in enumerate(argv):
        if a == "--rinex" and i + 1 < len(sys.argv):
            next_arg = sys.argv[sys.argv.index(a) + 1]
            if not next_arg.startswith("--"):
                rinex_file = os.path.normpath(os.path.abspath(next_arg))
                break
        if a.startswith("--rinex="):
            rinex_file = os.path.normpath(os.path.abspath(a.split("=", 1)[1].strip()))
            break
    use_strict = "--strict" in argv
    show_diff = "--show-diff" in argv
    show_detail = "--detail" in argv
    output_path = None
    for a in argv:
        if a == "--output" and argv.index(a) + 1 < len(sys.argv):
            idx = sys.argv.index("--output")
            if idx + 1 < len(sys.argv) and not sys.argv[idx + 1].startswith("--"):
                output_path = os.path.normpath(os.path.abspath(sys.argv[idx + 1]))
                break
        if a.startswith("--output="):
            output_path = os.path.normpath(os.path.abspath(a.split("=", 1)[1].strip()))
            break
    export_rinex = any(a.startswith("--export-rinex") for a in argv)
    export_rinex_path = None
    if export_rinex:
        for a in argv:
            if a.startswith("--export-rinex="):
                export_rinex_path = a.split("=", 1)[1].strip()
                break
        if not export_rinex_path:
            export_rinex_path = os.path.join(NAVEASE_DIR, "dl", "BRDC00WRD_eph.eph")
        else:
            export_rinex_path = os.path.normpath(os.path.abspath(export_rinex_path))
    # --dir <目录>：对该目录下全部 .eph 与同目录或指定的标准星历对比，结果写入目录内 compare_result.txt
    dir_path = None

    # 默认：单文件对比（非批处理）。后续分支若进入批处理会显式置 True。
    batch_all = False

    for i, a in enumerate(sys.argv[1:], 1):
        if a == "--dir" and i < len(sys.argv) - 1 and not sys.argv[i + 1].startswith("--"):
            dir_path = os.path.normpath(os.path.abspath(sys.argv[i + 1]))
            break
        if a.startswith("--dir="):
            dir_path = os.path.normpath(os.path.abspath(a.split("=", 1)[1].strip()))
            break
    if dir_path and os.path.isdir(dir_path):
        import glob
        eph_pat = os.path.join(dir_path, "*.eph")
        found = glob.glob(eph_pat)
        found = [p for p in found if os.path.basename(p) != "BRDC00WRD_eph.eph"]
        found.sort(key=os.path.basename)
        eph_files = [(i, p) for i, p in enumerate(found, 1)]
        if not eph_files:
            print(f"未找到目录下 .eph 文件: {dir_path}")
            return 1
        if not os.path.isfile(rinex_file) or (os.path.dirname(rinex_file) != dir_path):
            rnx_in_dir = glob.glob(os.path.join(dir_path, "*.rnx")) + glob.glob(os.path.join(dir_path, "*.rnxn"))
            if rnx_in_dir:
                rinex_file = os.path.normpath(rnx_in_dir[0])
        if output_path is None:
            output_path = os.path.join(dir_path, "compare_result.txt")
        batch_all = True
        eph_file = None
    elif (not args or args[0].lower() in ("0-7", "all")) and not (dir_path and os.path.isdir(dir_path)):
        # 无参数或参数为 0-7/all：对 dl/ 下全部 .eph 对比
        batch_all = True
        eph_files = get_all_eph_files()
        if not eph_files:
            print("未找到 dl/ 下 .eph 文件")
            return 1
        eph_file = None
    elif args and len(args) > 1 and not (dir_path and os.path.isdir(dir_path)):
        eph_files = []
        for i, p in enumerate(args, 1):
            path = os.path.normpath(os.path.abspath(p))
            if not os.path.isfile(path):
                path = os.path.join(NAVEASE_DIR, "dl", os.path.basename(p))
            if os.path.isfile(path):
                eph_files.append((i, path))
        if not eph_files:
            print("未找到任何有效的 .eph 文件")
            return 1
        batch_all = True
        eph_file = None
    else:
        eph_files = []
        eph_file = args[0] if args else None
        if eph_file:
            if not os.path.isfile(eph_file):
                eph_file = os.path.join(NAVEASE_DIR, "dl", os.path.basename(eph_file))
            if not os.path.isfile(eph_file):
                print(f"未找到 .eph 文件: {args[0]}")
                return 1
            eph_file = os.path.normpath(os.path.abspath(eph_file))
    if not os.path.isfile(rinex_file):
        print(f"未找到 RINEX 文件: {rinex_file}")
        return 1

    # 可选：将后续所有 print 同时写入文件（UTF-8），避免终端重定向乱码
    real_stdout = sys.stdout
    out_file = None
    if output_path:
        out_file = open(output_path, "w", encoding="utf-8")
        class _Tee:
            def __init__(self, stream, f):
                self._stream, self._file = stream, f
            def write(self, s):
                self._stream.write(s)
                self._file.write(s)
            def flush(self):
                self._stream.flush()
                self._file.flush()
        sys.stdout = _Tee(real_stdout, out_file)

    rinex_list = load_rinex_eph(rinex_file)
    rnx_line_by_toes, rnx_line_by_iode = scan_rinex_eph_line_numbers(rinex_file)
    try:
        _run_compare(
            rinex_file, rinex_list, rnx_line_by_toes, rnx_line_by_iode,
            export_rinex, export_rinex_path,
            batch_all, eph_files, eph_file,
            use_strict, show_diff, show_detail,
            argv, args,
        )
        return 0
    finally:
        if out_file is not None:
            sys.stdout = real_stdout
            out_file.close()
            print(f"对比结果已写入（UTF-8）: {output_path}", file=real_stdout)


def _run_compare(rinex_file, rinex_list, rnx_line_by_toes, rnx_line_by_iode,
                 export_rinex, export_rinex_path,
                 batch_all, eph_files, eph_file,
                 use_strict, show_diff, show_detail, argv, args):
    """对比逻辑主体（便于在 main 中包一层 tee 写文件）。"""
    if export_rinex:
        written = export_rinex_to_eph(
            rinex_list,
            export_rinex_path,
            source_basename=os.path.basename(rinex_file),
            rnx_line_by_toes=rnx_line_by_toes,
            rnx_line_by_iode=rnx_line_by_iode,
        )
        print(f"已将标准星历转为 .eph 格式并写入: {written}")
        print(f"  条数: {len(rinex_list)} (GPS+BDS+GAL+QZSS)")
        lines_file = written + ".lines"
        if os.path.isfile(lines_file):
            print(f"  行号对应表: {lines_file}")
        print()

    print("=" * 60)
    print("星历对比：Navease .eph vs BRDC00WRD RINEX")
    print("=" * 60)
    print(f"  RINEX: {rinex_file}")
    if batch_all:
        print(f"  你的:  dl/ 下全部 .eph 共 {len(eph_files)} 个文件")
    else:
        print(f"  你的:  {eph_file}")
    print()

    rnx_by_toes, rnx_by_iode = build_index(rinex_list)
    rnx_prn_set = set(r.get("prn") for r in rinex_list if r.get("prn"))

    time_fields = [("week", 0), ("toes", 0)]
    fields = [
        ("af0", 1e-8), ("af1", 5e-14), ("e", 1e-10), ("sqrtA", 1e-6),
        ("i0", 1e-10), ("OMG0", 1e-10), ("omg", 1e-10), ("M0", 1e-10),
        ("OMGd", 1e-12), ("idot", 1e-12), ("crs", 1e-4), ("crc", 1e-4),
        ("cus", 1e-10), ("cuc", 1e-10), ("cis", 1e-10), ("cic", 1e-10),
        ("deln", 1e-12), ("tgd", 1e-10), ("tgd_b", 1e-10),
    ]
    all_fields = time_fields + fields
    if use_strict:
        all_fields = [(f[0], 0.0) for f in all_fields]
    tol_rel = 0.0 if use_strict else 1e-6

    if batch_all:
        print(f"  RINEX 中星历条数(GPS+BDS+GAL+QZSS): {len(rinex_list)}")
        if use_strict:
            print("  模式: --strict（容差=0）")
        print()
        print("  [序号] 文件名                               | 一致 | 不匹配 | 未找到 | 时间")
        print("  " + "-" * 68)
        all_max_diffs = {}
        batch_results = []
        for idx, path in eph_files:
            match_count, diff_count, miss_count, time_mismatch_count, ml, max_diffs, ours_len = run_compare_one_file(
                path, rnx_by_toes, rnx_by_iode, rnx_line_by_toes, rnx_line_by_iode,
                all_fields, tol_rel, use_strict, show_diff, verbose=False, rnx_prn_set=rnx_prn_set)
            time_ok = "一致" if time_mismatch_count == 0 else "不一致"
            name = os.path.basename(path)
            batch_results.append((name, match_count, diff_count, miss_count, ml))
            print(f"  [{idx}]     {name:38s} | {match_count:4d} | {diff_count:4d} | {miss_count:6d} | {time_ok}")
            if show_diff and max_diffs:
                for k, v in max_diffs.items():
                    all_max_diffs[k] = max(all_max_diffs.get(k, 0), v)
            # 有不匹配时始终打印不匹配条目的原始信息（便于手动对比）；--detail 时再打印完整明细表
            if diff_count > 0 and ml:
                diff_rows = [m for m in ml if m[3] == "不匹配"]
                for m in diff_rows:
                    line_no, prn, toe_utc, status, rinex_ln, reason = m[0], m[1], m[2], m[3], m[4], m[5] if len(m) > 5 else None
                    toe_short = (toe_utc[:19] if toe_utc else "")[:22]
                    rnx_str = str(rinex_ln) if rinex_ln is not None else "-"
                    print(f"        不匹配: 行{line_no} | RINEX行{rnx_str} | {prn} | {toe_short} | {reason or '-'}")
            if show_detail and ml:
                line_nos = sorted(set(m[0] for m in ml))
                rinex_line_nos = sorted(set(m[4] for m in ml if m[4] is not None))
                print(f"       你的 .eph 行号: {line_nos}")
                print(f"       标准 RINEX 行号: {rinex_line_nos}")
                miss_items = [m for m in ml if m[3] == "未找到"]
                if miss_items:
                    n_no_prn = sum(1 for m in miss_items if len(m) > 5 and m[5] == "RINEX中无该PRN")
                    n_epoch = sum(1 for m in miss_items if len(m) > 5 and m[5] == "RINEX中有该PRN但(prn,toes)与(prn,iode)均无匹配")
                    print(f"       未找到说明: 共 {len(miss_items)} 条。RINEX中无该PRN: {n_no_prn} 条；RINEX中有该PRN但历元/IOD不匹配: {n_epoch} 条。")
                print("       你的行号 | 标准行号 | PRN  | toe_utc (UTC)        | 结果   | 说明")
                print("       " + "-" * 78)
                for m in sorted(ml, key=lambda x: x[0]):
                    line_no, prn, toe_utc, status, rinex_ln, reason = m[0], m[1], m[2], m[3], m[4], m[5] if len(m) > 5 else None
                    toe_short = (toe_utc[:19] if toe_utc else "")[:22].ljust(22)
                    rnx_str = str(rinex_ln) if rinex_ln is not None else "-"
                    reason_str = (reason or "-")
                    print(f"       {line_no:7d} | {rnx_str:>7s} | {prn:4s} | {toe_short} | {status:6s} | {reason_str}")
                print()
        print("  " + "-" * 68)
        # 多文件时检测是否内容完全一致（如多位置测试却收到同一份数据）
        if len(eph_files) > 1:
            try:
                fps = [_eph_content_fingerprint(path) for _, path in eph_files]
                if len(set(fps)) == 1:
                    print()
                    print("[注意] 本批多个 .eph 文件内容完全一致，可能为同一份数据被多次下发，未按位置/时间区分。")
                    print()
            except Exception:
                pass
        if show_diff and all_max_diffs:
            print()
            print("各字段在全部文件中的实际最大绝对差")
            print("-" * 60)
            for name in sorted(all_max_diffs.keys()):
                print(f"  {name:8s}: max|diff| = {all_max_diffs[name]:.6e}")
        # 结论：按系统汇总（从每条记录的 PRN 推断系统，支持单系统文件与组合文件）
        def _prn_to_system(prn):
            if not prn:
                return None
            c = (prn.strip() or "").upper()
            if c.startswith("G"):
                return "GPS"
            if c.startswith("C"):
                return "BDS"
            if c.startswith("E"):
                return "Galileo"
            if c.startswith("J"):
                return "QZSS"
            return None

        sys_names = ("BDS", "GPS", "Galileo", "QZSS")
        sys_totals = {s: [0, 0, 0] for s in sys_names}
        for name, match_count, diff_count, miss_count, ml in batch_results:
            if ml:
                for m in ml:
                    line_no, prn, toe_utc, status, rinex_ln, miss_reason = m[0], m[1], m[2], m[3], m[4], m[5] if len(m) > 5 else None
                    sys_key = _prn_to_system(prn)
                    if sys_key is not None:
                        if status == "一致":
                            sys_totals[sys_key][0] += 1
                        elif status == "不匹配":
                            sys_totals[sys_key][1] += 1
                        elif status == "未找到":
                            sys_totals[sys_key][2] += 1
            else:
                # 无 ml 时按文件名回退（单系统文件）
                for s in sys_names:
                    if s in name:
                        sys_totals[s][0] += match_count
                        sys_totals[s][1] += diff_count
                        sys_totals[s][2] += miss_count
                        break
        print()
        print("结论")
        print("-" * 60)
        print("  各文件统计")
        print("  系统          一致    不匹配  未找到")
        print("  " + "-" * 44)
        for s in sys_names:
            m, d, miss = sys_totals[s]
            ok_str = "全部" if (d == 0 and miss == 0) else str(m)
            print(f"  {s:<14} {ok_str:<8} {d:<8} {miss}")
        print("  " + "-" * 44)
        n_files = len(batch_results)
        total_diff = sum(r[2] for r in batch_results)
        total_miss = sum(r[3] for r in batch_results)
        if total_diff == 0 and total_miss == 0:
            print(f"  {n_files} 个文件中：一致 共 100%，不匹配 与 未找到 均为 0；时间(week/toes) 均一致。各字段最大绝对差已写入报告末尾。")
            if show_detail:
                print("  完整明细见上表。")
        else:
            total_match = sum(r[1] for r in batch_results)
            print(f"  {n_files} 个文件中：一致 共 {total_match} 条，不匹配 {total_diff} 条，未找到 {total_miss} 条。各字段最大绝对差已写入报告末尾。")
            if total_diff > 0:
                print("  不匹配条目的原始信息（ours/rnx/diff）已在上方列出，便于手动对比。")
            if show_detail:
                print("  完整明细表见上表。")
        print("=" * 60)
        return 0

    # 单文件模式
    print(f"  RINEX 中星历条数(GPS+BDS+GAL+QZSS): {len(rinex_list)}")
    ours_list = load_jsonl_eph(eph_file)
    print(f"  你的 .eph 条数:        {len(ours_list)}")
    if use_strict:
        print("  模式: --strict（容差=0，仅完全相等判为一致）")
    print()

    match_count, diff_count, miss_count, time_mismatch_count, matched_lines, max_diffs, _ = run_compare_one_file(
        eph_file, rnx_by_toes, rnx_by_iode, rnx_line_by_toes, rnx_line_by_iode,
        all_fields, tol_rel, use_strict, show_diff, verbose=True, rnx_prn_set=rnx_prn_set)

    print()
    print("你使用的星历数据（逐条对比结果）")
    print("-" * 60)
    print(f"  你的文件: {os.path.abspath(eph_file)}")
    print(f"  标准星历: {os.path.abspath(rinex_file)}")
    line_nos = [m[0] for m in matched_lines]
    rinex_line_nos = [m[4] for m in matched_lines if m[4] is not None]
    if line_nos:
        line_nos.sort()
        print(f"  你的 .eph 行号: {line_nos}")
        if rinex_line_nos:
            rinex_line_nos_sorted = sorted(set(rinex_line_nos))
            print(f"  标准 RINEX 对应行号: {rinex_line_nos_sorted}")
        miss_items = [m for m in matched_lines if m[3] == "未找到"]
        if miss_items:
            n_no_prn = sum(1 for m in miss_items if len(m) > 5 and m[5] == "RINEX中无该PRN")
            n_epoch = sum(1 for m in miss_items if len(m) > 5 and m[5] == "RINEX中有该PRN但(prn,toes)与(prn,iode)均无匹配")
            print(f"  未找到说明: 共 {len(miss_items)} 条。RINEX中无该PRN: {n_no_prn} 条；RINEX中有该PRN但历元/IOD不匹配: {n_epoch} 条。")
        print()
        print("  你的行号 | 标准行号 | PRN  | toe_utc (UTC)        | 结果   | 说明")
        print("  " + "-" * 78)
        for m in sorted(matched_lines, key=lambda x: x[0]):
            line_no, prn, toe_utc, status, rinex_ln = m[0], m[1], m[2], m[3], m[4]
            reason = m[5] if len(m) > 5 else None
            toe_short = (toe_utc[:19] if toe_utc else "")[:22].ljust(22)
            rnx_str = str(rinex_ln) if rinex_ln is not None else "-"
            reason_str = (reason or "-")
            print(f"  {line_no:7d} | {rnx_str:>7s} | {prn:4s} | {toe_short} | {status:6s} | {reason_str}")
    else:
        print("  （无数据时此处为空）")
    print()
    print("汇总")
    print("-" * 60)
    print(f"  匹配且参数一致: {match_count}")
    print(f"  找到但数据不匹配: {diff_count}")
    print(f"  RINEX 中未找到: {miss_count}")
    if match_count + diff_count > 0:
        if time_mismatch_count == 0:
            print("  时间(week/toes): 一致（星历参考时刻与标准星历相同）")
        else:
            print(f"  时间(week/toes): 有 {time_mismatch_count} 条与标准星历不一致")
    if use_strict:
        if diff_count == 0 and match_count > 0:
            print("  结论: 容差=0 下仍全部一致 → 数值完全一致（无容差）")
        elif diff_count > 0:
            print("  结论: 容差=0 下不匹配 → 平时“一致”属于容差内一致")
    if show_diff and max_diffs:
        print()
        print("各字段实际最大绝对差（本次对比中出现的）")
        print("-" * 60)
        for name in sorted(max_diffs.keys()):
            print(f"  {name:8s}: max|diff| = {max_diffs[name]:.6e}")
        print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
