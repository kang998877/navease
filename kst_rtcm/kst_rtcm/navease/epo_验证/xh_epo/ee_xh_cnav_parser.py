#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
EE.txt（17参/18参数模型）解析器 —— 严格对齐你最新的 `brd18.cpp::GetEphNav18()` 解码方式。

文件结构（每条记录= 1行历元 + 后续8行，共9行；文件可能带RINEX头）：
  - 历元行：PRN YYYY MM DD HH MM SS  af0 af1 af2  (钟差3参数可用于后续钟差计算)
  - 第1行：从列+23/+42/+61 取 3 个数 => Brd[16], Brd[7], Brd[6]
  - 第2行：从列+4/+23/+42 取 3 个数 => Brd[11], Brd[2], Brd[12]
  - 第3行：从列+23/+42/+61 取 3 个数 => Brd[13], Brd[4], Brd[14]   (列+4通常是toe/sow，但GetEphNav18不存)
  - 第4行：从列+4/+23/+42/+61 取 4 个数 => Brd[3], Brd[15], Brd[5], Brd[9]
  - 第5行：从列+4 取 1 个数 => Brd[10]  (后面字段忽略)
  - 第6行：整行忽略
  - 第7行：整行忽略
  - 第8行：从列+4/+23/+42 取 3 个数 => Brd[0], Brd[1], Brd[8]

Brd[0..16] 含义以你给的表为准（sqrt_A/…/C_rs），并且传播时由 brd18SatPos 决定如何使用 Aref/dOMGref 等常量。

CNAV 参数索引对照：
  X[0]=a_delta, X[1]=a_dot, X[2]=e, X[3]=i0, X[4]=Omega0,
  X[5]=omega, X[6]=M0, X[7]=Delta_n, X[8]=Delta_n_dot,
  X[9]=Omegadot, X[10]=IDOT, X[11]=Cuc, X[12]=Cus,
  X[13]=Cic, X[14]=Cis, X[15]=Crc, X[16]=Crs
