#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Nav18 (17参) 星历参数的"等价规范化"工具。

动机：
- 供应商数据中偶发出现 e<0，同时伴随 ω/M0 发生 ~π 跳变（参数化分支切换）。
- 这会让差分统计出现 |Δω|≈π、|ΔM|≈π 的"假长尾"，但位置可能并未发生同量级跳变。
- 在不改变卫星位置计算结果的前提下，我们可以把记录转换到一个规范形式（canonical form）。

当前实现（仅在 e<0 时触发）：
- e := -e
- omega := omega + π
- M0 := M0 - π
- 最后对 omega/M0 做 wrap 到 (-π, π]，避免绝对值漂移

注意：
- 这是一种"等价表示"，解码后的 EE 字段可能与供应商原始数值不同，但位置/速度应保持一致。
"""

from __future__ import annotations

import math
from typing import Iterable, Sequence, Tuple, TypeVar

from .cnav_param_names import Nav18Cnav, wrap_pi


TSeq = TypeVar("TSeq", bound=Sequence[float])


def normalize_x17_e_omega_M0(x17: Sequence[float]) -> Tuple[float, ...]:
    """
    对单条 x17 做规范化；返回新 tuple（不修改输入）。

    x17 index（与项目约定一致）：
    - x17[2] = e
    - x17[5] = omega
    - x17[6] = M0
    """
    if len(x17) != 17:
        raise ValueError(f"x17 must have len==17, got {len(x17)}")
    e = float(x17[2])
    if e >= 0.0:
        return tuple(float(v) for v in x17)

    out = [float(v) for v in x17]
    out[2] = -out[2]
    out[5] = wrap_pi(out[5] + math.pi)
    out[6] = wrap_pi(out[6] - math.pi)
    return tuple(out)


def normalize_cnav(cnav: Nav18Cnav) -> Nav18Cnav:
    """
    对 Nav18Cnav 做规范化；返回新的 Nav18Cnav 对象（不修改输入）。

    参数说明：
    - e: 偏心率
    - omega: 近地点幅角
    - M0: 平近点角

    当 e < 0 时进行规范化：
    - e := -e
    - omega := omega + π
    - M0 := M0 - π
    """
    if cnav.e >= 0.0:
        return cnav

    # 规范化 e<0 的情况
    return Nav18Cnav(
        a_delta=cnav.a_delta,
        a_dot=cnav.a_dot,
        e=-cnav.e,
        i0=cnav.i0,
        Omega0=cnav.Omega0,
        omega=wrap_pi(cnav.omega + math.pi),
        M0=wrap_pi(cnav.M0 - math.pi),
        Delta_n=cnav.Delta_n,
        Delta_n_dot=cnav.Delta_n_dot,
        Omegadot=cnav.Omegadot,
        IDOT=cnav.IDOT,
        Cuc=cnav.Cuc,
        Cus=cnav.Cus,
        Cic=cnav.Cic,
        Cis=cnav.Cis,
        Crc=cnav.Crc,
        Crs=cnav.Crs,
    )



