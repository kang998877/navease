# -*- coding: utf-8 -*-
"""
EPO → 4047 KSRTCM 消息处理器

流程：
  1. 解析 EE.txt（FlexibleNavParser）
  2. 差分编码（DifferentialEncoder）→ 每颗卫星得到一段 bit-stream 字节
  3. 拼接所有卫星二进制（按卫星ID排序）
  4. 构建 Payload = [data_info(1B)] + [所有卫星 EPO 二进制]
  5. 封装为一条或多条 4047 KSRTCM 帧（单帧 payload 上限 1019B，最多 16 帧）
  6. 保存到输出目录

4047 消息帧格式：
  byte 0:      0xD3  (preamble)
  byte 1:      length_h  bit[7:2]=0, bit[1:0]=数据长度高2bit
  byte 2:      length_l  数据长度低8bit
                 length = 从 msgID_h 到 payload 末尾（不含CRC）的字节数
  byte 3:      msgID_h = 0xFC
  byte 4:      msgID_l = 0xFA  (bit[7:4]=0xF, bit[3:0]=KSMsgType=0xA)
  byte 5:      KSMsgID = 0x03
  byte 6:      packet_info  [7:4]=当前帧序号(0-15), [3:0]=总帧数-1(0-15)
  byte 7:      data_info（数据信息相关字段，每帧独立携带）
  byte 8~N:    payload chunk（本帧的 EPO 二进制分片，最长 1019B）
  byte N+1~3:  CRC-24Q（覆盖 preamble 到 payload 末尾）

每颗卫星独立消息，EPO 二进制直接分帧，data_info 在每帧 packet_info 之后单独携带。
"""

import sys
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Optional

# 确保 project_root 在 sys.path 中
_project_root = Path(__file__).resolve().parent.parent
if str(_project_root) not in sys.path:
    sys.path.insert(0, str(_project_root))

try:
    from utils.logger import get_processing_logger, get_error_logger
except ImportError:
    import logging
    def get_processing_logger():
        return logging.getLogger("epo_ksrtcm")
    def get_error_logger():
        return logging.getLogger("epo_ksrtcm.error")