"""

from __future__ import annotations

import sys
from pathlib import Path
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import DefaultDict, Dict, Iterable, List, Optional, Tuple
import re

# 确保 xh_epo 子目录可被导入（支持从 code 目录直接运行）
_current_dir = Path(__file__).resolve().parent
_workspace_root = _current_dir
while _workspace_root.name and not (_workspace_root / "__init__.py").exists():
    _workspace_root = _workspace_root.parent
_code_dir = _workspace_root / "code"

if str(_code_dir) not in sys.path:
    sys.path.insert(0, str(_code_dir))

# 检测是否作为模块运行
_is_module_run = (_workspace_root / "__init__.py").exists()

if _is_module_run:
    from .cnav_param_names import Nav18Cnav
else:
    from xh_epo.cnav_param_names import Nav18Cnav

_REC_START_RE = re.compile(r"^\s*([GRECJI]\d{2})\s+(\d{4})\s+(\d{1,2})\s+(\d{1,2})\s+(\d{1,2})\s+(\d{1,2})\s+(\d{1,2})\b")
_FLOAT_RE = re.compile(r"[+\-]?\d+(?:\.\d+)?(?:[EeDd][+\-]?\d+)?")


@dataclass(frozen=True)
class nav_record:
    """导航星历记录（使用 Nav18Cnav 结构体）"""
    satellite_id: str
    toc: datetime
    toe: datetime
    toe_week: int
    toe_sow: float
    af0: float
    af1: float
    af2: float
    cnav: Nav18Cnav  # 结构化 CNAV 参数


def _parse_float_tokens(s: str) -> List[float]:
    out: List[float] = []
    for m in _FLOAT_RE.finditer(s):
        t = m.group(0).replace("D", "E").replace("d", "e")
        try:
            out.append(float(t))
        except Exception:
            continue
    return out


def _gnss_time_to_utc(week: int, tow: float, sys_char: str) -> datetime:
    """
    与 rinex_parser.RINEXParser._gnss_time_to_utc 保持一致的策略：
    - GPS: 1980-01-06
    - BDS(week<2000): 2006-01-01
    - GAL(week<2000): 1999-08-22
    注：这里仅用于生成一个“可排序”的datetime，与项目现有逻辑保持一致。
    """
    # 默认都挂 UTC tzinfo（项目中普遍这么做）
    epoch = datetime(1980, 1, 6, tzinfo=timezone.utc)
    if sys_char == "C" and week < 2000:
        epoch = datetime(2006, 1, 1, tzinfo=timezone.utc)
    elif sys_char == "E" and week < 2000:
        epoch = datetime(1999, 8, 22, tzinfo=timezone.utc)
    from datetime import timedelta
    total_seconds = week * 604800 + tow
    return epoch + timedelta(seconds=total_seconds)


def _add_seconds(dt: datetime, sec: float) -> datetime:
    # 避免引入 timedelta 的浮点误差放大：这里直接用 timedelta 更清晰
    from datetime import timedelta
    return dt + timedelta(seconds=sec)


class FlexibleNavParser:
    def __init__(self):
        self.nav_data: DefaultDict[str, List[nav_record]] = defaultdict(list)

    def parse_file(self, filename: str) -> DefaultDict[str, List[nav_record]]:
        # 注意：本解析器是“单文件解析器”。若重复调用 parse_file()，
        # 必须先清空上一次解析的数据，否则会把不同文件的记录混在一起，
        # 导致上层做“原始 vs 解码”对比时出现“自己跟自己比”的假象。
        self.nav18_data = defaultdict(list)

        p = Path(filename)
        if not p.exists():
            raise FileNotFoundError(filename)

        with p.open("r", encoding="utf-8", errors="ignore") as f:
            # 跳过可能存在的RINEX头
            started = False
            buf: List[str] = []
            for raw in f:
                ln = raw.rstrip("\n")
                if not started:
                    if "END OF HEADER" in ln:
                        started = True
                        continue
                    # 没有头的情况：直接遇到历元行就开始
                    if _REC_START_RE.match(ln):
                        started = True
                        buf = [ln]
                    continue

                # started: 收集一条记录的 9 行（历元+8行）
                if not buf:
                    if _REC_START_RE.match(ln):
                        buf = [ln]
                    continue
                else:
                    buf.append(ln)
                    if len(buf) == 9:
                        rec = self._parse_record_9lines(buf)
                        if rec is not None:
                            self.nav18_data[rec.satellite_id].append(rec)
                        buf = []

        # 排序
        for k in self.nav18_data:
            self.nav18_data[k].sort(key=lambda r: r.toc)
        return self.nav18_data

    def get_time_range(self) -> Tuple[Optional[datetime], Optional[datetime]]:
        all_times: List[datetime] = []
        for rs in self.nav18_data.values():
            for r in rs:
                all_times.append(r.toc)
        if not all_times:
            return None, None
        return min(all_times), max(all_times)

    def _parse_record_9lines(self, lines9: List[str]) -> Optional[Nav18Record]:
        header = lines9[0]
        m = _REC_START_RE.match(header)
        if not m:
            return None
        sat_id = m.group(1)
        y, mo, d, hh, mm, ss = map(int, m.groups()[1:])
        toc = datetime(y, mo, d, hh, mm, ss, tzinfo=timezone.utc)

        # 从历元行“时间字段”之后提取 3 个浮点作为 af0/af1/af2
        # 不能用 header.find(sec_token)（秒通常是 "0"，会误命中 G01/2025 等位置）
        af0 = af1 = af2 = 0.0
        tail = header[m.end():]  # 正则匹配结束位置之后就是钟差字段区
        af = _parse_float_tokens(tail)
        if len(af) >= 3:
            af0, af1, af2 = af[0], af[1], af[2]
        else:
            # 兜底：按 split 固定取第8~10个 token（RINEX 常规）
            parts = header.strip().split()
            if len(parts) >= 10:
                try:
                    af0 = float(parts[7].replace("D", "E").replace("d", "e"))
                    af1 = float(parts[8].replace("D", "E").replace("d", "e"))
                    af2 = float(parts[9].replace("D", "E").replace("d", "e"))
                except Exception:
                    pass

        # 重要：实际EE.txt中每行的空格对齐可能不严格，直接按固定列切片会截到两个数拼在一起。
        # 因此这里采用“按行提取浮点序列，再按字段序号映射”，与 GetEphNav18 的取值语义等价：
        # 例如第1行实际是: [value, Brd16, Brd7, Brd6]，C++用列偏移取后3个，这里用索引取。

        def floats(line: str) -> List[float]:
            return _parse_float_tokens(line)

        # 初始化 17参数组
        brd = [0.0] * 17
        l1, l2, l3, l4, l5, l6, l7, l8 = lines9[1:9]

        try:
            f1 = floats(l1)
            f2 = floats(l2)
            f3 = floats(l3)
            f4 = floats(l4)
            f5 = floats(l5)
            f8 = floats(l8)

            # 第1行: value, Brd16, Brd7, Brd6
            if len(f1) >= 4:
                brd[16], brd[7], brd[6] = f1[1], f1[2], f1[3]
            else:
                return None

            # 第2行: Brd11, Brd2, Brd12, value
            if len(f2) >= 3:
                brd[11], brd[2], brd[12] = f2[0], f2[1], f2[2]
            else:
                return None

            # 第3行: sow, Brd13, Brd4, Brd14
            if len(f3) >= 4:
                toe_sow = float(f3[0])
                brd[13], brd[4], brd[14] = f3[1], f3[2], f3[3]
            else:
                return None

            # 第4行: Brd3, Brd15, Brd5, Brd9
            if len(f4) >= 4:
                brd[3], brd[15], brd[5], brd[9] = f4[0], f4[1], f4[2], f4[3]
            else:
                return None

            # 第5行: Brd10, (value), week, (value) ——这里只取 Brd10
            if len(f5) >= 3:
                brd[10] = f5[0]
                toe_week = int(round(float(f5[2])))
            else:
                return None

            # 第8行: Brd0, Brd1, Brd8, value
            if len(f8) >= 3:
                brd[0], brd[1], brd[8] = f8[0], f8[1], f8[2]
            else:
                return None

        except Exception:
            return None

        # toe datetime（用于CNAV传播）；toc 仍按历元行时间（用于钟差）
        toe_dt = _gnss_time_to_utc(toe_week, toe_sow, sat_id[0])

        # 创建结构化的 CNAV 参数
        cnav = Nav18Cnav.from_x17(tuple(brd))

        return nav_record(
            satellite_id=sat_id,
            toc=toc,
            toe=toe_dt,
            toe_week=toe_week,
            toe_sow=toe_sow,
            af0=af0,
            af1=af1,
            af2=af2,
            cnav=cnav,
        )


