#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
EPO 差分星历数据结构定义

定义了差分编码所需的数据结构。
注意：GNSS常量、枚举、量化参数等已迁移到 cnav_param_names.py，
此处仅保留与 EPO 编码直接相关的数据结构。

主要导出：
- BlockHeader, StaticParameters, BaseOrbit, DeltaOrbit, SatelliteEPO: 核心数据结构
- EPOConfig: 编码配置
- load_quant_overrides_json, load_quant_overrides_by_sys_json, load_quant_config_json: 量化配置加载
"""

import sys
from pathlib import Path
from dataclasses import dataclass, field
from typing import Tuple, Dict, Any, Optional
import json

# quant_cfg.json 与本文件同目录（xh_epo/）
QUANT_CFG_DEFAULT_PATH = str(Path(__file__).parent / "quant_cfg.json")

# quant_cfg.json 与本文件同目录（xh_epo/）
QUANT_CFG_DEFAULT_PATH: str = str(Path(__file__).parent / "quant_cfg.json")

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
    from .cnav_param_names import (
        GNSSSystem, EpochInterval, OverflowStrategy,
        QuantizationParams,
        BASE_QUANT, DELTA_QUANT, STATIC_QUANT,
    )
    from .nav18_constants_provider import Nav18ConstantsProvider, default_provider
else:
    from xh_epo.cnav_param_names import (
        GNSSSystem, EpochInterval, OverflowStrategy,
        QuantizationParams,
        BASE_QUANT, DELTA_QUANT, STATIC_QUANT,
    )
    from xh_epo.nav18_constants_provider import Nav18ConstantsProvider, default_provider


def load_quant_config_json(path: str) -> Dict[str, Dict[str, Any]]:
    """
    加载完整的量化配置文件（你的 quant_cfg.json 格式）。

    文件格式（按系统区分）：
    {
      "G": {"DELTA_QUANT": {...}, "STATIC_QUANT": {...}},
      "C": {"DELTA_QUANT": {...}, "STATIC_QUANT": {...}},
      "E": {"DELTA_QUANT": {...}, "STATIC_QUANT": {...}},
      "R": {"DELTA_QUANT": {...}, "STATIC_QUANT": {...}},
      "J": {"DELTA_QUANT": {...}, "STATIC_QUANT": {...}}
    }

    返回：{sys_char: {DELTA_QUANT: {...}, STATIC_QUANT: {...}}}
    """
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"quant config json not found: {p}")
    obj = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(obj, dict):
        raise ValueError("quant config 必须是 JSON object")

    # 验证每个系统的配置结构
    valid_systems = {'G', 'C', 'E', 'R', 'J'}
    for sys_char, sys_config in obj.items():
        if sys_char not in valid_systems:
            raise ValueError(f"quant config 中的未知系统标识: {sys_char!r}")
        if not isinstance(sys_config, dict):
            raise ValueError(f"quant config[{sys_char}] 必须是 object")
        # 只验证存在哪些 key，不验证具体内容
        for key in sys_config.keys():
            if key not in ("DELTA_QUANT", "STATIC_QUANT", "BASE_QUANT"):
                raise ValueError(f"quant config[{sys_char}] 包含未知配置节: {key!r}")

    return obj


# ============================================================================
# 数据结构定义
# ============================================================================

@dataclass
class BlockHeader:
    """Block Header (64 bit)"""
    prn: int                    # 8 bit: 卫星编号 (1-255)
    system: GNSSSystem          # 3 bit: 系统标识
    start_week: int             # 13 bit: GPS周 (0-8191)
    start_tow: int              # 20 bit: 周内秒 (0-1048575, 不量化)
    num_epochs: int             # 5 bit: 历元数量 (1-32)
    epoch_interval: EpochInterval  # 4 bit: 历元间隔
    version: int                # 4 bit: 协议版本 (0-15)
    reserved: int = 0           # 7 bit: 预留 (从10bit减少到7bit)

    @property
    def total_bits(self) -> int:
        return 64


@dataclass
class StaticParameters:
    """Static Parameters（位宽由 STATIC_QUANT 决定）"""
    af0: float          # bits: STATIC_QUANT['af0'].bits
    af1: float          # bits: STATIC_QUANT['af1'].bits
    af2: float          # bits: STATIC_QUANT['af2'].bits
    tgd1: float         # bits: STATIC_QUANT['TGD1'].bits
    tgd2: float         # bits: STATIC_QUANT['TGD2'].bits
    health: int         # bits: STATIC_QUANT['health'].bits
    reserved: int = 0   # 4 bit: 预留

    @property
    def total_bits(self) -> int:
        # 与编码/解码实际写入 bit 流保持一致（避免文档/统计与真实不一致）
        return (
            STATIC_QUANT["af0"].bits
            + STATIC_QUANT["af1"].bits
            + STATIC_QUANT["af2"].bits
            + STATIC_QUANT["TGD1"].bits
            + STATIC_QUANT["TGD2"].bits
            + STATIC_QUANT["health"].bits
            + 4  # reserved
        )


@dataclass
class BaseOrbit:
    """Base Orbit（I-frame，位宽由 BASE_QUANT 决定）"""
    sqrt_A: float
    e: float
    i0: float
    Omega0: float
    omega: float
    M0: float
    Delta_n: float
    Omegadot: float
    sqrt_A_dot: float
    Delta_n_dot: float
    IDOT: float
    Crs: float
    Cuc: float
    Cus: float
    Cic: float
    Cis: float
    Crc: float

    @property
    def total_bits(self) -> int:
        return (
            BASE_QUANT["sqrt_A"].bits
            + BASE_QUANT["e"].bits
            + BASE_QUANT["i0"].bits
            + BASE_QUANT["Omega0"].bits
            + BASE_QUANT["omega"].bits
            + BASE_QUANT["M0"].bits
            + BASE_QUANT["Delta_n"].bits
            + BASE_QUANT["Omegadot"].bits
            + BASE_QUANT["sqrt_A_dot"].bits
            + BASE_QUANT["Delta_n_dot"].bits
            + BASE_QUANT["IDOT"].bits
            + BASE_QUANT["Crs"].bits
            + BASE_QUANT["Cuc"].bits
            + BASE_QUANT["Cus"].bits
            + BASE_QUANT["Cic"].bits
            + BASE_QUANT["Cis"].bits
            + BASE_QUANT["Crc"].bits
        )


@dataclass
class DeltaOrbit:
    """Delta Orbit（P-frame，位宽由 DELTA_QUANT 决定）"""
    delta_sqrt_A: float
    delta_e: float
    delta_i0: float
    delta_Omega0: float       # ΔΩ0'
    delta_omega: float
    delta_M0: float           # ΔM0'
    delta_Delta_n: float
    delta_Omegadot: float
    delta_sqrt_A_dot: float
    delta_Delta_n_dot: float
    delta_IDOT: float
    delta_Crs: float
    delta_Cuc: float
    delta_Cus: float
    delta_Cic: float
    delta_Cis: float
    delta_Crc: float

    @property
    def total_bits(self) -> int:
        return (
            DELTA_QUANT["sqrt_A"].bits
            + DELTA_QUANT["e"].bits
            + DELTA_QUANT["i0"].bits
            + DELTA_QUANT["Omega0"].bits
            + DELTA_QUANT["omega"].bits
            + DELTA_QUANT["M0"].bits
            + DELTA_QUANT["Delta_n"].bits
            + DELTA_QUANT["Omegadot"].bits
            + DELTA_QUANT["sqrt_A_dot"].bits
            + DELTA_QUANT["Delta_n_dot"].bits
            + DELTA_QUANT["IDOT"].bits
            + DELTA_QUANT["Crs"].bits
            + DELTA_QUANT["Cuc"].bits
            + DELTA_QUANT["Cus"].bits
            + DELTA_QUANT["Cic"].bits
            + DELTA_QUANT["Cis"].bits
            + DELTA_QUANT["Crc"].bits
        )


@dataclass
class SatelliteEPO:
    """单颗卫星的完整 EPO 数据"""
    header: BlockHeader
    static_params: StaticParameters
    base_orbit: BaseOrbit
    delta_orbits: list[DeltaOrbit]  # 20个 P-frames

    @property
    def total_bits(self) -> int:
        return (self.header.total_bits +
                self.static_params.total_bits +
                self.base_orbit.total_bits +
                sum(d.total_bits for d in self.delta_orbits))

    @property
    def total_bytes(self) -> float:
        return self.total_bits / 8.0


# ============================================================================
# 配置
# ============================================================================

@dataclass
class EPOConfig:
    """EPO 编码配置

    量化配置使用 quant_config_json 指向 xh_epo/quant_cfg.json（按系统区分的
    DELTA_QUANT 和 STATIC_QUANT）。BASE_QUANT 始终使用 cnav_param_names.py 中的 v2 预设。

    quant_config_json 为空字符串时自动使用 QUANT_CFG_DEFAULT_PATH（xh_epo/quant_cfg.json）。
    """
    version: int = 1
    # 量化配置文件路径（空字符串 → 自动使用 xh_epo/quant_cfg.json）
    quant_config_json: str = ""

    overflow_strategy: OverflowStrategy = OverflowStrategy.REPORT_ERROR
    byte_alignment: bool = False
    verbose: bool = True
    nav18_constants: Nav18ConstantsProvider = field(default_factory=default_provider)

    def __post_init__(self):
        if not self.quant_config_json:
            self.quant_config_json = QUANT_CFG_DEFAULT_PATH
