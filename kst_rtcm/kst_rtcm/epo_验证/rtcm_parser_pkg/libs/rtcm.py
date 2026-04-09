"""
RTCM 3 user interface

[1] RTCM Standard 10403.4, 2023
[2] IGS SSR Format version 1.00, 2020

"""

import numpy as np
import struct as st
import bitstruct as bs
from .cssrlib import cssr, sCSSR, sCType
from .gnss import prn2sat, uGNSS, sat2id, gpst2time, timediff, time2str, sat2prn
from .gnss import uTYP, uSIG, rSigRnx, bdt2time, bdt2gpst, glo2time, gpst2utc, gst2time
from .gnss import time2bdt, gpst2bdt, rCST, time2gpst, utc2gpst, timeadd
from .gnss import gtime_t, Eph, Obs, Geph, Seph
from .rtcm3 import sRTCM, RTCM3Decoder
from .rtcm3e import RTCM3Encoder

from crccheck.crc import Crc24LteA
from enum import IntEnum

# RTCM3 消息前导码
RTCM3_PREAMBULE = 0xD3


class rtcm(cssr):
    def __init__(self, foutname=None):
        super().__init__(foutname)
        self.len = 0
        self.monlevel = 0
        self.sysref = -1
        self.nsig_max = 4
        self.mask_pbias = False

        self.nrtk_r = {}

        # 初始化RTCM3编码器（避免每次编码都重新创建）
        self.rtcm3_encoder = RTCM3Encoder()
        self.rtcm3_decoder = RTCM3Decoder()
        self.msgtype = 0

        # 输入缓冲
        self.buffer = bytearray()

        # 解码结果属性
        self.eph = None
        self.geph = None
        self.seph = None
        self.obs = None

    def input_rtcm3(self, data, debug=False):
        """逐字节输入RTCM3数据，返回解码状态

        参数:
            data: 单个字节 (int) 或 bytes
            debug: 是否输出调试信息

        返回:
            int: 0=继续输入, >0=消息解码完成, -1=错误
        """
        if isinstance(data, int):
            byte = data
        else:
            if len(data) == 0:
                return 0
            byte = data[0] if len(data) == 1 else data[0]

        self.buffer.append(byte)

        # 检查前导码 (0xD3)
        if len(self.buffer) >= 3:
            if self.buffer[0] == RTCM3_PREAMBULE:
                # 解析长度字段 (10位)
                self.len = ((self.buffer[1] << 8) | self.buffer[2]) & 0x3FF

                # 计算完整消息长度: 前导码(1) + 长度(2) + 数据(len) + CRC(3)
                total_len = 1 + 2 + self.len + 3

                # 检查是否有完整消息
                if len(self.buffer) >= total_len:
                    # 提取消息数据 (不包含前导码和长度字段)
                    msg = bytes(self.buffer[1:3 + self.len])

                    # 验证CRC (消息数据 + CRC)
                    crc = Crc24LteA.calc(msg)
                    msg_crc = int.from_bytes(self.buffer[3 + self.len:3 + self.len + 3], 'little')

                    if crc == msg_crc:
                        # CRC正确，解码消息
                        if debug:
                            print(f"[DEBUG] 找到完整消息: len={self.len}, msgtype offset={3}")
                        try:
                            i, obs, eph, geph, seph = self.decode(msg)

                            # 保存解码结果
                            self.eph = eph
                            self.geph = geph
                            self.seph = seph
                            self.obs = obs

                            if debug:
                                print(f"[DEBUG] 解码成功: msgtype={self.msgtype}, eph={eph}, geph={geph}")

                            # 清除缓冲，保留多余数据
                            self.buffer = self.buffer[total_len:]

                            return 1  # 解码成功
                        except Exception as e:
                            print(f"解码错误: {e}")
                            # 跳过这个错误消息
                            self.buffer = self.buffer[1:]
                            return -1
                    else:
                        # CRC错误，尝试同步
                        if debug:
                            print(f"[DEBUG] CRC错误: 计算={crc:06x}, 实际={msg_crc:06x}")
                        self.buffer = self.buffer[1:]
                        return 0

        # 缓冲太大时清理
        if len(self.buffer) > 8192:
            self.buffer = self.buffer[-100:]

        return 0


    def set_reference_date(self, time):
        self.rtcm3_decoder.time = time
        self.rtcm3_encoder.time = time
 

    def decode(self, msg):
        i = 24
        self.rtcm3_decoder.msgtype = bs.unpack_from('u12', msg, i)[0]
        self.msgtype = self.rtcm3_decoder.msgtype
        i += 12
        if self.monlevel > 0 and self.fh is not None:
            self.fh.write("##### RTCM 3.x type:{:04d} msg_size: {:d} data_len: {:d} bytes\n".
                          format(self.msgtype, self.dlen, self.len))

        obs = None
        eph = None
        geph = None
        seph = None

        self.subtype = None

        # Network RTK residual messages
        if self.msgtype in (1057, 1063, 1240, 1246, 1252, 1258):
            self.rtcm3_decoder.subtype = sCSSR.ORBIT
            i = self.rtcm3_decoder.decode_cssr_orb(msg, i)
        elif self.msgtype in (1058, 1064, 1241, 1247, 1253, 1259):
            self.rtcm3_decoder.subtype = sCSSR.CLOCK
            i = self.decode_cssr_clk(msg, i)
        elif self.msgtype in (1059, 1065, 1242, 1248, 1254, 1260):
            self.rtcm3_decoder.subtype = sCSSR.CBIAS
            i = self.rtcm3_decoder.decode_cssr_cbias(msg, i)
        elif self.msgtype in (1265, 1266, 1267, 1268, 1269, 1270):
            if not self.mask_pbias:
                self.rtcm3_decoder.subtype = sCSSR.PBIAS
                i = self.rtcm3_decoder.decode_cssr_pbias(msg, i)
        elif self.msgtype in (1060, 1066, 1243, 1249, 1255, 1261):
            self.rtcm3_decoder.subtype = sCSSR.COMBINED
            i = self.rtcm3_decoder.decode_cssr_comb(msg, i)
        elif self.msgtype in (1061, 1067, 1244, 1250, 1256, 1262):
            self.rtcm3_decoder.subtype = sCSSR.URA
            i = self.rtcm3_decoder.decode_cssr_ura(msg, i)
        elif self.msgtype in (1062, 1068, 1245, 1251, 1257, 1263):
            self.rtcm3_decoder.subtype = sCSSR.CLOCK
            i = self.rtcm3_decoder.decode_cssr_hclk(msg, i)
        elif self.msgtype == 4076:  # IGS SSR
            i = self.rtcm3_decoder.decode_igsssr(msg, i)
        elif self.msgtype in (1030, 1031, 36, 37, 38):
            self.rtcm3_decoder.subtype = sRTCM.NRTK_RES
            i = self.rtcm3_decoder.decode_nrtk_residual(msg, i)
        elif self.rtcm3_decoder.is_msmtype(self.msgtype):
            self.rtcm3_decoder.subtype = sRTCM.MSM
            i, obs = self.rtcm3_decoder.decode_msm(msg, i)
        elif self.msgtype in (1007, 1008, 1033):
            self.subtype = sRTCM.ANT_DESC
            i = self.rtcm3_decoder.decode_ant_desc(msg, i)
        elif self.msgtype in (1005, 1006, 1032):
            self.rtcm3_decoder.subtype = sRTCM.ANT_POS
            i = self.rtcm3_decoder.decode_sta_pos(msg, i)
        elif self.msgtype == 1230:
            self.rtcm3_decoder.subtype = sRTCM.GLO_BIAS
            i = self.rtcm3_decoder.decode_glo_bias(msg, i)
        elif self.msgtype == 1019:
            self.rtcm3_decoder.subtype = sRTCM.GPS_EPH
            i, eph = self.rtcm3_decoder.decode_gps_eph(msg, i)
        elif self.msgtype == 1020:
            self.rtcm3_decoder.subtype = sRTCM.GLO_EPH
            i, geph = self.rtcm3_decoder.decode_glo_eph(msg, i)
        elif self.msgtype == 1041:
            self.rtcm3_decoder.subtype = sRTCM.IRN_EPH
            i, eph = self.rtcm3_decoder.decode_irn_eph(msg, i)
        elif self.msgtype == 1042 or self.msgtype == 63:
            self.rtcm3_decoder.subtype = sRTCM.BDS_EPH
            i, eph = self.rtcm3_decoder.decode_bds_eph(msg, i)
        elif self.msgtype == 1043:
            self.rtcm3_decoder.subtype = sRTCM.SBS_EPH
            i, seph = self.rtcm3_decoder.decode_sbs_eph(msg, i)
        elif self.msgtype == 1044:
            self.rtcm3_decoder.subtype = sRTCM.QZS_EPH
            i, eph = self.rtcm3_decoder.decode_qzs_eph(msg, i)
        elif self.msgtype == 1045 or self.msgtype == 1046:
            self.rtcm3_decoder.subtype = sRTCM.GAL_EPH
            i, eph = self.rtcm3_decoder.decode_gal_eph(msg, i)
        elif self.msgtype == 1029:
            i = self.rtcm3_decoder.decode_unicode_text(msg, i)
        else:
            self.subtype = -1

        if self.monlevel > 0 and self.fh is not None:
            self.out_log(obs, eph, geph, seph)

        return i, obs, eph, geph, seph

    def encode(self, eph=None, geph=None):
        """
        编码星历数据为RTCM3消息

        参数:
            eph: GPS/BDS/GAL/QZS星历数据 (cssrlib.Eph对象)
            geph: GLONASS星历数据 (cssrlib.Geph对象)

        返回:
            bytes: RTCM3消息字节数组
        """
        if eph is not None:
            return self._encode_eph(eph)
        elif geph is not None:
            return self._encode_geph(geph)
        else:
            raise ValueError("必须提供eph或geph参数")

    def _encode_eph(self, eph):
        """编码Eph对象为RTCM3消息"""
        # 确定卫星系统
        sys, prn = sat2prn(eph.sat)

        if sys == uGNSS.GPS:
            return self.rtcm3_encoder.encode_gps_ephemeris(eph)
        elif sys == uGNSS.BDS:
            return self.rtcm3_encoder.encode_bds_ephemeris(eph)
        elif sys == uGNSS.GAL:
            return self.rtcm3_encoder.encode_gal_inav_ephemeris(eph)
        elif sys == uGNSS.QZS:
            return self.rtcm3_encoder.encode_qzss_ephemeris(eph)
        else:
            raise ValueError(f"不支持的卫星系统: {sys}")

    def _encode_geph(self, geph):
        """编码Geph对象为RTCM3消息"""
        sys, prn = sat2prn(geph.sat)
        if sys == uGNSS.GLO:
            return self.rtcm3_encoder.encode_glonass_ephemeris(geph)
        else:
            raise ValueError(f"Geph对象只支持GLONASS系统，当前系统: {sys}")
