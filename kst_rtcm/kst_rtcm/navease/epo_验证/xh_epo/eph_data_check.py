#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
对比 eph dump（例如 eph/eph_147.txt）与广播星历（RINEX3 的 *MN*.rnx）内容一致性。

一致标准（以“同 toe”为准）：
- 同一颗卫星（PRN一致）
- 同 toe（toe 周内秒一致；week 允许 1024 周模糊度：仅 GPS/BDS 启用，Galileo 不启用）
- dump 中出现的字段，与 RINEX 中对应字段一致（按容差比较）

注意：
- dump 里的 week 对不同系统可能是“各自系统周”（BDS/GAL 常见小于 2000）；
  RINEX 的 week 字段在不同产品里可能写成 GPS week 或系统 week。
  本脚本会做“epoch-offset 归一化”为 GPS week 以便匹配：
  - BDS: gps_week = bds_week + 1356（当 week < 2000 认为是 BDS week）
  - GAL: gps_week = gal_week + 1024（当 week < 2000 认为是 GAL week）

默认不生成任何新文件，只输出到控制台。
"""

from __future__ import annotations

import argparse
import contextlib
import math
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta, date
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Iterable


@dataclass(frozen=True)
class DumpEph:
    sat_id: str  # e.g. G01/C01/E01
    system: str  # 'G'/'C'/'E'
    toe_week: int
    toe_sow: float
    toc_sow: float

    af0: float
    af1: float
    af2: float

    sqrt_a: float
    e: float
    i0: float
    omega0: float
    omega_dot: float
    omega: float
    M0: float
    dn: float
    idot: float
    cuc: float
    cus: float
    crc: float
    crs: float
    cic: float
    cis: float
    iodc: int
    iode2: int
    iode3: int
    hlth: int


@dataclass(frozen=True)
class RnxEph:
    sat_id: str
    system: str  # 'G'/'C'/'E'
    toe_week: int
    toe_sow: float

    af0: float
    af1: float
    af2: float

    sqrt_a: float
    e: float
    i0: float
    omega0: float
    omega_dot: float
    omega: float
    M0: float
    dn: float
    idot: float
    cuc: float
    cus: float
    crc: float
    crs: float
    cic: float
    cis: float
    iodc: int
    iode: int
    svh: int
    tgd: float


DEFAULT_TOL = {
    # 按 dump 打印精度设置的保守容差（主要为避免格式化截断导致的误报）
    "af0": 1e-7,
    "af1": 5e-14,
    "af2": 1e-18,
    "sqrt_a": 5e-5,
    "e": 5e-6,
    "i0": 5e-6,
    "omega0": 5e-9,
    "omega_dot": 5e-12,
    "omega": 5e-9,
    "M0": 5e-9,
    "dn": 5e-12,
    "idot": 5e-12,
    "cuc": 5e-9,
    "cus": 5e-9,
    "crc": 5e-9,
    "crs": 5e-9,
    "cic": 5e-12,
    "cis": 5e-12,
    "tgd": 5e-9,
}


_DUMP_HDR_RE = re.compile(
    r"^0x[0-9A-Fa-f]+\s+\d+\s+\((?P<section>GPS_EPH|BDS_EPH|GAL_EPH)\)\s+\d+:\s*(?P<rest>.*)$"
)
_DUMP_KV_RE = re.compile(r"(?P<k>[A-Za-z0-9_]+)=\s*(?P<v>[+\-]?\d+(?:\.\d+)?(?:e[+\-]?\d+)?)")


def _system_from_section(section: str) -> str:
    if section == "GPS_EPH":
        return "G"
    if section == "BDS_EPH":
        return "C"
    if section == "GAL_EPH":
        return "E"
    return "?"


def _svid_to_prn(system: str, svid: int) -> int:
    # 依据 dump 文件中观测到的编码方式做映射：
    # - GPS: svid == PRN (1..32)
    # - BDS: svid 161.. -> C01.. (PRN = svid - 160)
    # - Galileo: svid 98.. -> E02.. (PRN = svid - 96)
    if system == "G":
        return svid
    if system == "C":
        return svid - 160 if svid >= 160 else svid
    if system == "E":
        return svid - 96 if svid >= 96 else svid
    return svid


def _format_sat_id(system: str, prn: int) -> str:
    return f"{system}{prn:02d}"


def parse_dump_file(path: Path) -> List[DumpEph]:
    items: List[DumpEph] = []
    with path.open("r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line or not line.startswith("0x"):
                continue
            mh = _DUMP_HDR_RE.match(line)
            if not mh:
                continue

            section = mh.group("section")
            system = _system_from_section(section)

            kv = {m.group("k"): m.group("v") for m in _DUMP_KV_RE.finditer(mh.group("rest"))}
            if "svid" not in kv or "wk" not in kv or "toe" not in kv or "toc" not in kv:
                continue

            svid = int(float(kv.get("svid", "0")))
            prn = _svid_to_prn(system, svid)
            sat_id = _format_sat_id(system, prn)

            items.append(
                DumpEph(
                    sat_id=sat_id,
                    system=system,
                    toe_week=int(float(kv.get("wk", "0"))),
                    toc_sow=float(kv.get("toc", "0")),
                    toe_sow=float(kv.get("toe", "0")),
                    af0=float(kv.get("af0", "0")),
                    af1=float(kv.get("af1", "0")),
                    af2=float(kv.get("af2", "0")),
                    sqrt_a=float(kv.get("sqrtA", "0")),
                    e=float(kv.get("ecc", "0")),
                    i0=float(kv.get("i0", "0")),
                    omega0=float(kv.get("omg0", "0")),
                    omega_dot=float(kv.get("omgDot", "0")),
                    omega=float(kv.get("w", "0")),
                    M0=float(kv.get("M0", "0")),
                    dn=float(kv.get("dn", "0")),
                    idot=float(kv.get("idot", "0")),
                    cuc=float(kv.get("cuc", "0")),
                    cus=float(kv.get("cus", "0")),
                    crc=float(kv.get("crc", "0")),
                    crs=float(kv.get("crs", "0")),
                    cic=float(kv.get("cic", "0")),
                    cis=float(kv.get("cis", "0")),
                    iodc=int(float(kv.get("iodc", "0"))),
                    iode2=int(float(kv.get("iode2", "0"))),
                    iode3=int(float(kv.get("iode3", "0"))),
                    hlth=int(float(kv.get("hlth", "0"))),
                )
            )

    return items


_RNX_WEEK_RE = re.compile(r"\s(?P<week>\d+)\s+TIME SYSTEM CORR")


def _to_gps_week(system: str, week: int) -> int:
    """
    把“系统周”归一化为 GPS week，便于跨产品匹配。
    - 若 week >= 2000，认为已是 GPS week（或至少是“完整周号”），不做 offset。
    - 若 week < 2000：
      - BDS(C): +1356
      - GAL(E): +1024
      - GPS(G): 若 week < 1024，则 +2048（用户确认的规则）
    """
    if week >= 2000:
        return week
    if system == "G" and week < 1024:
        return week + 2048
    if system == "C":
        return week + 1356
    if system == "E":
        return week + 1024
    return week


def _read_rnx_header_week(path: Path) -> Optional[int]:
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as f:
            for _ in range(250):  # header 通常不长
                ln = f.readline()
                if not ln:
                    break
                if "END OF HEADER" in ln:
                    break
                m = _RNX_WEEK_RE.search(ln)
                if m:
                    return int(m.group("week"))
    except Exception:
        return None
    return None


def pick_best_mn_rnx(sp3_dir: Path, dump_items: List[DumpEph]) -> Optional[Path]:
    """
    在 sp3/ 下选一个最可能匹配 dump 时间的 *MN*.rnx：
    - 优先用 dump 中 GPS 的 week（归一化后）作为参考
    - 用 RINEX header 的 TIME SYSTEM CORR week 做距离匹配
    """
    candidates = list(sp3_dir.rglob("*MN*.rnx"))
    if not candidates:
        return None

    # 参考周：优先用 GPS，其次用任意系统归一化后的周
    ref_weeks: List[int] = []
    for d in dump_items:
        ref_weeks.append(_to_gps_week(d.system, d.toe_week))
    if not ref_weeks:
        return None
    ref_week = sorted(ref_weeks)[len(ref_weeks) // 2]

    best: Optional[Path] = None
    best_score = float("inf")
    for p in candidates:
        w = _read_rnx_header_week(p)
        if w is None:
            continue
        # 对 1024 周模糊度做一个小窗口展开（避免 dump 周可能是取模周）
        score = min(abs((ref_week + k * 1024) - w) for k in range(-3, 4))
        if score < best_score:
            best_score = score
            best = p
    return best


_RNX_YDOY_RE = re.compile(r"_([0-9]{7})0000_01D_.*MN.*\.rnx$", re.IGNORECASE)


def _parse_year_doy_from_path(p: Path) -> Optional[Tuple[int, int]]:
    """
    从 BRDM00DLR_S_20251860000_01D_MN.rnx 这种文件名解析 (year, doy)。
    """
    m = _RNX_YDOY_RE.search(str(p).replace("\\", "/"))
    if not m:
        return None
    y_doy = m.group(1)
    y = int(y_doy[:4])
    doy = int(y_doy[4:])
    if not (1 <= doy <= 366):
        return None
    return y, doy


def _doy_to_date(y: int, doy: int) -> date:
    return date(y, 1, 1) + timedelta(days=doy - 1)


def _gps_datetime_from_week_tow(week: int, tow: float) -> datetime:
    epoch = datetime(1980, 1, 6, tzinfo=timezone.utc)
    return epoch + timedelta(seconds=week * 604800 + tow)


def _bds_datetime_from_week_tow(week: int, tow: float) -> datetime:
    epoch = datetime(2006, 1, 1, tzinfo=timezone.utc)
    return epoch + timedelta(seconds=week * 604800 + tow)


def _gal_datetime_from_week_tow(week: int, tow: float) -> datetime:
    epoch = datetime(1999, 8, 22, tzinfo=timezone.utc)
    return epoch + timedelta(seconds=week * 604800 + tow)


def _year_doy_str_from_gps_week_tow(gps_week: int, tow: float) -> str:
    """把 GPS week+tow 转换为 YYYY-DOY 字符串（UTC）。"""
    dt = _gps_datetime_from_week_tow(gps_week, tow)
    y = dt.year
    doy = int(dt.strftime("%j"))
    return f"{y}-{doy:03d}"


def _resolve_week_1024(raw_week: int, ref_week: int) -> int:
    """把 raw_week 通过 +k*1024 调整到最接近 ref_week。"""
    k = int(round((ref_week - raw_week) / 1024.0))
    return raw_week + k * 1024


def dump_time_window_utc(dump_items: List[DumpEph]) -> Tuple[datetime, datetime, datetime]:
    """
    根据 dump 的 week/toe 估计 UTC 时间窗口（start, mid, end）。
    规则：
    - GPS(G) / BDS(C)：允许 1024 周解模糊（用 dump 中已出现的最大“可信周”做参照）
    - GAL(E)：不做 1024 周解模糊（按用户要求）
    """
    # 参考周：优先用 dump 中 GPS 的最大周（>2000），否则用 dump 中归一化后的最大 GPS 周
    gps_weeks = [d.toe_week for d in dump_items if d.system == "G" and d.toe_week >= 2000]
    gps_ref = max(gps_weeks) if gps_weeks else None

    # 若没有 >2000 的 GPS 周，尝试用归一化到 GPS week 的最大周作为参考
    if gps_ref is None:
        gps_ref = max(_to_gps_week(d.system, d.toe_week) for d in dump_items)

    times: List[datetime] = []
    for d in dump_items:
        w = int(d.toe_week)
        if d.system == "G":
            if w < 2000:
                w = _resolve_week_1024(w, gps_ref)
            times.append(_gps_datetime_from_week_tow(w, d.toe_sow))
        elif d.system == "C":
            # BDS 周一般 <2000，转成 GPS 周后与 gps_ref 对齐（用于判断是否需要 1024 解模糊）
            gps_w = _to_gps_week("C", w)
            if gps_w < 2000:
                gps_w = _resolve_week_1024(gps_w, gps_ref)
                # 反推回 BDS 周（保持 tow 不变，仅用于日期估计）
                w = gps_w - 1356
            times.append(_bds_datetime_from_week_tow(w, d.toe_sow))
        elif d.system == "E":
            # Galileo 不做 1024 周解模糊
            times.append(_gal_datetime_from_week_tow(w, d.toe_sow))

    if not times:
        now = datetime.now(tz=timezone.utc)
        return now, now, now

    times.sort()
    start = times[0]
    end = times[-1]
    mid = times[len(times) // 2]
    return start, mid, end


def list_candidate_mn_rnx(sp3_dir: Path, dump_items: List[DumpEph], limit: int = 5) -> List[Path]:
    """
    基于 dump 时间（按日期）在 sp3/ 下挑选候选 MN.rnx 文件（<=limit）。
    """
    start, mid, end = dump_time_window_utc(dump_items)
    mid_day = mid.date()

    candidates = list(sp3_dir.rglob("*MN*.rnx"))
    scored: List[Tuple[int, Path]] = []
    for p in candidates:
        yd = _parse_year_doy_from_path(p)
        if not yd:
            continue
        d = _doy_to_date(*yd)
        score = abs((d - mid_day).days)
        scored.append((score, p))

    scored.sort(key=lambda x: (x[0], str(x[1])))
    return [p for _, p in scored[: max(1, limit)]]


def _epoch_for_system(system: str, week: int) -> datetime:
    # 用于必要时的时间转换（本脚本对齐以 toe_week/toe_sow 为准）
    if system == "C" and week < 2000:
        return datetime(2006, 1, 1, tzinfo=timezone.utc)
    if system == "E" and week < 2000:
        return datetime(1999, 8, 22, tzinfo=timezone.utc)
    return datetime(1980, 1, 6, tzinfo=timezone.utc)


def _parse_sci(s: str) -> float:
    s = s.strip()
    if not s:
        return 0.0
    s = s.replace("D", "E").replace("d", "e")
    try:
        return float(s)
    except ValueError:
        return 0.0


def _parse_4fields(line: str) -> List[float]:
    # RINEX 3 NAV：每行从第 5 列开始，每 19 字符一个字段，最多 4 个
    out: List[float] = []
    for i in range(4):
        start = 4 + i * 19
        end = start + 19
        if start >= len(line):
            break
        out.append(_parse_sci(line[start:end]))
    return out


def parse_mn_rnx_gce(path: Path, systems: Tuple[str, ...] = ("G", "C", "E")) -> List[RnxEph]:
    """
    解析多系统 MN.rnx（RINEX3）并仅提取 G/C/E 的广播星历字段。
    关键点：不同系统记录行数不同（例如 GLONASS/SBAS 常为 4 行），必须正确跳过，否则会错位。
    """
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    data_start = 0
    for i, ln in enumerate(lines):
        if "END OF HEADER" in ln:
            data_start = i + 1
            break

    out: List[RnxEph] = []
    i = data_start
    while i < len(lines):
        ln0 = lines[i]
        if not ln0.strip():
            i += 1
            continue

        sat_id = ln0[:3].strip()
        if len(sat_id) < 2:
            i += 1
            continue

        sys = sat_id[0]
        # 记录行数：按常见 RINEX3 规则处理
        if sys in ("G", "E", "C", "J", "I"):
            n = 8
        elif sys in ("R", "S"):
            n = 4
        else:
            n = 8

        if i + n > len(lines):
            break

        if sys not in systems:
            i += n
            continue

        blk = lines[i : i + 8]
        # 第一行：钟差
        af0 = _parse_sci(blk[0][23:42])
        af1 = _parse_sci(blk[0][42:61])
        af2 = _parse_sci(blk[0][61:80])

        # 第2行（BROADCAST ORBIT - 1）：IODE, Crs, Delta_n, M0
        f1 = _parse_4fields(blk[1])
        iode = int(round(f1[0])) if len(f1) > 0 else 0
        crs = f1[1] if len(f1) > 1 else 0.0
        dn = f1[2] if len(f1) > 2 else 0.0
        M0 = f1[3] if len(f1) > 3 else 0.0

        # 第3行（BROADCAST ORBIT - 2）：Cuc, e, Cus, sqrtA
        f2 = _parse_4fields(blk[2])
        cuc = f2[0] if len(f2) > 0 else 0.0
        e = f2[1] if len(f2) > 1 else 0.0
        cus = f2[2] if len(f2) > 2 else 0.0
        sqrt_a = f2[3] if len(f2) > 3 else 0.0

        # 第4行（BROADCAST ORBIT - 3）：Toe, Cic, Omega0, Cis
        f3 = _parse_4fields(blk[3])
        toe_sow = f3[0] if len(f3) > 0 else 0.0
        cic = f3[1] if len(f3) > 1 else 0.0
        omega0 = f3[2] if len(f3) > 2 else 0.0
        cis = f3[3] if len(f3) > 3 else 0.0

        # 第5行（BROADCAST ORBIT - 4）：i0, Crc, omega, OmegaDot
        f4 = _parse_4fields(blk[4])
        i0_val = f4[0] if len(f4) > 0 else 0.0
        crc = f4[1] if len(f4) > 1 else 0.0
        omega = f4[2] if len(f4) > 2 else 0.0
        omega_dot = f4[3] if len(f4) > 3 else 0.0

        # 第6行（BROADCAST ORBIT - 5）：IDOT, Codes_L2, Week, ...
        f5 = _parse_4fields(blk[5])
        idot = f5[0] if len(f5) > 0 else 0.0
        toe_week = int(round(f5[2])) if len(f5) > 2 else 0

        # 第7行（BROADCAST ORBIT - 6）：SV_accuracy, SV_health, TGD, IODC
        f6 = _parse_4fields(blk[6])
        svh = int(round(f6[1])) if len(f6) > 1 else 0
        tgd = f6[2] if len(f6) > 2 else 0.0
        iodc = int(round(f6[3])) if len(f6) > 3 else 0

        out.append(
            RnxEph(
                sat_id=sat_id,
                system=sys,
                toe_week=toe_week,
                toe_sow=toe_sow,
                af0=af0,
                af1=af1,
                af2=af2,
                sqrt_a=sqrt_a,
                e=e,
                i0=i0_val,
                omega0=omega0,
                omega_dot=omega_dot,
                omega=omega,
                M0=M0,
                dn=dn,
                idot=idot,
                cuc=cuc,
                cus=cus,
                crc=crc,
                crs=crs,
                cic=cic,
                cis=cis,
                iodc=iodc,
                iode=iode,
                svh=svh,
                tgd=tgd,
            )
        )

        i += n

    return out


def week_equal_with_ambiguity(system: str, w1: int, w2: int, modulo: int) -> bool:
    if modulo <= 0:
        return w1 == w2
    # Galileo 不做 1024 周模糊度
    if system == "E":
        return w1 == w2
    return (w1 - w2) % modulo == 0


def build_rnx_index_for_dump(
    rnx_path: Path,
    dump_items: List[DumpEph],
    systems: Tuple[str, ...] = ("G", "C", "E"),
) -> Dict[str, Dict[int, List[RnxEph]]]:
    """
    为了避免解析整份 MN.rnx 导致耗时过长，这里只为 dump 涉及的卫星/TOE 构建索引：
    返回：sat_id -> toe_sow_round -> list[RnxEph]
    """
    target_sats = {d.sat_id for d in dump_items}
    target_sows = {int(round(d.toe_sow)) for d in dump_items}

    idx: Dict[str, Dict[int, List[RnxEph]]] = {}

    # 流式读文件：跳过 header 后逐条解析 record block
    with rnx_path.open("r", encoding="utf-8", errors="ignore") as f:
        # skip header
        for ln in f:
            if "END OF HEADER" in ln:
                break

        while True:
            ln0 = f.readline()
            if not ln0:
                break
            if not ln0.strip():
                continue

            sat_id = ln0[:3].strip()
            if len(sat_id) < 2:
                continue
            sys = sat_id[0]

            # 记录行数：按常见 RINEX3 规则处理
            if sys in ("G", "E", "C", "J", "I"):
                n = 8
            elif sys in ("R", "S"):
                n = 4
            else:
                n = 8

            blk = [ln0.rstrip("\n")]
            for _ in range(n - 1):
                ln = f.readline()
                if not ln:
                    break
                blk.append(ln.rstrip("\n"))
            if len(blk) < n:
                break

            if sys not in systems:
                continue
            if sat_id not in target_sats:
                continue

            # 需要 toe_sow 做过滤：先快速取 toe_sow（第4行第1字段）
            # 仅对 8 行格式的系统做 G/C/E 解析
            if n != 8:
                continue
            f3 = _parse_4fields(blk[3])
            toe_sow = f3[0] if len(f3) > 0 else 0.0
            sow_key = int(round(toe_sow))
            if sow_key not in target_sows:
                continue

            # 解析完整字段
            af0 = _parse_sci(blk[0][23:42])
            af1 = _parse_sci(blk[0][42:61])
            af2 = _parse_sci(blk[0][61:80])

            f1 = _parse_4fields(blk[1])
            iode = int(round(f1[0])) if len(f1) > 0 else 0
            crs = f1[1] if len(f1) > 1 else 0.0
            dn = f1[2] if len(f1) > 2 else 0.0
            M0 = f1[3] if len(f1) > 3 else 0.0

            f2 = _parse_4fields(blk[2])
            cuc = f2[0] if len(f2) > 0 else 0.0
            e = f2[1] if len(f2) > 1 else 0.0
            cus = f2[2] if len(f2) > 2 else 0.0
            sqrt_a = f2[3] if len(f2) > 3 else 0.0

            cic = f3[1] if len(f3) > 1 else 0.0
            omega0 = f3[2] if len(f3) > 2 else 0.0
            cis = f3[3] if len(f3) > 3 else 0.0

            f4 = _parse_4fields(blk[4])
            i0_val = f4[0] if len(f4) > 0 else 0.0
            crc = f4[1] if len(f4) > 1 else 0.0
            omega = f4[2] if len(f4) > 2 else 0.0
            omega_dot = f4[3] if len(f4) > 3 else 0.0

            f5 = _parse_4fields(blk[5])
            idot = f5[0] if len(f5) > 0 else 0.0
            toe_week = int(round(f5[2])) if len(f5) > 2 else 0

            f6 = _parse_4fields(blk[6])
            svh = int(round(f6[1])) if len(f6) > 1 else 0
            tgd = f6[2] if len(f6) > 2 else 0.0
            iodc = int(round(f6[3])) if len(f6) > 3 else 0

            rec = RnxEph(
                sat_id=sat_id,
                system=sys,
                toe_week=toe_week,
                toe_sow=toe_sow,
                af0=af0,
                af1=af1,
                af2=af2,
                sqrt_a=sqrt_a,
                e=e,
                i0=i0_val,
                omega0=omega0,
                omega_dot=omega_dot,
                omega=omega,
                M0=M0,
                dn=dn,
                idot=idot,
                cuc=cuc,
                cus=cus,
                crc=crc,
                crs=crs,
                cic=cic,
                cis=cis,
                iodc=iodc,
                iode=iode,
                svh=svh,
                tgd=tgd,
            )

            idx.setdefault(sat_id, {}).setdefault(sow_key, []).append(rec)

    return idx


def find_mn_rnx_by_doy(sp3_dir: Path, year: int, doys: Iterable[int]) -> List[Path]:
    """
    根据 year + doy（年积日）在 sp3/ 下查找 BRDM.._YYYYDDD0000_01D_MN*.rnx 文件。
    支持带变体的文件名，例如 *_MN_no_sbas_no_gln.rnx。
    """
    out: List[Path] = []
    seen = set()
    for doy in doys:
        key = f"{year}{int(doy):03d}"
        # 既兼容 post_2025DDD/ 目录，也兼容任何子目录
        pattern = f"*_{key}0000_01D_*MN*.rnx"
        for p in sp3_dir.rglob(pattern):
            if p in seen:
                continue
            seen.add(p)
            out.append(p)
    # 稳定排序：先按文件名，再按路径
    out.sort(key=lambda p: (p.name, str(p)))
    return out


def merge_rnx_indexes(indexes: List[Dict[str, Dict[int, List[RnxEph]]]]) -> Dict[str, Dict[int, List[RnxEph]]]:
    merged: Dict[str, Dict[int, List[RnxEph]]] = {}
    for idx in indexes:
        for sat_id, sow_map in idx.items():
            tgt_sow_map = merged.setdefault(sat_id, {})
            for sow_key, recs in sow_map.items():
                tgt_sow_map.setdefault(sow_key, []).extend(recs)
    return merged


def _float_equal(a: float, b: float, atol: float) -> bool:
    if math.isnan(a) or math.isnan(b):
        return False
    return abs(a - b) <= atol


def compare_one(
    dump: DumpEph,
    rinex: RnxEph,
    tol: Dict[str, float],
) -> List[str]:
    """返回不一致字段列表（为空则认为一致）。"""
    diffs: List[str] = []
    if not _float_equal(dump.af0, rinex.af0, tol["af0"]):
        diffs.append(f"af0 dump={dump.af0:.12g} rnx={rinex.af0:.12g}")
    if not _float_equal(dump.af1, rinex.af1, tol["af1"]):
        diffs.append(f"af1 dump={dump.af1:.12g} rnx={rinex.af1:.12g}")
    if not _float_equal(dump.af2, rinex.af2, tol["af2"]):
        diffs.append(f"af2 dump={dump.af2:.12g} rnx={rinex.af2:.12g}")

    if not _float_equal(dump.sqrt_a, rinex.sqrt_a, tol["sqrt_a"]):
        diffs.append(f"sqrtA dump={dump.sqrt_a:.12g} rnx={rinex.sqrt_a:.12g}")
    if not _float_equal(dump.e, rinex.e, tol["e"]):
        diffs.append(f"e dump={dump.e:.12g} rnx={rinex.e:.12g}")
    if not _float_equal(dump.i0, rinex.i0, tol["i0"]):
        diffs.append(f"i0 dump={dump.i0:.12g} rnx={rinex.i0:.12g}")
    if not _float_equal(dump.omega0, rinex.omega0, tol["omega0"]):
        diffs.append(f"omega0 dump={dump.omega0:.12g} rnx={rinex.omega0:.12g}")
    if not _float_equal(dump.omega_dot, rinex.omega_dot, tol["omega_dot"]):
        diffs.append(f"omegaDot dump={dump.omega_dot:.12g} rnx={rinex.omega_dot:.12g}")

    # 额外字段（eph_147.txt 提供）
    if not _float_equal(dump.omega, rinex.omega, tol["omega"]):
        diffs.append(f"omega(w) dump={dump.omega:.12g} rnx={rinex.omega:.12g}")
    if not _float_equal(dump.M0, rinex.M0, tol["M0"]):
        diffs.append(f"M0 dump={dump.M0:.12g} rnx={rinex.M0:.12g}")
    if not _float_equal(dump.dn, rinex.dn, tol["dn"]):
        diffs.append(f"dn dump={dump.dn:.12g} rnx={rinex.dn:.12g}")
    if not _float_equal(dump.idot, rinex.idot, tol["idot"]):
        diffs.append(f"idot dump={dump.idot:.12g} rnx={rinex.idot:.12g}")
    if not _float_equal(dump.cuc, rinex.cuc, tol["cuc"]):
        diffs.append(f"cuc dump={dump.cuc:.12g} rnx={rinex.cuc:.12g}")
    if not _float_equal(dump.cus, rinex.cus, tol["cus"]):
        diffs.append(f"cus dump={dump.cus:.12g} rnx={rinex.cus:.12g}")
    if not _float_equal(dump.crc, rinex.crc, tol["crc"]):
        diffs.append(f"crc dump={dump.crc:.12g} rnx={rinex.crc:.12g}")
    if not _float_equal(dump.crs, rinex.crs, tol["crs"]):
        diffs.append(f"crs dump={dump.crs:.12g} rnx={rinex.crs:.12g}")
    if not _float_equal(dump.cic, rinex.cic, tol["cic"]):
        diffs.append(f"cic dump={dump.cic:.12g} rnx={rinex.cic:.12g}")
    if not _float_equal(dump.cis, rinex.cis, tol["cis"]):
        diffs.append(f"cis dump={dump.cis:.12g} rnx={rinex.cis:.12g}")

    # 整数类字段
    if dump.iodc and rinex.iodc and dump.iodc != rinex.iodc:
        diffs.append(f"iodc dump={dump.iodc} rnx={rinex.iodc}")
    if dump.hlth != rinex.svh:
        diffs.append(f"svh/hlth dump={dump.hlth} rnx={rinex.svh}")
    # iode：dump 可能有 iode2/iode3，优先用 iode3（若为0则回退 iode2）
    # dump_iode = dump.iode3 if dump.iode3 else dump.iode2
    dump_iode = dump.iode2
    if dump_iode and rinex.iode and dump_iode != rinex.iode:
        diffs.append(f"iode dump={dump_iode} rnx={rinex.iode}")

    return diffs


def main() -> int:
    ap = argparse.ArgumentParser(description="对比 eph dump 与广播星历(MN.rnx)")
    ap.add_argument(
        "--dump",
        default="",
        help="dump 文件路径（默认优先 eph/eph_147.txt，其次 eph/ephemeris_dump.txt）",
    )
    ap.add_argument(
        "--rnx",
        default="",
        help="MN.rnx 文件路径；不填则自动在 sp3/ 下选最新的 *MN*.rnx",
    )
    ap.add_argument(
        "--rnx-doy",
        nargs="+",
        type=int,
        default=None,
        help="指定多个年积日(DDD)，在 sp3/ 下自动收集对应日期的 *MN*.rnx 一起参与匹配（例如：--rnx-doy 183 184 185 186 152）",
    )
    ap.add_argument(
        "--rnx-year",
        type=int,
        default=0,
        help="与 --rnx-doy 配合使用的年份（默认从 dump 时间窗口的 mid 年份推断）",
    )
    ap.add_argument(
        "--sp3-dir",
        default="sp3",
        help="用于自动查找 MN.rnx 的目录（默认 sp3）",
    )
    ap.add_argument(
        "--week-mod",
        type=int,
        default=1024,
        help="weeknum 模糊度模数（默认 1024；设为 0 表示不启用模糊度）",
    )
    ap.add_argument(
        "--max-mismatch",
        type=int,
        default=30,
        help="最多打印多少条不一致明细（默认 30）",
    )
    ap.add_argument(
        "--max-no-match",
        type=int,
        default=200,
        help="最多打印多少条未匹配(no match)明细（默认 200；设为 0 不打印）",
    )
    ap.add_argument(
        "--list-rnx",
        action="store_true",
        help="仅根据 dump 的 week/toe 在 sp3 目录列出候选 MN.rnx（<=5个），不做比对",
    )
    ap.add_argument(
        "--exclude-gal",
        action="store_true",
        help="排除 Galileo(E) 系统（dump/RINEX 均不参与匹配）",
    )
    ap.add_argument(
        "--out",
        default="",
        help="输出结果文件路径；不填则在当前目录生成 cpm_result_YYYYMMDD_HHMMSS.txt",
    )
    args = ap.parse_args()

    # 输出文件：默认当前目录 + 时间戳
    out_path = Path(args.out) if args.out else Path.cwd() / f"cpm_result_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with out_path.open("w", encoding="utf-8") as out_f:
        out_f.write(f"[INFO] 输出文件: {out_path}\n")
        out_f.write(f"[INFO] 生成时间: {datetime.now()}\n\n")

        # 将脚本所有 print 输出重定向到文件（包括错误信息）
        with contextlib.redirect_stdout(out_f), contextlib.redirect_stderr(out_f):
            rc = _run(args)

    # 控制台提示文件位置（不打扰文件内容）
    print(f"[INFO] 结果已输出到: {out_path}")
    return rc


def _run(args) -> int:
    """主逻辑：所有 print 输出会被 main() 重定向到结果文件。"""
    # 默认 dump 路径
    if not args.dump:
        if (Path("eph") / "eph_147.txt").exists():
            args.dump = str(Path("eph") / "eph_147.txt")
        else:
            args.dump = str(Path("eph") / "ephemeris_dump.txt")

    dump_path = Path(args.dump)
    if not dump_path.exists():
        print(f"[ERROR] dump 文件不存在: {dump_path}")
        return 2

    dump_items = parse_dump_file(dump_path)
    if args.exclude_gal:
        dump_items = [d for d in dump_items if d.system != "E"]
    print(f"[INFO] dump 解析到 {len(dump_items)} 条 EPH 打印记录: {dump_path}")
    if args.exclude_gal:
        print("[INFO] 已启用 --exclude-gal：本次将排除 Galileo(E)")

    if not dump_items:
        print("[ERROR] dump 解析结果为空（可能是过滤后为空），无法继续。")
        return 2

    if args.list_rnx:
        cand = list_candidate_mn_rnx(Path(args.sp3_dir), dump_items, limit=5)
        start, mid, end = dump_time_window_utc(dump_items)
        print("[INFO] dump 时间窗口(UTC):")
        print(f"  start: {start}")
        print(f"  mid  : {mid}")
        print(f"  end  : {end}")
        print("[INFO] 候选 MN.rnx（按日期接近排序，最多 5 个）：")
        for p in cand:
            yd = _parse_year_doy_from_path(p)
            if yd:
                d = _doy_to_date(*yd)
                print(f"  - {p}  ({d.isoformat()})")
            else:
                print(f"  - {p}")
        return 0

    rnx_paths: List[Path] = []
    if args.rnx:
        p = Path(args.rnx)
        if not p.exists():
            print(f"[ERROR] 指定的 MN.rnx 不存在: {p}")
            return 2
        rnx_paths = [p]
    elif args.rnx_doy:
        # 用 dump 的时间窗口推断年份
        start, mid, end = dump_time_window_utc(dump_items)
        year = int(args.rnx_year) if int(args.rnx_year) > 0 else mid.year
        rnx_paths = find_mn_rnx_by_doy(Path(args.sp3_dir), year, args.rnx_doy)
        if not rnx_paths:
            print(f"[ERROR] 在 {args.sp3_dir} 下未找到 year={year} doy={args.rnx_doy} 对应的 MN.rnx")
            return 2
    else:
        p = pick_best_mn_rnx(Path(args.sp3_dir), dump_items)
        if not p or not p.exists():
            print("[ERROR] 未找到匹配的 MN.rnx 文件。可以用 --rnx 或 --rnx-doy 指定。")
            return 2
        rnx_paths = [p]

    print("[INFO] 使用 RINEX 文件：")
    for p in rnx_paths:
        print(f"  - {p}")

    indexes = []
    for p in rnx_paths:
        systems = ("G", "C") if args.exclude_gal else ("G", "C", "E")
        indexes.append(build_rnx_index_for_dump(p, dump_items, systems=systems))
    rinex_index = merge_rnx_indexes(indexes)
    print(
        "[INFO] rnx 索引构建完成(合并): "
        f"files={len(rnx_paths)} sats={len(rinex_index)} keys={sum(len(v) for v in rinex_index.values())}"
    )

    tol = dict(DEFAULT_TOL)
    week_mod = int(args.week_mod)

    total = 0
    matched = 0
    consistent = 0
    no_match = 0
    mismatched = 0
    printed = 0
    printed_no_match = 0

    for d in dump_items:
        total += 1

        # 在该 sat_id 下找 toe_sow 相同的候选，再用 week 模糊度过滤
        sow_key = int(round(d.toe_sow))
        cand_by_sow = rinex_index.get(d.sat_id, {})

        # 先按 toe_sow 精确匹配（周内秒一致），再用 week（归一化到GPS week后）过滤
        candidates: List[RnxEph] = []
        for rec in cand_by_sow.get(sow_key, []):
            dw = _to_gps_week(d.system, d.toe_week)
            rw = _to_gps_week(rec.system, rec.toe_week)
            if week_equal_with_ambiguity(d.system, dw, rw, week_mod):
                candidates.append(rec)

        if not candidates:
            no_match += 1
            if int(args.max_no_match) > 0 and printed_no_match < int(args.max_no_match):
                dw = _to_gps_week(d.system, d.toe_week)
                ydoy = _year_doy_str_from_gps_week_tow(dw, d.toe_sow)
                print(
                    f"[NO_MATCH] {d.sat_id} toe_week dump={d.toe_week} (gps_week={dw}) "
                    f"toe_sow={d.toe_sow:g} ydoy={ydoy}"
                )
                printed_no_match += 1
            continue

        matched += 1

        # 同一 toe 可能有多条（理论上不该），取“最接近”的那条（按关键字段差）
        best_rec: Optional[RnxEph] = None
        best_score = float("inf")
        best_diffs: List[str] = []

        for rec in candidates:
            diffs = compare_one(d, rec, tol)
            # 用差异数作为 score（越小越好）
            score = len(diffs)
            if score < best_score:
                best_score = score
                best_rec = rec
                best_diffs = diffs
                if score == 0:
                    break

        if best_rec is None:
            no_match += 1
            continue

        if best_score == 0:
            consistent += 1
        else:
            mismatched += 1
            if printed < int(args.max_mismatch):
                print(
                    f"[MISMATCH] {d.sat_id} toe_week dump={d.toe_week} rnx={best_rec.toe_week} "
                    f"toe_sow dump={d.toe_sow:g} rnx={best_rec.toe_sow:g}"
                )
                for msg in best_diffs:
                    print(f"  - {msg}")
                printed += 1

    print("\n[SUMMARY]")
    print(f"  dump EPH entries: {total}")
    print(f"  matched by (sat,toe) with week_mod={week_mod}: {matched}")
    print(f"  consistent: {consistent}")
    print(f"  mismatched: {mismatched}")
    print(f"  no match in rnx: {no_match}")

    # 返回码：0=全部一致，1=存在不一致，2=输入/解析错误
    if no_match > 0 or mismatched > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