class EpoKsrtcmProcessor:
    """
    将 EE.txt 解析并差分编码，打包成凯芯扩展 4047 KSRTCM 消息。
    msg_id = 4047 (0xFCF)，KSMsgType = 0xA，KSMsgID = 0x03
    """

    # ── KSRTCM 协议常量 ──────────────────────────────────────────────────────
    KSRTCM_PREAMBLE    = 0xD3
    KSRTCM_MAX_PAYLOAD = 1019   # 单帧 payload 最大字节数
    KSRTCM_MAX_PACKETS = 16     # 最大分帧数
    CRC24Q_POLY        = 0x1864CFB

    # ── EPO 消息标识 ─────────────────────────────────────────────────────────
    KS_MSG_TYPE_EPO  = 0xA   # KSMsgType，占 msgID_l 低4bit
    KS_MSG_ID_EPO    = 0x03  # KSMsgID，byte 5
    DATA_INFO_DEFAULT = 0x00  # 默认数据信息字节（每帧 packet_info 之后携带）

    def __init__(self, quant_config_json: str = "", nav18_constants: Optional[dict] = None):
        """
        Args:
            quant_config_json: 量化配置文件路径（空字符串 → 使用默认 v2 预设）。
                               相对路径以 epo_data_engine 目录为基准。
            nav18_constants:   nav18_constants 配置字典（与 test_full_encode_decode.py
                               的 --cfg 中 nav18_constants 段格式一致）。
                               为 None 时使用内置 legacy 默认值。
        """
        # 将相对路径解析为绝对路径（基准：epo_data_engine 目录）
        if quant_config_json:
            p = Path(quant_config_json)
            if not p.is_absolute():
                p = _project_root / p
            quant_config_json = str(p) if p.exists() else quant_config_json

        self.quant_config_json = quant_config_json
        self._nav18_constants_dict: Optional[dict] = nav18_constants
        self.logger       = get_processing_logger()
        self.error_logger = get_error_logger()

    # ── CRC-24Q ──────────────────────────────────────────────────────────────

    def _crc24q(self, data: bytes) -> int:
        """RTCM 标准 CRC-24Q 校验算法"""
        poly = self.CRC24Q_POLY
        crc  = 0
        for b in data:
            crc ^= (b << 16)
            for _ in range(8):
                if crc & 0x800000:
                    crc = ((crc << 1) ^ poly) & 0xFFFFFF
                else:
                    crc = (crc << 1) & 0xFFFFFF
        return crc

    # ── 帧封装 ────────────────────────────────────────────────────────────────

    def _build_ksrtcm_frames(self, payload: bytes, data_info: int = 0x00) -> List[bytes]:
        """
        将完整 payload 切分并封装为一条或多条 4047 KSRTCM 帧。

        每帧 body 结构：
          msgID_h + msgID_l + KSMsgID + packet_info + data_info + chunk

        Args:
            payload:   纯 EPO 二进制数据（不含 data_info）
            data_info: 每帧独立携带的数据信息字节，紧跟在 packet_info 之后

        Returns:
            list[bytes]: 每个元素是一帧完整的 KSRTCM 字节串
        """
        total_len  = len(payload)
        total_pkts = max(1, (total_len + self.KSRTCM_MAX_PAYLOAD - 1) // self.KSRTCM_MAX_PAYLOAD)

        if total_pkts > self.KSRTCM_MAX_PACKETS:
            raise ValueError(
                f"EPO payload 过大 ({total_len} B)，"
                f"超过协议上限 ({self.KSRTCM_MAX_PACKETS * self.KSRTCM_MAX_PAYLOAD} B)。"
                f"需要 {total_pkts} 帧，最多支持 {self.KSRTCM_MAX_PACKETS} 帧。"
            )

        frames: List[bytes] = []
        for seq in range(total_pkts):
            start = seq * self.KSRTCM_MAX_PAYLOAD
            end   = min(start + self.KSRTCM_MAX_PAYLOAD, total_len)
            chunk = payload[start:end]

            # packet_info: [7:4]=当前帧序号, [3:0]=总帧数-1
            packet_info = ((seq & 0x0F) << 4) | ((total_pkts - 1) & 0x0F)

            # body = msgID_h + msgID_l + KSMsgID + packet_info + data_info + chunk
            body = bytearray()
            body.append(0xFC)                                              # msgID_h
            body.append((0xF << 4) | (self.KS_MSG_TYPE_EPO & 0x0F))      # msgID_l = 0xFA
            body.append(self.KS_MSG_ID_EPO)                               # KSMsgID = 0x03
            body.append(packet_info)
            body.append(data_info & 0xFF)                                  # data_info（每帧独立）
            body.extend(chunk)

            length   = len(body)          # 从 msgID_h 到 chunk 末尾
            length_h = (length >> 8) & 0x03
            length_l =  length & 0xFF

            frame = bytearray()
            frame.append(self.KSRTCM_PREAMBLE)
            frame.append(length_h)
            frame.append(length_l)
            frame.extend(body)

            crc = self._crc24q(bytes(frame))
            frame.append((crc >> 16) & 0xFF)
            frame.append((crc >>  8) & 0xFF)
            frame.append( crc        & 0xFF)

            frames.append(bytes(frame))

        return frames

    # ── 编码 EE.txt ──────────────────────────────────────────────────────────

    def _encode_ee_file(self, ee_file: str) -> Dict[str, bytes]:
        """
        调用 DifferentialEncoder 编码 EE.txt，返回 {sat_id: 二进制bytes}。

        使用 quant_config_json（按系统区分量化参数）和 nav18_constants（Aref/dOMGref）。
        """
        try:
            from xh_epo.epo_encoder import DifferentialEncoder
            from xh_epo.epo_data_structures import EPOConfig
            from xh_epo.nav18_constants_provider import build_provider_from_nav18_constants_section
        except ImportError:
            xh_epo_parent = Path(__file__).resolve().parent.parent
            if str(xh_epo_parent) not in sys.path:
                sys.path.insert(0, str(xh_epo_parent))
            from xh_epo.epo_encoder import DifferentialEncoder
            from xh_epo.epo_data_structures import EPOConfig
            from xh_epo.nav18_constants_provider import build_provider_from_nav18_constants_section

        config = EPOConfig(quant_config_json=self.quant_config_json)

        # 注入 nav18_constants（Aref / dOMGref），与 test_full_encode_decode.py --cfg 逻辑一致
        if self._nav18_constants_dict:
            config.nav18_constants = build_provider_from_nav18_constants_section(
                self._nav18_constants_dict
            )

        encoder = DifferentialEncoder(config)
        return encoder.encode_to_satellite_bytes_dict(ee_file)

    # ── 主处理入口 ────────────────────────────────────────────────────────────

    def process_ee_file(
        self,
        ee_file:   str,
        output_dir: str,
        data_info:  int = 0x00,
    ) -> Dict:
        """
        处理 EE.txt，为每颗卫星生成独立的 4047 KSRTCM 消息，同时输出两份文件：
          a) 合并文件  epo_4047_<timestamp>.bin  （所有卫星帧顺序拼接）
          b) 单星文件  sats/<sat_id>.epo          （每颗卫星独立，如 G01.epo / C05.epo）

        每颗卫星一条独立消息，每帧结构：
          packet_info  = 帧序号/总帧数
          data_info    = 数据信息字节（每帧独立携带，紧跟 packet_info）
          chunk        = 该卫星 EPO bit-stream 的本帧分片

        若单颗卫星数据 > 1019B，则自动分为多帧（packet_info 携带分帧信息）。

        Args:
            ee_file:    EE.txt 文件路径
            output_dir: 输出目录
            data_info:  每帧 packet_info 之后紧跟的数据信息字节，默认 0x00

        Returns:
            dict: {
                'ee_file':            str,
                'output_file':        str,             # 合并 .bin 文件路径
                'sats_dir':           str,             # 单星文件目录路径
                'sat_files':          dict[str, str],  # {sat_id: 单星文件路径}
                'num_satellites':     int,
                'satellites':         list[str],
                'sat_sizes':          dict[str, int],  # 每颗卫星 EPO 原始字节数
                'sat_frame_counts':   dict[str, int],  # 每颗卫星帧数
                'total_frames':       int,
                'total_output_bytes': int,
                'data_info':          int,
            }
        """
        ee_path = Path(ee_file)
        if not ee_path.exists():
            raise FileNotFoundError(f"EE.txt 不存在: {ee_file}")

        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)

        self.logger.info(f"[EPO-4047] 开始处理 EE.txt: {ee_file}")

        # ── 步骤 1：差分编码，获取每颗卫星的 bit-stream ────────────────────
        sat_bytes_dict: Dict[str, bytes] = self._encode_ee_file(ee_file)
        if not sat_bytes_dict:
            raise RuntimeError("没有成功编码任何卫星数据，请检查 EE.txt 格式")

        sat_ids_sorted = sorted(sat_bytes_dict.keys())
        self.logger.info(
            f"[EPO-4047] 差分编码完成，共 {len(sat_ids_sorted)} 颗卫星: "
            f"{sat_ids_sorted[:8]}{'...' if len(sat_ids_sorted) > 8 else ''}"
        )

        # ── 步骤 2：逐颗卫星封装为独立 4047 消息 ─────────────────────────────
        #   输出两份：
        #   a) 合并文件  epo_4047_<timestamp>.bin  （所有卫星帧拼接）
        #   b) 单星文件  sats/<sat_id>.epo          （每颗卫星独立）
        timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_file  = output_path / f"epo_4047_{timestamp_str}.bin"
        sats_dir  = output_path / "sats"
        sats_dir.mkdir(parents=True, exist_ok=True)

        sat_sizes:        Dict[str, int] = {}
        sat_frame_counts: Dict[str, int] = {}
        sat_files:        Dict[str, str] = {}
        total_frames = 0
        total_bytes  = 0

        with open(out_file, "wb") as fout:
            for sat_id in sat_ids_sorted:
                epo_bin = sat_bytes_dict[sat_id]
                frames  = self._build_ksrtcm_frames(epo_bin, data_info)
                frame_data = b"".join(frames)

                # 写入合并文件
                fout.write(frame_data)

                # 写入单星文件（sat_id 即文件名，如 G01.epo / C05.epo）
                sat_file = sats_dir / f"{sat_id}.epo"
                sat_file.write_bytes(frame_data)
                sat_files[sat_id] = str(sat_file)

                sat_sizes[sat_id]        = len(epo_bin)
                sat_frame_counts[sat_id] = len(frames)
                total_frames += len(frames)
                total_bytes  += sum(len(fr) for fr in frames)

        self.logger.info(
            f"[EPO-4047] 已保存: {out_file}  "
            f"({len(sat_ids_sorted)} 颗卫星 / {total_frames} 帧 / {total_bytes} B)"
        )
        self.logger.info(f"[EPO-4047] 单星文件目录: {sats_dir}")

        return {
            "ee_file":            str(ee_file),
            "output_file":        str(out_file),
            "sats_dir":           str(sats_dir),
            "sat_files":          sat_files,
            "num_satellites":     len(sat_ids_sorted),
            "satellites":         sat_ids_sorted,
            "sat_sizes":          sat_sizes,
            "sat_frame_counts":   sat_frame_counts,
            "total_frames":       total_frames,
            "total_output_bytes": total_bytes,
            "data_info":          data_info,
        }
