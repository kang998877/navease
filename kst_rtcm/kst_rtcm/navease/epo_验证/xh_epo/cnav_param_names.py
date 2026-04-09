#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
CNAV 轨道参数名称常量定义与 NAV18 通用模块

提供：
1. X[0] 到 X[16] 索引与真实参数名称的映射关系
2. GNSS 常量 (GME, WEARTH 等)
3. wrap_pi 等通用工具函数
4. GNSSSystem, EpochInterval, OverflowStrategy 枚举
5. QuantizationParams 量化参数类
6. 量化表 (BASE_QUANT, DELTA_QUANT, STATIC_QUANT)
7. Nav18Cnav 数据结构体

索引映射：
    X[0]  = a_delta       - 半长轴偏差 (相对于 Aref)
    X[1]  = a_dot         - 半长轴变化率
    X[2]  = e             - 偏心率
    X[3]  = i0            - 轨道倾角
    X[4]  = Omega0        - 升交点赤经
    X[5]  = omega         - 近地点幅角
    X[6]  = M0            - 平近点角
    X[7]  = Delta_n       - 平均角速度修正
    X[8]  = Delta_n_dot   - 平均角速度修正变化率
    X[9]  = Omegadot      - 升交点赤经变化率（相对于 domgref_radps 的差分值）
    X[10] = IDOT          - 轨道倾角变化率
    X[11] = Cuc           - 纬度幅角余弦调和改正
    X[12] = Cus           - 纬度幅角正弦调和改正
    X[13] = Cic           - 轨道倾角余弦调和改正
    X[14] = Cis           - 轨道倾角正弦调和改正
    X[15] = Crc           - 轨道半径余弦调和改正
    X[16] = Crs           - 轨道半径正弦调和改正

参考文档：
    - GPS ICD IS-200H (CNAV消息格式)
    - 北斗 ICD B3I
    - EE_format.md
