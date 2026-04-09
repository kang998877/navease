#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
RTCM3编码器
基于cssrlib和rtcm3e.c实现RTCM3消息编码

支持的消息类型:
- MT1019: GPS星历
- MT1020: GLONASS星历
- MT1042: BDS星历
- MT1044: QZSS星历
- MT1045: Galileo F/NAV星历
- MT1046: Galileo I/NAV星历
"""

import struct
import numpy as np
from typing import List, Dict, Any, Optional
from datetime import datetime
import logging

# 导入kst_rtcm模块
from kst_rtcm.gnss import Eph, Geph, uGNSS, sat2prn, time2gpst, timediff, epoch2time
from kst_rtcm.gnss import gpst2time, timeadd, gpst2utc, time2epoch, gtime_t, rCST
import math
from math import floor


class BitBuffer:
    """位缓冲区，用于RTCM消息的位级操作"""
    
    def __init__(self, max_size=4096):
        """初始化位缓冲区"""
        self.buffer = bytearray(max_size)
        self.bit_pos = 0
        
    def setbitu(self, pos: int, length: int, value: int):
        """设置无符号整数"""
        for i in range(length):
            if value & (1 << (length - 1 - i)):
                byte_pos = (pos + i) // 8
                bit_pos = (pos + i) % 8
                self.buffer[byte_pos] |= (0x80 >> bit_pos)
    
    def setbits(self, pos: int, length: int, value: int):
        """设置有符号整数（二进制补码表示）"""
        if value < 0:
            value = (1 << length) + value  # 二进制补码
        self.setbitu(pos, length, value)
    
    def setbitg(self, pos: int, length: int, value: int):
        """设置符号幅度表示的整数
        
        符号幅度表示：第1位是符号位（0=正，1=负），后续bits是幅度的绝对值
        这是GLONASS星历数据使用的格式
        
        参数:
            pos: 起始位位置
            length: 总长度（包括符号位）
            value: 要设置的值（可正可负）
        """
        # 设置符号位：负数为1，正数/零为0
        self.setbitu(pos, 1, 1 if value < 0 else 0)
        # 设置幅度：使用绝对值
        self.setbitu(pos + 1, length - 1, abs(value))
    
    def get_bytes(self, byte_len: int) -> bytes:
        """获取字节数组"""
        return bytes(self.buffer[:byte_len])
    
    def reset(self):
        """重置缓冲区"""
        self.buffer = bytearray(len(self.buffer))
        self.bit_pos = 0


class RTCM3Encoder:
    """RTCM3消息编码器"""
    
    # RTCM3常数
    PREAMBLE = 0xD3
    
    def __init__(self, logger=None):
        """
        初始化RTCM3编码器
        
        参数:
            logger: 可选的日志记录器，如果不提供则使用标准logging
        """
        if logger is None:
            self.logger = logging.getLogger('rtcm3e')
        else:
            self.logger = logger
        self.buffer = BitBuffer(4096)
        
    def encode_gps_ephemeris(self, eph: Any) -> bytes:
        """
        编码GPS星历为RTCM3 MT1019消息
        
        参数:
            eph: GPS星历数据（cssrlib.Eph对象）
        
        返回:
            bytes: RTCM3消息（包含前导码、长度、数据、CRC）
        """
        try:
            self.buffer.reset()
            i = 24  # 跳过前导码、保留位和长度字段
            
            # 提取PRN
            sys, prn = sat2prn(eph.sat)
            if sys != uGNSS.GPS:
                raise ValueError("不是GPS卫星")
            
            # 计算各参数的整数表示
            week   = eph.week % 1024
            if eph.toes != 0 and eph.tocs != 0:
                toe = self._round(eph.toes / 16.0)
                toc = self._round(eph.tocs / 16.0)
            else:
                _,toe = time2gpst(eph.toe)
                _,toc = time2gpst(eph.toc)
                toe = self._round(toe / 16.0)
                toc = self._round(toc / 16.0)
            # toe    = self._round(eph.toes / 16.0)
            # toc    = self._round(eph.tocs / 16.0)
            sqrtA  = self._round_u(np.sqrt(eph.A) / rCST.P2_19)
            e      = self._round_u(eph.e / rCST.P2_33)
            i0     = self._round(eph.i0 / rCST.P2_31 / rCST.SC2RAD)
            OMG0   = self._round(eph.OMG0 / rCST.P2_31 / rCST.SC2RAD)
            omg    = self._round(eph.omg / rCST.P2_31 / rCST.SC2RAD)
            M0     = self._round(eph.M0 / rCST.P2_31 / rCST.SC2RAD)
            deln   = self._round(eph.deln / rCST.P2_43 / rCST.SC2RAD)
            idot   = self._round(eph.idot / rCST.P2_43 / rCST.SC2RAD)
            OMGd   = self._round(eph.OMGd / rCST.P2_43 / rCST.SC2RAD)
            crs    = self._round(eph.crs / rCST.P2_5)
            crc    = self._round(eph.crc / rCST.P2_5)
            cus    = self._round(eph.cus / rCST.P2_29)
            cuc    = self._round(eph.cuc / rCST.P2_29)
            cis    = self._round(eph.cis / rCST.P2_29)
            cic    = self._round(eph.cic / rCST.P2_29)
            af0    = self._round(eph.af0 / rCST.P2_31)
            af1    = self._round(eph.af1 / rCST.P2_43)
            af2    = self._round(eph.af2 / rCST.P2_55)
            tgd    = self._round(eph.tgd / rCST.P2_31) if isinstance(eph.tgd, (int, float)) else self._round(eph.tgd[0] / rCST.P2_31)
            
            # 编码消息 (MT1019格式)
            self.buffer.setbitu(i, 12, 1019); i += 12  # Message Type
            self.buffer.setbitu(i, 6, prn); i += 6     # Satellite ID
            self.buffer.setbitu(i, 10, week); i += 10  # GPS Week
            self.buffer.setbitu(i, 4, eph.sva if hasattr(eph, 'sva') else 0); i += 4  # SV accuracy
            self.buffer.setbitu(i, 2, eph.code if hasattr(eph, 'code') else 0); i += 2  # Code on L2
            self.buffer.setbits(i, 14, idot); i += 14  # IDOT
            self.buffer.setbitu(i, 8, eph.iode if hasattr(eph, 'iode') else 0); i += 8  # IODE
            self.buffer.setbitu(i, 16, toc); i += 16   # toc
            self.buffer.setbits(i, 8, af2); i += 8     # af2
            self.buffer.setbits(i, 16, af1); i += 16   # af1
            self.buffer.setbits(i, 22, af0); i += 22   # af0
            self.buffer.setbitu(i, 10, eph.iodc if hasattr(eph, 'iodc') else 0); i += 10  # IODC
            self.buffer.setbits(i, 16, crs); i += 16   # Crs
            self.buffer.setbits(i, 16, deln); i += 16  # Delta n
            self.buffer.setbits(i, 32, M0); i += 32    # M0
            self.buffer.setbits(i, 16, cuc); i += 16   # Cuc
            self.buffer.setbitu(i, 32, e); i += 32     # e
            self.buffer.setbits(i, 16, cus); i += 16   # Cus
            self.buffer.setbitu(i, 32, sqrtA); i += 32  # sqrt(A)
            self.buffer.setbitu(i, 16, toe); i += 16   # toe
            self.buffer.setbits(i, 16, cic); i += 16   # Cic
            self.buffer.setbits(i, 32, OMG0); i += 32  # OMEGA0
            self.buffer.setbits(i, 16, cis); i += 16   # Cis
            self.buffer.setbits(i, 32, i0); i += 32    # i0
            self.buffer.setbits(i, 16, crc); i += 16   # Crc
            self.buffer.setbits(i, 32, omg); i += 32   # omega
            self.buffer.setbits(i, 24, OMGd); i += 24  # OMEGA DOT
            self.buffer.setbits(i, 8, tgd); i += 8     # TGD
            self.buffer.setbitu(i, 6, eph.svh if hasattr(eph, 'svh') else 0); i += 6  # SV health
            self.buffer.setbitu(i, 1, eph.flag if hasattr(eph, 'flag') else 0); i += 1  # L2 P data flag
            self.buffer.setbitu(i, 1, 1 if hasattr(eph, 'fit') and eph.fit > 0.0 else 0); i += 1  # Fit interval
            
            # 生成完整的RTCM消息
            return self._build_message(i)
            
        except Exception as e:
            self.logger.error(f"编码GPS星历失败: {e}")
            raise
    
    def encode_bds_ephemeris(self, eph: Any) -> bytes:
        """
        编码BDS星历为RTCM3 MT1042消息
        
        参数:
            eph: BDS星历数据
        
        返回:
            bytes: RTCM3消息
        """
        try:
            self.buffer.reset()
            i = 24
            
            # 提取PRN
            sys, prn = sat2prn(eph.sat)
            if sys != uGNSS.BDS:
                raise ValueError("不是BDS卫星")
            
            # 计算各参数
            week   = eph.week % 8192
            if eph.toes != 0 and eph.tocs != 0:
                toe = self._round(eph.toes / 8.0)
                toc = self._round(eph.tocs / 8.0)
            else:
                _,toe = time2gpst(eph.toe)
                _,toc = time2gpst(eph.toc)
                toe = self._round((toe - 14 )/ 8.0)
                toc = self._round((toc - 14) / 8.0)
            # toe    = self._round(eph.toes / 8.0)
            # toc    = self._round(eph.tocs / 8.0)
            sqrtA  = self._round_u(np.sqrt(eph.A) / rCST.P2_19)
            e      = self._round_u(eph.e / rCST.P2_33)
            i0     = self._round(eph.i0 / rCST.P2_31 / rCST.SC2RAD)
            OMG0   = self._round(eph.OMG0 / rCST.P2_31 / rCST.SC2RAD)
            omg    = self._round(eph.omg / rCST.P2_31 / rCST.SC2RAD)
            M0     = self._round(eph.M0 / rCST.P2_31 / rCST.SC2RAD)
            deln   = self._round(eph.deln / rCST.P2_43 / rCST.SC2RAD)
            idot   = self._round(eph.idot / rCST.P2_43 / rCST.SC2RAD)
            OMGd   = self._round(eph.OMGd / rCST.P2_43 / rCST.SC2RAD)
            crs    = self._round(eph.crs / rCST.P2_6)
            crc    = self._round(eph.crc / rCST.P2_6)
            cus    = self._round(eph.cus / rCST.P2_31)
            cuc    = self._round(eph.cuc / rCST.P2_31)
            cis    = self._round(eph.cis / rCST.P2_31)
            cic    = self._round(eph.cic / rCST.P2_31)
            af0    = self._round(eph.af0 / rCST.P2_33)
            af1    = self._round(eph.af1 / rCST.P2_50)
            af2    = self._round(eph.af2 / rCST.P2_66)
            tgd1   = self._round(eph.tgd / 1e-10) if isinstance(eph.tgd, (int, float)) else self._round(eph.tgd[0] / 1e-10)
            tgd2   = self._round(eph.tgd_b / 1e-10) if hasattr(eph, 'tgd_b') else 0
            
            # 编码消息 (MT1042格式)
            self.buffer.setbitu(i, 12, 1042); i += 12  # Message Type
            self.buffer.setbitu(i, 6, prn); i += 6     # Satellite ID
            self.buffer.setbitu(i, 13, week); i += 13  # BDS Week
            self.buffer.setbitu(i, 4, eph.sva); i += 4  # SV accuracy
            self.buffer.setbits(i, 14, idot); i += 14  # IDOT
            self.buffer.setbitu(i, 5, eph.iode); i += 5  # AODE
            self.buffer.setbitu(i, 17, toc); i += 17   # toc
            self.buffer.setbits(i, 11, af2); i += 11   # af2
            self.buffer.setbits(i, 22, af1); i += 22   # af1
            self.buffer.setbits(i, 24, af0); i += 24   # af0
            self.buffer.setbitu(i, 5, eph.iodc); i += 5  # AODC
            self.buffer.setbits(i, 18, crs); i += 18   # Crs
            self.buffer.setbits(i, 16, deln); i += 16  # Delta n
            self.buffer.setbits(i, 32, M0); i += 32    # M0
            self.buffer.setbits(i, 18, cuc); i += 18   # Cuc
            self.buffer.setbitu(i, 32, e); i += 32     # e
            self.buffer.setbits(i, 18, cus); i += 18   # Cus
            self.buffer.setbitu(i, 32, sqrtA); i += 32  # sqrt(A)
            self.buffer.setbitu(i, 17, toe); i += 17   # toe
            self.buffer.setbits(i, 18, cic); i += 18   # Cic
            self.buffer.setbits(i, 32, OMG0); i += 32  # OMEGA0
            self.buffer.setbits(i, 18, cis); i += 18   # Cis
            self.buffer.setbits(i, 32, i0); i += 32    # i0
            self.buffer.setbits(i, 18, crc); i += 18   # Crc
            self.buffer.setbits(i, 32, omg); i += 32   # omega
            self.buffer.setbits(i, 24, OMGd); i += 24  # OMEGA DOT
            self.buffer.setbits(i, 10, tgd1); i += 10  # TGD1
            self.buffer.setbits(i, 10, tgd2); i += 10  # TGD2
            self.buffer.setbitu(i, 1, eph.svh); i += 1  # SV health
            
            return self._build_message(i)
            
        except Exception as e:
            self.logger.error(f"编码BDS星历失败: {e}")
            raise
    
    def encode_qzss_ephemeris(self, eph: Any) -> bytes:
        """
        编码QZSS星历为RTCM3 MT1044消息
        
        参数:
            eph: QZSS星历数据
        
        返回:
            bytes: RTCM3消息
        """
        try:
            self.buffer.reset()
            i = 24
            
            # 提取PRN
            sys, prn = sat2prn(eph.sat)
            if sys != uGNSS.QZS:
                raise ValueError("不是QZSS卫星")
            
            # 计算各参数（类似GPS但有差异）
            week   = eph.week % 1024

            if eph.toes != 0 and eph.tocs != 0:
                toe = self._round(eph.toes / 16.0)
                toc = self._round(eph.tocs / 16.0)
            else:
                _,toe = time2gpst(eph.toe)
                _,toc = time2gpst(eph.toc)
                toe = self._round(toe / 16.0)
                toc = self._round(toc / 16.0)
            # toe    = self._round(eph.toes / 16.0)
            # toc    = self._round(eph.tocs / 16.0)
            sqrtA  = self._round_u(np.sqrt(eph.A) / rCST.P2_19)
            e      = self._round_u(eph.e / rCST.P2_33)
            i0     = self._round(eph.i0 / rCST.P2_31 / rCST.SC2RAD)
            OMG0   = self._round(eph.OMG0 / rCST.P2_31 / rCST.SC2RAD)
            omg    = self._round(eph.omg / rCST.P2_31 / rCST.SC2RAD)
            M0     = self._round(eph.M0 / rCST.P2_31 / rCST.SC2RAD)
            deln   = self._round(eph.deln / rCST.P2_43 / rCST.SC2RAD)
            idot   = self._round(eph.idot / rCST.P2_43 / rCST.SC2RAD)
            OMGd   = self._round(eph.OMGd / rCST.P2_43 / rCST.SC2RAD)
            crs    = self._round(eph.crs / rCST.P2_5)
            crc    = self._round(eph.crc / rCST.P2_5)
            cus    = self._round(eph.cus / rCST.P2_29)
            cuc    = self._round(eph.cuc / rCST.P2_29)
            cis    = self._round(eph.cis / rCST.P2_29)
            cic    = self._round(eph.cic / rCST.P2_29)
            af0    = self._round(eph.af0 / rCST.P2_31)
            af1    = self._round(eph.af1 / rCST.P2_43)
            af2    = self._round(eph.af2 / rCST.P2_55)
            tgd    = self._round(eph.tgd / rCST.P2_31) if isinstance(eph.tgd, (int, float)) else self._round(eph.tgd[0] / rCST.P2_31)
            
            # 编码消息 (MT1044格式)
            self.buffer.setbitu(i, 12, 1044); i += 12  # Message Type
            self.buffer.setbitu(i, 4, prn - 192); i += 4  # Satellite ID (PRN-192)
            self.buffer.setbitu(i, 16, toc); i += 16   # toc
            self.buffer.setbits(i, 8, af2); i += 8     # af2
            self.buffer.setbits(i, 16, af1); i += 16   # af1
            self.buffer.setbits(i, 22, af0); i += 22   # af0
            self.buffer.setbitu(i, 8, eph.iode); i += 8  # IODE
            self.buffer.setbits(i, 16, crs); i += 16   # Crs
            self.buffer.setbits(i, 16, deln); i += 16  # Delta n
            self.buffer.setbits(i, 32, M0); i += 32    # M0
            self.buffer.setbits(i, 16, cuc); i += 16   # Cuc
            self.buffer.setbitu(i, 32, e); i += 32     # e
            self.buffer.setbits(i, 16, cus); i += 16   # Cus
            self.buffer.setbitu(i, 32, sqrtA); i += 32  # sqrt(A)
            self.buffer.setbitu(i, 16, toe); i += 16   # toe
            self.buffer.setbits(i, 16, cic); i += 16   # Cic
            self.buffer.setbits(i, 32, OMG0); i += 32  # OMEGA0
            self.buffer.setbits(i, 16, cis); i += 16   # Cis
            self.buffer.setbits(i, 32, i0); i += 32    # i0
            self.buffer.setbits(i, 16, crc); i += 16   # Crc
            self.buffer.setbits(i, 32, omg); i += 32   # omega
            self.buffer.setbits(i, 24, OMGd); i += 24  # OMEGA DOT
            self.buffer.setbits(i, 14, idot); i += 14  # IDOT
            self.buffer.setbitu(i, 2, eph.code); i += 2  # Code on L2
            self.buffer.setbitu(i, 10, week); i += 10  # GPS Week
            self.buffer.setbitu(i, 4, eph.sva); i += 4  # SV accuracy
            self.buffer.setbitu(i, 6, eph.svh); i += 6  # SV health
            self.buffer.setbits(i, 8, tgd); i += 8     # TGD
            self.buffer.setbitu(i, 10, eph.iodc); i += 10  # IODC
            self.buffer.setbitu(i, 1, 0 if eph.fit == 0 else 1); i += 1  # Fit interval
            
            return self._build_message(i)
            
        except Exception as e:
            self.logger.error(f"编码QZSS星历失败: {e}")
            raise
    
    def encode_gal_inav_ephemeris(self, eph: Any) -> bytes:
        """
        编码Galileo I/NAV星历为RTCM3 MT1046消息
        
        参数:
            eph: Galileo星历数据
        
        返回:
            bytes: RTCM3消息
        """
        try:
            self.buffer.reset()
            i = 24
            
            # 提取PRN
            sys, prn = sat2prn(eph.sat)
            if sys != uGNSS.GAL:
                raise ValueError("不是Galileo卫星")
            
            # 计算各参数
            if eph.week > 2048:
                week = eph.week -1024 # 兼容部分数据用的是GPS week
            else:
                week = eph.week % 4096  # GST week = GAL week - 1024
            if eph.toes != 0 and eph.tocs != 0:
                toe = self._round(eph.toes / 60.0)
                toc = self._round(eph.tocs / 60.0)
            else:
                _,toe = time2gpst(eph.toe)
                _,toc = time2gpst(eph.toc)
                toe = self._round(toe / 60.0)
                toc = self._round(toc / 60.0)
            # toe    = self._round(eph.toes / 60.0)
            # toc    = self._round(eph.tocs / 60.0)
            sqrtA  = self._round_u(np.sqrt(eph.A) / rCST.P2_19)
            e      = self._round_u(eph.e / rCST.P2_33)
            i0     = self._round(eph.i0 / rCST.P2_31 / rCST.SC2RAD)
            OMG0   = self._round(eph.OMG0 / rCST.P2_31 / rCST.SC2RAD)
            omg    = self._round(eph.omg / rCST.P2_31 / rCST.SC2RAD)
            M0     = self._round(eph.M0 / rCST.P2_31 / rCST.SC2RAD)
            deln   = self._round(eph.deln / rCST.P2_43 / rCST.SC2RAD)
            idot   = self._round(eph.idot / rCST.P2_43 / rCST.SC2RAD)
            OMGd   = self._round(eph.OMGd / rCST.P2_43 / rCST.SC2RAD)
            crs    = self._round(eph.crs / rCST.P2_5)
            crc    = self._round(eph.crc / rCST.P2_5)
            cus    = self._round(eph.cus / rCST.P2_29)
            cuc    = self._round(eph.cuc / rCST.P2_29)
            cis    = self._round(eph.cis / rCST.P2_29)
            cic    = self._round(eph.cic / rCST.P2_29)
            af0    = self._round(eph.af0 / rCST.P2_34)
            af1    = self._round(eph.af1 / rCST.P2_46)
            af2    = self._round(eph.af2 / rCST.P2_59)
            bgd1   = self._round(eph.tgd / rCST.P2_32) if isinstance(eph.tgd, (int, float)) else self._round(eph.tgd[0] / rCST.P2_32)  # E5a/E1
            bgd2   = self._round(eph.tgd_b / rCST.P2_32) if hasattr(eph, 'tgd_b') else 0  # E5b/E1
            
            # 解析健康状态
            oshs1  = (eph.svh >> 7) & 3  # E5b SVH
            osdvs1 = (eph.svh >> 6) & 1  # E5b DVS
            oshs2  = (eph.svh >> 1) & 3  # E1 SVH
            osdvs2 = (eph.svh >> 0) & 1  # E1 DVS
            
            # 编码消息 (MT1046格式)
            self.buffer.setbitu(i, 12, 1046); i += 12  # Message Type
            self.buffer.setbitu(i, 6, prn); i += 6     # Satellite ID
            self.buffer.setbitu(i, 12, week); i += 12  # GST Week
            self.buffer.setbitu(i, 10, eph.iode); i += 10  # IODnav
            self.buffer.setbitu(i, 8, eph.sva); i += 8  # SV SISA
            self.buffer.setbits(i, 14, idot); i += 14  # IDOT
            self.buffer.setbitu(i, 14, toc); i += 14   # toc
            self.buffer.setbits(i, 6, af2); i += 6     # af2
            self.buffer.setbits(i, 21, af1); i += 21   # af1
            self.buffer.setbits(i, 31, af0); i += 31   # af0
            self.buffer.setbits(i, 16, crs); i += 16   # Crs
            self.buffer.setbits(i, 16, deln); i += 16  # Delta n
            self.buffer.setbits(i, 32, M0); i += 32    # M0
            self.buffer.setbits(i, 16, cuc); i += 16   # Cuc
            self.buffer.setbitu(i, 32, e); i += 32     # e
            self.buffer.setbits(i, 16, cus); i += 16   # Cus
            self.buffer.setbitu(i, 32, sqrtA); i += 32  # sqrt(A)
            self.buffer.setbitu(i, 14, toe); i += 14   # toe
            self.buffer.setbits(i, 16, cic); i += 16   # Cic
            self.buffer.setbits(i, 32, OMG0); i += 32  # OMEGA0
            self.buffer.setbits(i, 16, cis); i += 16   # Cis
            self.buffer.setbits(i, 32, i0); i += 32    # i0
            self.buffer.setbits(i, 16, crc); i += 16   # Crc
            self.buffer.setbits(i, 32, omg); i += 32   # omega
            self.buffer.setbits(i, 24, OMGd); i += 24  # OMEGA DOT
            self.buffer.setbits(i, 10, bgd1); i += 10  # BGD E5a/E1
            self.buffer.setbits(i, 10, bgd2); i += 10  # BGD E5b/E1
            self.buffer.setbitu(i, 2, oshs2); i += 2   # E1 SVH
            self.buffer.setbitu(i, 1, osdvs2); i += 1  # E1 DVS
            self.buffer.setbitu(i, 2, oshs1); i += 2   # E5b SVH
            self.buffer.setbitu(i, 1, osdvs1); i += 1  # E5b DVS
            self.buffer.setbitu(i, 2, 0); i += 2       # reserved
            
            return self._build_message(i)
            
        except Exception as e:
            self.logger.error(f"编码Galileo星历失败: {e}")
            raise
    
    def encode_glonass_ephemeris(self, geph: Any) -> bytes:
        """
        编码GLONASS星历为RTCM3 MT1020消息
        
        参数:
            geph: GLONASS星历数据 (Geph对象)
        
        返回:
            bytes: RTCM3消息
        
        注意:
            GLONASS使用PZ-90坐标系统，而非Keplerian轨道参数
        """
        try:
            self.buffer.reset()
            i = 24
            
            # 提取PRN
            sys, prn = sat2prn(geph.sat)
            if sys != uGNSS.GLO:
                raise ValueError("不是GLONASS卫星")
            
            # 频率通道号 (FCN: -7 到 +6, 编码时加7: 0-13)
            fcn = int(geph.frq) + 7

            # 获取时间参数
            tk_h = getattr(geph, 'tk_h', 0)
            tk_m = getattr(geph, 'tk_m', 0)
            tk_s = getattr(geph, 'tk_s', 0)
            NT = getattr(geph, 'NT', 0)
            tb = getattr(geph, 'tb', 0)
            
            # 如果时间参数都为0，但tof和toe存在，则计算这些参数
            if (tk_h == 0 and tk_m == 0 and tk_s == 0 and NT == 0 and tb == 0):
                if hasattr(geph, 'tof') and geph.tof is not None:
                    # 计算 tk_h, tk_m, tk_s, NT
                    # time of frame within day (utc(su) + 3 hr)
                    time_tof = timeadd(gpst2utc(geph.tof), 10800.0)  # +3小时
                    ep = time2epoch(time_tof)
                    tk_h = int(ep[3])
                    tk_m = int(ep[4])
                    tk_s = round(ep[5] / 30.0)  # 30秒间隔
                    
                    # 计算NT: 闰年1月1日起的天数
                    # ep[0]=floor(ep[0]/4.0)*4.0; ep[1]=ep[2]=1.0;
                    ep_jan1 = list(ep)
                    ep_jan1[0] = floor(ep[0] / 4.0) * 4.0  # 最近的闰年
                    ep_jan1[1] = 1.0  # 1月
                    ep_jan1[2] = 1.0  # 1日
                    ep_jan1[3] = 0.0
                    ep_jan1[4] = 0.0
                    ep_jan1[5] = 0.0
                    time_jan1 = epoch2time(ep_jan1)
                    NT = int(floor(timediff(time_tof, time_jan1) / 86400.0 + 1.0))
                
                if hasattr(geph, 'toe') and geph.toe is not None:
                    # 计算 tb
                    # index of time interval within day (utc(su) + 3 hr)
                    time_toe = timeadd(gpst2utc(geph.toe), 10800.0)  # +3小时
                    ep_toe = time2epoch(time_toe)
                    # tb: 15分钟间隔的索引 (900秒)
                    tb = round((ep_toe[3]*3600.0 + ep_toe[4]*60.0 + ep_toe[5]) / 900.0)
            
            # 位置、速度、加速度 (PZ-90坐标系)
            # 单位转换: m -> km (除以1000), 然后按标度因子编码
            pos = [self._round(geph.pos[j] / rCST.P2_11 / 1e3) for j in range(3)]
            vel = [self._round(geph.vel[j] / rCST.P2_20 / 1e3) for j in range(3)]
            acc = [self._round(geph.acc[j] / rCST.P2_30 / 1e3) for j in range(3)]
            
            # 时钟参数
            gamn  = self._round(geph.gamn / rCST.P2_40)
            taun  = self._round(geph.taun / rCST.P2_30)
            dtaun = self._round(geph.dtaun / rCST.P2_30)
            
            # 数据龄期 (En)
            age = int(geph.age) if hasattr(geph, 'age') else 0
            
            # 编码消息 (MT1020格式)
            self.buffer.setbitu(i, 12, 1020); i += 12  # Message Type
            self.buffer.setbitu(i, 6, prn); i += 6      # Satellite ID
            self.buffer.setbitu(i, 5, fcn); i += 5      # Satellite Frequency Channel Number
            self.buffer.setbitu(i, 4, 0); i += 4        # Almanac health, P1
            self.buffer.setbitu(i, 5, tk_h); i += 5     # tk hours
            self.buffer.setbitu(i, 6, tk_m); i += 6     # tk minutes
            self.buffer.setbitu(i, 1, tk_s); i += 1     # tk seconds (30s interval)
            self.buffer.setbitu(i, 1, geph.svh); i += 1 # Bn (health)
            self.buffer.setbitu(i, 1, 0); i += 1        # P2
            self.buffer.setbitu(i, 7, tb); i += 7       # tb (15min interval)
            
            # X,Y,Z 坐标及其导数 (速度、加速度)
            # 注意：GLONASS使用符号幅度表示(setbitg)而非二进制补码(setbits)
            self.buffer.setbitg(i, 24, vel[0]); i += 24 # xn dot (velocity X)
            self.buffer.setbitg(i, 27, pos[0]); i += 27 # xn (position X)
            self.buffer.setbitg(i, 5, acc[0]); i += 5   # xn double dot (acceleration X)
            self.buffer.setbitg(i, 24, vel[1]); i += 24 # yn dot (velocity Y)
            self.buffer.setbitg(i, 27, pos[1]); i += 27 # yn (position Y)
            self.buffer.setbitg(i, 5, acc[1]); i += 5   # yn double dot (acceleration Y)
            self.buffer.setbitg(i, 24, vel[2]); i += 24 # zn dot (velocity Z)
            self.buffer.setbitg(i, 27, pos[2]); i += 27 # zn (position Z)
            self.buffer.setbitg(i, 5, acc[2]); i += 5   # zn double dot (acceleration Z)
            
            self.buffer.setbitu(i, 1, 0); i += 1        # P3
            self.buffer.setbitg(i, 11, gamn); i += 11   # gamma_n (relative freq bias)
            self.buffer.setbitu(i, 3, 0); i += 3        # P, ln (GLONASS-M)
            self.buffer.setbitg(i, 22, taun); i += 22   # tau_n (SV clock bias)
            self.buffer.setbitg(i, 5, dtaun); i += 5    # delta tau_n (L1/L2 bias)
            self.buffer.setbitu(i, 5, age); i += 5      # En (age of data)
            self.buffer.setbitu(i, 1, 0); i += 1        # P4
            self.buffer.setbitu(i, 4, 0); i += 4        # FT (user range accuracy index)
            self.buffer.setbitu(i, 11, NT); i += 11     # NT (calendar day number)
            self.buffer.setbitu(i, 2, 0); i += 2        # M (GLONASS-M satellite type)
            self.buffer.setbitu(i, 1, 0); i += 1        # additional data availability
            self.buffer.setbitu(i, 11, 0); i += 11      # NA (day number in 4-year period)
            self.buffer.setbitu(i, 32, 0); i += 32      # tau_c (GLONASS time correction)
            self.buffer.setbitu(i, 5, 0); i += 5        # N4 (4-year interval number)
            self.buffer.setbitu(i, 22, 0); i += 22      # tau_GPS (GLONASS-GPS time offset)
            self.buffer.setbitu(i, 1, 0); i += 1        # ln (health flag)
            self.buffer.setbitu(i, 7, 0); i += 7        # reserved
            
            return self._build_message(i)
            
        except Exception as e:
            self.logger.error(f"编码GLONASS星历失败: {e}")
            raise
    
    def encode_ephemeris(self, eph: Any, sys: int = None) -> bytes:
        """
        通用星历编码接口
        
        参数:
            eph: 星历数据 (Eph或Geph对象)
            sys: GNSS系统（如果为None，自动检测）
        
        返回:
            bytes: RTCM3消息
        
        注意:
            GLONASS使用Geph对象，其他系统使用Eph对象
        """
        if sys is None:
            sys, _ = sat2prn(eph.sat)
        
        if sys == uGNSS.GPS:
            return self.encode_gps_ephemeris(eph)
        elif sys == uGNSS.BDS:
            return self.encode_bds_ephemeris(eph)
        elif sys == uGNSS.QZS:
            return self.encode_qzss_ephemeris(eph)
        elif sys == uGNSS.GAL:
            return self.encode_gal_inav_ephemeris(eph)
        elif sys == uGNSS.GLO:
            return self.encode_glonass_ephemeris(eph)
        else:
            raise ValueError(f"不支持的GNSS系统: {sys}")
    
    def encode_multiple_ephemeris(self, eph_list: List[Any]) -> List[bytes]:
        """
        批量编码星历
        
        参数:
            eph_list: 星历列表
        
        返回:
            List[bytes]: RTCM3消息列表
        """
        messages = []
        for eph in eph_list:
            try:
                msg = self.encode_ephemeris(eph)
                messages.append(msg)
            except Exception as e:
                self.logger.error(f"编码星历失败: {e}")
                continue
        
        return messages
    
    def _build_message(self, bit_length: int) -> bytes:
        """
        构建完整的RTCM消息（包含前导码、长度、数据、CRC）
        
        参数:
            bit_length: 消息的位长度
        
        返回:
            bytes: 完整的RTCM消息
        """
        # 计算消息长度（字节）
        msg_len = (bit_length -24 + 7) // 8
        
        # 构建消息头
        header = bytearray(3)
        header[0] = self.PREAMBLE
        header[1] = (msg_len >> 8) & 0x03
        header[2] = msg_len & 0xFF
        
        # 获取消息体
        msg_body = self.buffer.get_bytes(msg_len + 3)[3:]
        
        # 计算CRC24Q
        crc = self._crc24q(header + msg_body)
        
        # 组装完整消息
        full_message = header + msg_body + crc.to_bytes(3, 'big')
        
        return bytes(full_message)
    
    def _crc24q(self, data: bytes) -> int:
        """
        计算CRC24Q校验码
        
        参数:
            data: 输入数据
        
        返回:
            int: CRC24Q值
        """
        CRC24_POLY = 0x1864CFB
        crc = 0
        
        for byte in data:
            crc ^= (byte << 16)
            for _ in range(8):
                crc <<= 1
                if crc & 0x1000000:
                    crc ^= CRC24_POLY
        
        return crc & 0xFFFFFF
    
    def _round(self, value: float) -> int:
        """四舍五入到整数"""
        return int(np.floor(value + 0.5))
    
    def _round_u(self, value: float) -> int:
        """四舍五入到无符号整数"""
        return int(np.floor(value + 0.5))


def create_rtcm3_encoder(logger=None):
    """
    创建RTCM3编码器实例
    
    参数:
        logger: 可选的日志记录器
    
    返回:
        RTCM3Encoder: 编码器实例
    """
    return RTCM3Encoder(logger=logger)

