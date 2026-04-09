#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
EPO 量化和反量化函数

实现浮点数与量化整数之间的转换
"""

from typing import Tuple
from .epo_data_structures import QuantizationParams, OverflowStrategy


class QuantizationError(Exception):
    """量化错误"""
    pass


class OverflowError(QuantizationError):
    """溢出错误"""
    pass


def quantize(value: float, params: QuantizationParams,
             strategy: OverflowStrategy = OverflowStrategy.REPORT_ERROR) -> Tuple[int, bool]:
    """
    将浮点数量化为整数

    Args:
        value: 浮点数值
        params: 量化参数
        strategy: 溢出处理策略

    Returns:
        (quantized_value, overflow_flag)

    Raises:
        OverflowError: 当 strategy=REPORT_ERROR 且发生溢出时
    """
    # 量化
    quantized = round(value / params.lsb)

    # 检查溢出
    overflow = False
    if quantized > params.max_value:
        overflow = True
        if strategy == OverflowStrategy.SATURATE:
            quantized = params.max_value
        elif strategy == OverflowStrategy.REPORT_ERROR:
            raise OverflowError(
                f"Overflow: value={value}, quantized={quantized}, "
                f"max={params.max_value}, bits={params.bits}, lsb={params.lsb}"
            )
    elif quantized < params.min_value:
        overflow = True
        if strategy == OverflowStrategy.SATURATE:
            quantized = params.min_value
        elif strategy == OverflowStrategy.REPORT_ERROR:
            raise OverflowError(
                f"Underflow: value={value}, quantized={quantized}, "
                f"min={params.min_value}, bits={params.bits}, lsb={params.lsb}"
            )

    return int(quantized), overflow


def dequantize(quantized: int, params: QuantizationParams) -> float:
    """
    将量化整数反量化为浮点数

    Args:
        quantized: 量化整数
        params: 量化参数

    Returns:
        浮点数值
    """
    # 处理有符号整数（二进制补码）
    if params.signed:
        # 如果最高位为1（对于bits=32是2^31，对于bits=24是2^23等），表示负数
        # 使用 >= 而不是 >，因为 2^(bits-1) 正好是负数最小值的边界
        if quantized >= (1 << (params.bits - 1)):
            quantized -= (1 << params.bits)

    return quantized * params.lsb


def quantize_safe(value: float, params: QuantizationParams) -> int:
    """
    安全量化（饱和处理，不抛出异常）

    Args:
        value: 浮点数值
        params: 量化参数

    Returns:
        量化整数
    """
    quantized, _ = quantize(value, params, strategy=OverflowStrategy.SATURATE)
    return quantized
