#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Nav18 常量统一来源（Aref / dOMGref）

目标：
- 所有需要 Aref/dOMGref 的模块（pipeline、EPO 编码/解码等）都从这里取值
- 不引入 force_gps_* 这类“隐式开关”；用户想统一/想区分，直接改配置即可
"""

from __future__ import annotations

import json
from pathlib import Path
from dataclasses import dataclass
from typing import Dict, Optional, Iterable, Set

# nav18_constants.json 与本文件同目录（xh_epo/）
NAV18_CONSTANTS_DEFAULT_PATH = str(Path(__file__).parent / "nav18_constants.json")


def _parse_prn(sat_id: str) -> Optional[int]:
    # sat_id 形如 "G01" / "C06" / "E12" / "R05" / "J03"
    if not sat_id or len(sat_id) < 2:
        return None
    try:
        return int(sat_id[1:])
    except Exception:
        return None


@dataclass(frozen=True)
class Nav18Constants:
    """与 nav18_position_calculator.Nav18Constants 语义一致"""
    aref_m: float
    domgref_radps: float


@dataclass(frozen=True)
class Nav18ConstantsProvider:
    """
    统一常量提供器：按卫星（sat_id）输出 Aref/dOMGref。

    设计点：
    - aref_by_sat 优先级最高（例如精确指定 C06/C07 等）
    - 其次按系统 aref_by_sys（G/E/R/J/C...）
    - 对 BDS(C) 支持“按 PRN 集合区分 IGSO/GEO 与 MEO”的默认规则
    - dOMGref：domgref_by_sys 优先，否则用 domgref_radps 默认值
    """

    # 基础配置
    aref_by_sys: Dict[str, float]
    domgref_radps: float = -2.6e-9
    domgref_by_sys: Optional[Dict[str, float]] = None

    # 可选：按卫星覆盖（例如 {"C06": 42162200.0}）
    aref_by_sat: Optional[Dict[str, float]] = None

    # BDS 子类型（可选；若不提供则不做子分类）
    bds_meo_aref_m: Optional[float] = None
    bds_igso_geo_aref_m: Optional[float] = None
    bds_igso_geo_prns: Optional[Set[int]] = None

    def get_aref_m(self, sat_id: str) -> float:
        if self.aref_by_sat and sat_id in self.aref_by_sat:
            return float(self.aref_by_sat[sat_id])

        sys = sat_id[:1]
        if sys == "C" and self.bds_meo_aref_m is not None and self.bds_igso_geo_aref_m is not None:
            prn = _parse_prn(sat_id)
            if prn is not None and self.bds_igso_geo_prns and prn in self.bds_igso_geo_prns:
                return float(self.bds_igso_geo_aref_m)
            return float(self.bds_meo_aref_m)

        if sys in self.aref_by_sys:
            return float(self.aref_by_sys[sys])

        # 最后兜底：GPS
        return float(self.aref_by_sys.get("G", 26559710.0))

    def get_domgref_radps(self, sat_id: str) -> float:
        sys = sat_id[:1]
        if self.domgref_by_sys and sys in self.domgref_by_sys:
            return float(self.domgref_by_sys[sys])
        return float(self.domgref_radps)

    def get_constants(self, sat_id: str) -> Nav18Constants:
        return Nav18Constants(
            aref_m=self.get_aref_m(sat_id),
            domgref_radps=self.get_domgref_radps(sat_id),
        )


def default_provider_legacy() -> Nav18ConstantsProvider:
    """
    兼容旧工程默认值（保持历史行为，避免无配置时的隐式变化）：
    - G: 26559710
    - C: 42164200
    - E: 29599800
    - R: 25508000
    - J: 42164200
    - dOMGref: -2.6e-9
    """
    return Nav18ConstantsProvider(
        aref_by_sys={
            "G": 26559710.0,
            "C": 42164200.0,
            "E": 29599800.0,
            "R": 25508000.0,
            "J": 42164200.0,
            "I": 26559710.0,
        },
        domgref_radps=-2.6e-9,
    )


def default_provider() -> Nav18ConstantsProvider:
    """
    从 xh_epo/nav18_constants.json 加载默认常量（Aref/dOMGref），
    文件不存在时回退到 default_provider_legacy()。
    """
    p = Path(NAV18_CONSTANTS_DEFAULT_PATH)
    if p.exists():
        obj = json.loads(p.read_text(encoding="utf-8"))
        return build_provider_from_nav18_constants_section(obj)
    return default_provider_legacy()


def build_provider_from_nav18_constants_section(obj: dict) -> Nav18ConstantsProvider:
    """
    从 JSON 的 nav18_constants 段构建 provider。

    约定字段：
    - aref_by_sys: {"G":..., "E":..., "R":..., "J":...}  # C 可以不填，交给 bds 子段
    - domgref_radps: -2.6e-9
    - domgref_by_sys: {"G":..., ...} (可选)
    - aref_by_sat: {"C06":..., "C07":...} (可选)
    - bds:
        - meo_aref_m
        - igso_geo_aref_m
        - igso_geo_prns: [1,2,3,...]
    """
    if not isinstance(obj, dict):
        raise ValueError("nav18_constants 必须是对象")

    aref_by_sys = obj.get("aref_by_sys", {}) or {}
    if not isinstance(aref_by_sys, dict):
        raise ValueError("nav18_constants.aref_by_sys 必须是对象")

    domgref_radps = float(obj.get("domgref_radps", -2.6e-9))
    domgref_by_sys = obj.get("domgref_by_sys", None)
    if domgref_by_sys is not None and not isinstance(domgref_by_sys, dict):
        raise ValueError("nav18_constants.domgref_by_sys 必须是对象")

    aref_by_sat = obj.get("aref_by_sat", None)
    if aref_by_sat is not None and not isinstance(aref_by_sat, dict):
        raise ValueError("nav18_constants.aref_by_sat 必须是对象")

    bds = obj.get("bds", None)
    bds_meo_aref_m = None
    bds_igso_geo_aref_m = None
    bds_igso_geo_prns: Optional[Set[int]] = None
    if bds is not None:
        if not isinstance(bds, dict):
            raise ValueError("nav18_constants.bds 必须是对象")
        bds_meo_aref_m = float(bds.get("meo_aref_m"))
        bds_igso_geo_aref_m = float(bds.get("igso_geo_aref_m"))
        prns = bds.get("igso_geo_prns", None)
        if prns is not None:
            if not isinstance(prns, list):
                raise ValueError("nav18_constants.bds.igso_geo_prns 必须是数组")
            bds_igso_geo_prns = set(int(x) for x in prns)

    return Nav18ConstantsProvider(
        aref_by_sys={k: float(v) for k, v in aref_by_sys.items()},
        domgref_radps=domgref_radps,
        domgref_by_sys={k: float(v) for k, v in (domgref_by_sys or {}).items()} or None,
        aref_by_sat={k: float(v) for k, v in (aref_by_sat or {}).items()} or None,
        bds_meo_aref_m=bds_meo_aref_m,
        bds_igso_geo_aref_m=bds_igso_geo_aref_m,
        bds_igso_geo_prns=bds_igso_geo_prns,
    )


def default_bds_igso_geo_prns() -> Set[int]:
    """
    BDS 常见 IGSO/GEO PRN 集合（可在配置里覆盖）。
    说明：不同年代/星座有差异；这里给一个“够用默认值”，最终以用户配置为准。
    """
    geo = {1, 2, 3, 4, 5, 59, 60, 61, 62, 63}
    igso = {6, 7, 8, 9, 10, 13, 16}
    return set(geo | igso)