"""

from __future__ import annotations

import math
from enum import Enum
from typing import Dict, List, Tuple, Any, Optional
from dataclasses import dataclass


# =============================================================================
# GNSS 常量定义（与 brd18.cpp 保持一致）
# =============================================================================

# 地球引力常数 (m^3/s^2)
GME = 3.986004415e14           # GPS 等系统使用
GME_CGCS2000 = 3.986004418e14  # 北斗 CGCS2000 坐标系使用

# 地球自转角速度 (rad/s)
WEARTH = 7.2921151467e-5           # GPS 等系统使用
WEARTH_CGCS2000 = 7.2921150e-5     # 北斗 CGCS2000 坐标系使用


# =============================================================================
# 通用工具函数
# =============================================================================

def wrap_pi(x: float) -> float:
    """
    将角度包裹到 (-pi, pi] 区间

    用于避免跨 2π 导致的大残差，确保角度差分计算的数值稳定性。
    """
    return (x + math.pi) % (2.0 * math.pi) - math.pi


def wrap_2pi(x: float) -> float:
    """将角度包裹到 [0, 2π) 区间"""
    return x % (2.0 * math.pi)


def gps_week_sow(dt: "datetime") -> Tuple[int, float]:
    """
    将 datetime 转换为 GPS 周和周内秒

    Args:
        dt: datetime 对象（应为 UTC 时区）

    Returns:
        (week, sow) 元组
    """
    from datetime import datetime, timezone
    gps_epoch = datetime(1980, 1, 6, tzinfo=timezone.utc)
    sec = (dt - gps_epoch).total_seconds()
    week = int(sec // 604800)
    sow = sec - week * 604800
    return week, sow


# =============================================================================
# GNSS 系统枚举
# =============================================================================

class GNSSSystem(Enum):
    """GNSS 系统标识"""
    GPS = 0      # GPS
    BDS = 1      # 北斗
    GLONASS = 2  # GLONASS
    GALILEO = 3  # Galileo
    QZSS = 4     # QZSS

    @staticmethod
    def from_char(c: str) -> 'GNSSSystem':
        """从卫星ID首字符获取系统类型"""
        mapping = {
            'G': GNSSSystem.GPS,
            'C': GNSSSystem.BDS,
            'R': GNSSSystem.GLONASS,
            'E': GNSSSystem.GALILEO,
            'J': GNSSSystem.QZSS,
        }
        return mapping.get(c.upper(), GNSSSystem.GPS)

    def to_char(self) -> str:
        """转换为卫星ID首字符"""
        mapping = {
            GNSSSystem.GPS: 'G',
            GNSSSystem.BDS: 'C',
            GNSSSystem.GLONASS: 'R',
            GNSSSystem.GALILEO: 'E',
            GNSSSystem.QZSS: 'J',
        }
        return mapping[self]


# =============================================================================
# 历元间隔枚举
# =============================================================================

class EpochInterval(Enum):
    """历元间隔（小时）"""
    HOUR_1 = (0, 1, 3600)
    HOUR_2 = (1, 2, 7200)
    HOUR_4 = (2, 4, 14400)
    HOUR_8 = (3, 8, 28800)
    HOUR_12 = (4, 12, 43200)
    HOUR_24 = (5, 24, 86400)

    def __init__(self, code: int, hours: int, seconds: int):
        self.code = code
        self.hours = hours
        self.seconds = seconds

    @staticmethod
    def from_hours(hours: int) -> 'EpochInterval':
        """从小时数获取间隔"""
        for interval in EpochInterval:
            if interval.hours == hours:
                return interval
        raise ValueError(f"Unsupported epoch interval: {hours} hours")

    @staticmethod
    def from_code(code: int) -> 'EpochInterval':
        """从编码值获取间隔"""
        for interval in EpochInterval:
            if interval.code == code:
                return interval
        raise ValueError(f"Invalid epoch interval code: {code}")


# =============================================================================
# 溢出处理策略枚举
# =============================================================================

class OverflowStrategy(Enum):
    """溢出处理策略"""
    SATURATE = "saturate"          # 饱和处理
    INSERT_IFRAME = "insert_iframe"  # 插入新I-frame
    REPORT_ERROR = "report_error"    # 报错记录


# =============================================================================
# 量化参数定义
# =============================================================================

@dataclass(frozen=True)
class QuantizationParams:
    """
    量化参数（LSB 和位宽）

    Attributes:
        bits: 位宽
        lsb: 最小量化单位 (Least Significant Bit)
        signed: 是否有符号
    """
    bits: int
    lsb: float
    signed: bool

    @property
    def max_value(self) -> int:
        """最大量化值"""
        if self.signed:
            return (1 << (self.bits - 1)) - 1
        else:
            return (1 << self.bits) - 1

    @property
    def min_value(self) -> int:
        """最小量化值"""
        if self.signed:
            return -(1 << (self.bits - 1))
        else:
            return 0

    @property
    def range_real(self) -> Tuple[float, float]:
        """实际值范围"""
        return (self.min_value * self.lsb, self.max_value * self.lsb)


# =============================================================================
# Base Orbit 量化参数
# =============================================================================

BASE_QUANT: Dict[str, QuantizationParams] = {
    'sqrt_A': QuantizationParams(32, 2**-19, True),
    'e': QuantizationParams(32, 2**-33, False),  # 偏心率非负
    'i0': QuantizationParams(33, 2**-31, True),  # 范围约 ±2 rad
    'Omega0': QuantizationParams(32, 2**-28, True),  # 范围≈±8.0 rad
    'omega': QuantizationParams(32, 2**-28, True),   # 范围≈±8.0 rad
    'M0': QuantizationParams(32, 2**-28, True),      # 范围≈±8.0 rad
    'Delta_n': QuantizationParams(20, 2**-43, True),  # 范围约 ±5.96e-8 rad/s
    'Omegadot': QuantizationParams(24, 2**-43, True),
    'sqrt_A_dot': QuantizationParams(24, 2**-30, True),
    'Delta_n_dot': QuantizationParams(24, 2**-55, True),
    'IDOT': QuantizationParams(24, 2**-43, True),
    'Crs': QuantizationParams(18, 2**-5, True),
    'Cuc': QuantizationParams(18, 2**-29, True),
    'Cus': QuantizationParams(18, 2**-29, True),
    'Cic': QuantizationParams(18, 2**-29, True),
    'Cis': QuantizationParams(18, 2**-29, True),
    'Crc': QuantizationParams(18, 2**-5, True),
}

# 保存 V2 预设快照
_V2_BASE_QUANT = dict(BASE_QUANT)


# =============================================================================
# Delta Orbit 量化参数
# =============================================================================

DELTA_QUANT: Dict[str, QuantizationParams] = {
    'sqrt_A': QuantizationParams(22, 1.0e-7, True),  # 范围: ±0.21 m^(1/2)
    'e': QuantizationParams(20, 2.5e-10, True),      # 范围: ±1.31e-4
    'i0': QuantizationParams(19, 2.5e-10, True),     # 范围: ±6.6e-5 rad
    'Omega0': QuantizationParams(18, 1.0e-6, True),  # 范围: ±0.131 rad
    'omega': QuantizationParams(24, 5.0e-7, True),   # 范围: ±4.19 rad
    'M0': QuantizationParams(24, 1.0e-6, True),      # 范围: ±8.4 rad
    'Delta_n': QuantizationParams(20, 5.0e-15, True),  # 范围: ±2.6e-9 rad/s
    'Omegadot': QuantizationParams(21, 5.0e-15, True),  # 范围: ±5.2e-9 rad/s
    'sqrt_A_dot': QuantizationParams(15, 1.0e-9, True),  # 范围: ±1.6e-5 m^(1/2)/s
    'Delta_n_dot': QuantizationParams(18, 1.0e-17, True),  # 范围: ±1.3e-12 rad/s²
    'IDOT': QuantizationParams(19, 1.5e-14, True),  # 范围: ±3.9e-9 rad/s
    'Crs': QuantizationParams(12, 1.0, True),       # 范围: ±2047 m
    'Cuc': QuantizationParams(14, 5.0e-9, True),    # 范围: ±4.1e-5 rad
    'Cus': QuantizationParams(14, 5.0e-9, True),    # 范围: ±4.1e-5 rad
    'Cic': QuantizationParams(14, 2.0e-9, True),    # 范围: ±1.6e-5 rad
    'Cis': QuantizationParams(14, 2.0e-9, True),    # 范围: ±1.6e-5 rad
    'Crc': QuantizationParams(12, 1.0, True),       # 范围: ±2047 m
}

# 保存 V2 预设快照
_V2_DELTA_QUANT = dict(DELTA_QUANT)


# =============================================================================
# Static Parameters 量化参数
# =============================================================================

STATIC_QUANT: Dict[str, QuantizationParams] = {
    'af0': QuantizationParams(25, 2**-31, True),    # 范围: ±0.0078125s
    'af1': QuantizationParams(22, 2**-43, True),
    'af2': QuantizationParams(11, 2**-55, True),
    'TGD1': QuantizationParams(10, 2**-30, True),
    'TGD2': QuantizationParams(10, 2**-30, True),
    'health': QuantizationParams(1, 1, False),
}

_V2_STATIC_QUANT = dict(STATIC_QUANT)


# =============================================================================
# 量化预设管理函数
# =============================================================================

def apply_quant_preset(name: str) -> None:
    """
    将三张量化表（BASE_QUANT / DELTA_QUANT / STATIC_QUANT）重置为 v2 默认值。

    name 可以是 "v2" / "" / "default" / "current"，均等价于重置为默认。
    """
    preset = (name or "").strip().lower()
    if preset in ("", "v2", "default", "current"):
        BASE_QUANT.clear()
        BASE_QUANT.update(_V2_BASE_QUANT)
        DELTA_QUANT.clear()
        DELTA_QUANT.update(_V2_DELTA_QUANT)
        STATIC_QUANT.clear()
        STATIC_QUANT.update(_V2_STATIC_QUANT)
        return

    raise ValueError(f"Unknown quant preset: {name!r}. Supported: v2")


def _qp_from_obj(obj: Dict[str, Any], *, fallback_signed: Optional[bool] = None) -> QuantizationParams:
    """从 dict 构造 QuantizationParams"""
    bits = int(obj["bits"])
    lsb = float(obj["lsb"])
    signed = bool(obj.get("signed", fallback_signed if fallback_signed is not None else True))
    return QuantizationParams(bits, lsb, signed)


def apply_quant_overrides(overrides: Dict[str, Any]) -> None:
    """
    在当前量化表基础上应用覆盖（就地 mutate）

    overrides 结构示例：
    {
      "BASE_QUANT": {"i0": {"bits": 33, "lsb": 4.656e-10, "signed": true}},
      "DELTA_QUANT": {"e": {"bits": 18, "lsb": 5e-10}},
      "STATIC_QUANT": {"af0": {"bits": 25, "lsb": 4.656e-10}}
    }
    """
    if not overrides:
        return
    b = overrides.get("BASE_QUANT") or {}
    d = overrides.get("DELTA_QUANT") or {}
    s = overrides.get("STATIC_QUANT") or {}
    if not isinstance(b, dict) or not isinstance(d, dict) or not isinstance(s, dict):
        raise ValueError("quant overrides 必须是 {BASE_QUANT:{...}, DELTA_QUANT:{...}, STATIC_QUANT:{...}} 结构")

    for k, v in b.items():
        if k not in BASE_QUANT:
            raise KeyError(f"Unknown BASE_QUANT key: {k}")
        BASE_QUANT[k] = _qp_from_obj(v, fallback_signed=BASE_QUANT[k].signed)

    for k, v in d.items():
        if k not in DELTA_QUANT:
            raise KeyError(f"Unknown DELTA_QUANT key: {k}")
        DELTA_QUANT[k] = _qp_from_obj(v, fallback_signed=DELTA_QUANT[k].signed)

    for k, v in s.items():
        if k not in STATIC_QUANT:
            raise KeyError(f"Unknown STATIC_QUANT key: {k}")
        STATIC_QUANT[k] = _qp_from_obj(v, fallback_signed=STATIC_QUANT[k].signed)


# =============================================================================
# 参数索引到名称的映射
# =============================================================================

# X[0] 到 X[16] 的索引顺序
CNAV_PARAM_NAMES: Tuple[str, ...] = (
    'a_delta',       # X[0]: 半长轴偏差 (相对于 Aref)
    'a_dot',         # X[1]: 半长轴变化率
    'e',             # X[2]: 偏心率
    'i0',            # X[3]: 轨道倾角
    'Omega0',        # X[4]: 升交点赤经
    'omega',         # X[5]: 近地点幅角
    'M0',            # X[6]: 平近点角
    'Delta_n',       # X[7]: 平均角速度修正
    'Delta_n_dot',   # X[8]: 平均角速度修正变化率
    'Omegadot',      # X[9]: 升交点赤经变化率
    'IDOT',          # X[10]: 轨道倾角变化率
    'Cuc',           # X[11]: 纬度幅角余弦调和改正
    'Cus',           # X[12]: 纬度幅角正弦调和改正
    'Cic',           # X[13]: 轨道倾角余弦调和改正
    'Cis',           # X[14]: 轨道倾角正弦调和改正
    'Crc',           # X[15]: 轨道半径余弦调和改正
    'Crs',           # X[16]: 轨道半径正弦调和改正
)

# 参数索引到量化表键名的映射（用于差分编码）
CNAV_TO_QUANT_KEY: Tuple[str, ...] = (
    'sqrt_A',        # X[0]: 历史上误称为 sqrt_A，实际是 a_delta
    'sqrt_A_dot',    # X[1]: 历史上误称为 sqrt_A_dot，实际是 a_dot
    'e',             # X[2]
    'i0',            # X[3]
    'Omega0',        # X[4]
    'omega',         # X[5]
    'M0',            # X[6]
    'Delta_n',       # X[7]
    'Delta_n_dot',   # X[8]
    'Omegadot',      # X[9]
    'IDOT',          # X[10]
    'Cuc',           # X[11]
    'Cus',           # X[12]
    'Cic',           # X[13]
    'Cis',           # X[14]
    'Crc',           # X[15]
    'Crs',           # X[16]
)


# =============================================================================
# 参数中文描述
# =============================================================================

CNAV_PARAM_CN: Dict[str, str] = {
    'a_delta':       'Δa (半长轴偏差)',
    'a_dot':         'ȧ (半长轴变化率)',
    'e':             'e (偏心率)',
    'i0':            'i₀ (轨道倾角)',
    'Omega0':        'Ω₀ (升交点赤经)',
    'omega':         'ω (近地点幅角)',
    'M0':            'M₀ (平近点角)',
    'Delta_n':       'Δn (平均角速度修正)',
    'Delta_n_dot':   'Δṅ (平均角速度修正变化率)',
    'Omegadot':      'Ω̇ (升交点赤经变化率，相对于 domgref_radps 的差分值)',
    'IDOT':          'i̇ (轨道倾角变化率)',
    'Cuc':           'Cuc (纬度幅角余弦调和)',
    'Cus':           'Cus (纬度幅角正弦调和)',
    'Cic':           'Cic (轨道倾角余弦调和)',
    'Cis':           'Cis (轨道倾角正弦调和)',
    'Crc':           'Crc (轨道半径余弦调和)',
    'Crs':           'Crs (轨道半径正弦调和)',
}


# =============================================================================
# 参数单位
# =============================================================================

CNAV_PARAM_UNITS: Dict[str, str] = {
    'a_delta':       'm',
    'a_dot':         'm/s',
    'e':             'rad',
    'i0':            'rad',
    'Omega0':        'rad',
    'omega':         'rad',
    'M0':            'rad',
    'Delta_n':       'rad/s',
    'Delta_n_dot':   'rad/s²',
    'Omegadot':      'rad/s',
    'IDOT':          'rad/s',
    'Cuc':           'rad',
    'Cus':           'rad',
    'Cic':           'rad',
    'Cis':           'rad',
    'Crc':           'm',
    'Crs':           'm',
}


# =============================================================================
# 辅助函数
# =============================================================================

def get_param_name(index: int) -> str:
    """根据索引获取参数名称"""
    if 0 <= index < len(CNAV_PARAM_NAMES):
        return CNAV_PARAM_NAMES[index]
    raise IndexError(f"参数索引 {index} 超出范围 (0-16)")


def get_param_index(name: str) -> int:
    """根据参数名称获取索引"""
    try:
        return CNAV_PARAM_NAMES.index(name)
    except ValueError:
        raise ValueError(f"未知参数名称: {name}")


def get_quant_key(index: int) -> str:
    """根据索引获取量化表键名"""
    if 0 <= index < len(CNAV_TO_QUANT_KEY):
        return CNAV_TO_QUANT_KEY[index]
    raise IndexError(f"参数索引 {index} 超出范围 (0-16)")


def get_param_cn(index: int) -> str:
    """根据索引获取参数中文描述"""
    name = get_param_name(index)
    return CNAV_PARAM_CN.get(name, name)


def get_param_unit(index: int) -> str:
    """根据索引获取参数单位"""
    name = get_param_name(index)
    return CNAV_PARAM_UNITS.get(name, '')


def create_param_dict(x17: Tuple[float, ...]) -> Dict[str, float]:
    """将 x17 元组转换为字典（键为参数名称）"""
    return {
        CNAV_PARAM_NAMES[i]: x17[i]
        for i in range(len(CNAV_PARAM_NAMES))
    }


def extract_param(x17: Tuple[float, ...], name: str) -> float:
    """从 x17 中提取指定参数的值"""
    idx = get_param_index(name)
    return x17[idx]


# =============================================================================
# Nav18Cnav 数据结构体
# =============================================================================

@dataclass(frozen=True)
class Nav18Cnav:
    """
    CNAV 轨道参数结构体（替代 x17 数组）

    包含 17 个轨道参数，替代传统的 x17/Brd[0..16] 数组访问方式。
    使用真实参数名称大幅提高代码可读性。

    参数说明（与 nav18_position_calculator.py 保持一致）：
        - a_delta: 半长轴偏差 (相对于 Aref)，单位：m
        - a_dot: 半长轴变化率，单位：m/s
        - e: 偏心率
        - i0: 轨道倾角，单位：rad
        - Omega0: 升交点赤经，单位：rad
        - omega: 近地点幅角，单位：rad
        - M0: 平近点角，单位：rad
        - Delta_n: 平均角速度修正，单位：rad/s
        - Delta_n_dot: 平均角速度修正变化率，单位：rad/s²
        - Omegadot: 升交点赤经变化率（相对于 domgref_radps 的差分值），单位：rad/s
        - IDOT: 轨道倾角变化率，单位：rad/s
        - Cuc: 纬度幅角余弦调和改正，单位：rad
        - Cus: 纬度幅角正弦调和改正，单位：rad
        - Cic: 轨道倾角余弦调和改正，单位：rad
        - Cis: 轨道倾角正弦调和改正，单位：rad
        - Crc: 轨道半径余弦调和改正，单位：m
        - Crs: 轨道半径正弦调和改正，单位：m
    """
    # 轨道参数（按索引顺序）
    a_delta: float       # X[0]: 半长轴偏差 (相对于 Aref)，单位：m
    a_dot: float        # X[1]: 半长轴变化率，单位：m/s
    e: float            # X[2]: 偏心率
    i0: float           # X[3]: 轨道倾角，单位：rad
    Omega0: float       # X[4]: 升交点赤经，单位：rad
    omega: float        # X[5]: 近地点幅角，单位：rad
    M0: float           # X[6]: 平近点角，单位：rad
    Delta_n: float      # X[7]: 平均角速度修正，单位：rad/s
    Delta_n_dot: float  # X[8]: 平均角速度修正变化率，单位：rad/s²
    Omegadot: float     # X[9]: 升交点赤经变化率（相对于 domgref_radps 的差分值），单位：rad/s
    IDOT: float         # X[10]: 轨道倾角变化率，单位：rad/s
    Cuc: float          # X[11]: 纬度幅角余弦调和改正，单位：rad
    Cus: float          # X[12]: 纬度幅角正弦调和改正，单位：rad
    Cic: float          # X[13]: 轨道倾角余弦调和改正，单位：rad
    Cis: float          # X[14]: 轨道倾角正弦调和改正，单位：rad
    Crc: float          # X[15]: 轨道半径余弦调和改正，单位：m
    Crs: float          # X[16]: 轨道半径正弦调和改正，单位：m

    @classmethod
    def from_x17(cls, x17: Tuple[float, ...]) -> 'Nav18Cnav':
        """从 x17 元组创建 Nav18Cnav 对象"""
        if len(x17) != 17:
            raise ValueError(f"x17 长度必须为 17，实际为 {len(x17)}")
        return cls(
            a_delta=x17[0],
            a_dot=x17[1],
            e=x17[2],
            i0=x17[3],
            Omega0=x17[4],
            omega=x17[5],
            M0=x17[6],
            Delta_n=x17[7],
            Delta_n_dot=x17[8],
            Omegadot=x17[9],
            IDOT=x17[10],
            Cuc=x17[11],
            Cus=x17[12],
            Cic=x17[13],
            Cis=x17[14],
            Crc=x17[15],
            Crs=x17[16],
        )

    def to_x17(self) -> Tuple[float, ...]:
        """转换为 x17 元组"""
        return (
            self.a_delta, self.a_dot, self.e, self.i0, self.Omega0,
            self.omega, self.M0, self.Delta_n, self.Delta_n_dot, self.Omegadot,
            self.IDOT, self.Cuc, self.Cus, self.Cic, self.Cis, self.Crc, self.Crs
        )

    def get_param(self, name: str) -> float:
        """获取指定参数的值"""
        return getattr(self, name)

    def set_param(self, name: str, value: float) -> 'Nav18Cnav':
        """设置指定参数的值，返回新的 Nav18Cnav 对象（不可变）"""
        return dataclasses_replace(self, **{name: value})


# =============================================================================
# 使用示例
# =============================================================================

if __name__ == '__main__':
    print("=" * 70)
    print("CNAV 参数索引映射表")
    print("=" * 70)
    print(f"{'索引':^6} {'参数名':^15} {'中文描述':^30} {'单位':^10}")
    print("-" * 70)

    for i in range(17):
        name = CNAV_PARAM_NAMES[i]
        cn = CNAV_PARAM_CN.get(name, '')
        unit = CNAV_PARAM_UNITS.get(name, '')
        print(f"X[{i:2}] {name:^15} {cn:^30} {unit:^10}")

    print("-" * 70)
    print(f"\nGNSS 常量:")
    print(f"  GME            = {GME:.6e} m^3/s^2")
    print(f"  GME_CGCS2000   = {GME_CGCS2000:.6e} m^3/s^2")
    print(f"  WEARTH         = {WEARTH:.10e} rad/s")
    print(f"  WEARTH_CGCS2000= {WEARTH_CGCS2000:.10e} rad/s")

    print(f"\n量化参数示例 (BASE_QUANT):")
    print(f"  sqrt_A: bits={BASE_QUANT['sqrt_A'].bits}, lsb={BASE_QUANT['sqrt_A'].lsb:.2e}")
    print(f"  e:      bits={BASE_QUANT['e'].bits}, lsb={BASE_QUANT['e'].lsb:.2e}")
    print(f"  M0:     bits={BASE_QUANT['M0'].bits}, lsb={BASE_QUANT['M0'].lsb:.2e}")

    print("-" * 70)
    print("\n示例：从 x17 提取参数")
    example_x17 = (271.396, 0.001912, 0.001232, 0.9583, 4.3919, 6.2226,
                   5.5675, 4.737e-9, 9.426e-15, -5.783e-9, 2.627e-10,
                   5.099e-6, 1.514e-6, 3.522e-8, -7.336e-8, 350.5, 99.65)
    print(f"半长轴偏差 a_delta = X[0] = {example_x17[0]} m")
    print(f"偏心率 e = X[2] = {example_x17[2]}")
    print(f"平近点角 M0 = X[6] = {example_x17[6]} rad")
    print("=" * 70)
