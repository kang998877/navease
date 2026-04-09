"""
RTCM3 星历解析工具包 - 独立发行版

使用方法:
    # 方式1: 命令行
    python rtcm_eph_parser.py "data.bin"
    
    # 方式2: Python API
    from rtcm_parser_pkg import RTCEParser
    parser = RTCEParser()
    result = parser.parse_file("data.bin")
"""

import os
import sys
from pathlib import Path

# 获取当前包目录
_PKG_DIR = Path(__file__).resolve().parent
_LIB_DIR = _PKG_DIR / "libs"

# 添加 libs 到 Python 路径
if str(_LIB_DIR) not in sys.path:
    sys.path.insert(0, str(_LIB_DIR))

# 导入主要组件
from gnss import gpst2time, sat2id, uGNSS, Eph, Geph, gtime_t
from cssrlib import cssr
from rtcm import rtcm
from rtcm3 import sRTCM, RTCM3Decoder

# 版本
__version__ = "1.0.0"

__all__ = ["rtcm", "Eph", "Geph", "gtime_t", "RTCM3Decoder", "sRTCM"]