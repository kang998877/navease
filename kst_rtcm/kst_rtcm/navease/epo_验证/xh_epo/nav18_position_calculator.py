#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
17参(Nav18) 广播星历位置/速度/钟差计算（Python实现，按 brd18.cpp 的 brd18SatPos 公式复刻）

注：
- X[0..16] 的定义见 rinex_nav_flexible_parser.py 文件头注释。
- Aref / dOMGref 需要从配置提供；若你的X0本身就是绝对a，可把 Aref=0。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional, Tuple
import math

from gnss.position_calculator import SatellitePosition
from .ee_xh_cnav_parser import nav_record
from .nav18_constants_provider import Nav18ConstantsProvider

# 从公共模块导入常量
from .cnav_param_names import GME, GME_CGCS2000, WEARTH, WEARTH_CGCS2000


def _dt_adjust(dt: float) -> float:
    # 与 brd18.cpp 一致：周内秒差归一到 [-302400,302400]
    if dt > 302400.0:
        dt -= 604800.0
    if dt < -302400.0:
        dt += 604800.0
    return dt


def _gps_week_sow(dt: datetime) -> Tuple[int, float]:
    gps_epoch = datetime(1980, 1, 6, tzinfo=timezone.utc)
    sec = (dt - gps_epoch).total_seconds()
    week = int(sec // 604800)
    sow = sec - week * 604800
    return week, sow


@dataclass(frozen=True)
class Nav18Constants:
    # 注意：这里的 aref_m 实际语义是 Aref（单位 m，半长轴参考值）
    # 与 brd18.cpp::brd18SatPos 对齐：a(t) = a_delta + Aref + a_dot*tk
    aref_m: float
    domgref_radps: float


class Nav18PositionCalculator:
    def __init__(
        self,
        *,
        constants_by_sys: Optional[Dict[str, Nav18Constants]] = None,
        constants_provider: Optional[Nav18ConstantsProvider] = None,
        max_time_diff_sec: float = 14400.0,
    ):
        # 兼容旧调用：传 constants_by_sys；新调用建议传 constants_provider（支持 BDS 子类型）
        self.constants_by_sys = constants_by_sys or {}
        self.constants_provider = constants_provider
        self.max_time_diff_sec = float(max_time_diff_sec)

    def find_best_record(self, records: List[nav_record], t: datetime) -> Optional[nav_record]:
        if not records:
            return None
        best = None
        best_dt = None
        for r in records:
            dt = abs((t - r.toc).total_seconds())
            if dt <= self.max_time_diff_sec and (best_dt is None or dt < best_dt):
                best = r
                best_dt = dt
        return best

    def calc(self, sat_id: str, record: Nav18Record, t: datetime) -> SatellitePosition:
        sys = sat_id[0]
        if self.constants_provider is not None:
            _c = self.constants_provider.get_constants(sat_id)
            const = Nav18Constants(aref_m=_c.aref_m, domgref_radps=_c.domgref_radps)
        else:
            const = self.constants_by_sys.get(sys)
            if const is None:
                raise ValueError(f"缺少系统{sys}的 Aref/dOMGref 配置")

        # 使用结构化的 CNAV 参数（从 record.cnav 提取）
        cnav = record.cnav
        a_delta = cnav.a_delta       # Δa: 半长轴偏差 (相对于 Aref)
        a_dot = cnav.a_dot           # ȧ: 半长轴变化率
        e = cnav.e                   # e: 偏心率
        i0 = cnav.i0                 # i₀: 轨道倾角
        Omega0 = cnav.Omega0         # Ω₀: 升交点赤经
        omega = cnav.omega           # ω: 近地点幅角
        M0 = cnav.M0                 # M₀: 平近点角
        Delta_n = cnav.Delta_n       # Δn: 平均角速度修正
        Delta_n_dot = cnav.Delta_n_dot  # Δṅ: 平均角速度修正变化率
        Omegadot = cnav.Omegadot     # Ω̇: 升交点赤经变化率
        IDOT = cnav.IDOT             # i̇: 轨道倾角变化率
        Cuc = cnav.Cuc               # Cuc: 纬度幅角余弦调和
        Cus = cnav.Cus               # Cus: 纬度幅角正弦调和
        Cic = cnav.Cic               # Cic: 轨道倾角余弦调和
        Cis = cnav.Cis               # Cis: 轨道倾角正弦调和
        Crc = cnav.Crc               # Crc: 轨道半径余弦调和
        Crs = cnav.Crs               # Crs: 轨道半径正弦调和

        # CNAV：传播使用 toe；钟差使用 toc
        tk = (t - record.toe).total_seconds()


        if sys == "C":
            tk -= 14.0
        elif sys == "R":
            tk -= 18.0
        tk = _dt_adjust(tk)

        # 系统常量
        if sys == "C":
            gme = GME_CGCS2000
            w_e = WEARTH_CGCS2000
        else:
            gme = GME
            w_e = WEARTH

        # 1) 半长轴/平均角速度（与 brd18SatPos 对齐）
        # a(t) = a_delta + Aref + a_dot*tk
        a0 = a_delta + const.aref_m + a_dot * tk
        n0 = math.sqrt(gme / (a0 ** 3))
        n = n0 + Delta_n + 0.5 * Delta_n_dot * tk

        # 2) 平近点角
        M = M0 + tk * n

        # 3) 解开普勒方程
        E = 0.0
        for _ in range(100):
            E0 = E
            E = M + e * math.sin(E0)
            if abs(E - E0) <= 1e-14:
                break

        # 4) 真近点角
        cosf = math.cos(E) - e
        sinf = math.sqrt(max(0.0, 1.0 - e * e)) * math.sin(E)
        f = math.atan2(sinf, cosf)

        # 5) 升交距角 u'
        uP = omega + f  # ω + f

        # 6) 摄动改正
        sin2u = math.sin(2.0 * uP)
        cos2u = math.cos(2.0 * uP)
        du = Cuc * cos2u + Cus * sin2u
        di = Cic * cos2u + Cis * sin2u
        dr = Crc * cos2u + Crs * sin2u

        u = uP + du
        r = a0 * (1.0 - e * math.cos(E)) + dr
        i = i0 + di + tk * IDOT

        x = r * math.cos(u)
        y = r * math.sin(u)

        # L = Ω0 + (Ωdot - we)*tk - we*toe
        # toe 使用 EE.txt 解码得到的 toe_sow（更符合CNAV/ICD）
        # const.domgref_radps 对应 dOMGref（若 Omegadot 已是绝对Ωdot，则该值应配置为0）
        L = Omega0 + tk * (Omegadot + const.domgref_radps - w_e) - w_e * record.toe_sow

        cosL = math.cos(L)
        sinL = math.sin(L)
        cosi = math.cos(i)
        sini = math.sin(i)

        # ECEF 位置
        Xx = x * cosL - y * cosi * sinL
        Yy = x * sinL + y * cosi * cosL
        Zz = y * sini

        # 速度（按 brd18.cpp 公式）
        tanv2 = math.tan(f / 2.0)
        dEdM = 1.0 / (1.0 - e * math.cos(E))
        dotv = math.sqrt((1.0 + e) / (1.0 - e)) / (math.cos(E / 2.0) ** 2) / (1.0 + tanv2 * tanv2) * dEdM * n
        dotu = dotv + (Cus * cos2u - Cuc * sin2u) * 2.0 * dotv
        dotom = (Omegadot + const.domgref_radps - w_e)
        doti = IDOT + (Cis * cos2u - Cic * sin2u) * 2.0 * dotv
        dotr = a0 * e * math.sin(E) * dEdM * n + (Crs * cos2u - Crc * sin2u) * 2.0 * dotv
        dotx = dotr * math.cos(u) - r * math.sin(u) * dotu
        doty = dotr * math.sin(u) + r * math.cos(u) * dotu

        Vx = cosL * dotx - cosi * sinL * doty - x * sinL * dotom - y * cosi * cosL * dotom + y * sini * sinL * doti
        Vy = sinL * dotx + cosi * cosL * doty + x * cosL * dotom - y * cosi * sinL * dotom - y * sini * cosL * doti
        Vz = sini * doty + y * cosi * doti

        # 钟差（ns）
        dt_clk = (t - record.toc).total_seconds()
        clk_ns = (record.af0 + record.af1 * dt_clk + record.af2 * dt_clk * dt_clk) * 1e9

        return SatellitePosition(
            time=t,
            satellite_id=sat_id,
            position=[Xx, Yy, Zz],
            velocity=[Vx, Vy, Vz],
            clock_bias=clk_ns,
            dt=tk,
        )


