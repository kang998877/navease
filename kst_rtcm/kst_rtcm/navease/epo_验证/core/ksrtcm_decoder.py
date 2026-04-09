#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
4047 KSRTCM 消息解码器

从 4047 KSRTCM 二进制文件中：
  1. 解析并验证帧结构（CRC-24Q）
  2. 按卫星重组 EPO bit-stream（去除每帧的 data_info 头字节）
  3. 复用 BinaryDecoder._decode_satellite() 解码每颗卫星的轨道参数
  4. 输出 EE.txt（RINEX 3.04 格式）

帧结构（与 EpoKsrtcmProcessor._build_ksrtcm_frames 对应）：
  byte 0:    0xD3            preamble
  byte 1:    length_h        bit[1:0]=length高2bit，其余0
  byte 2:    length_l        length低8bit
               length = 从 msgID_h 到 chunk 末尾的字节数（不含CRC）
  byte 3:    0xFC            msgID_h
  byte 4:    0xFA            msgID_l  (KSMsgType=0xA)
  byte 5:    0x03            KSMsgID
  byte 6:    packet_info     [7:4]=当前帧序号(0-15), [3:0]=总帧数-1(0-15)
  byte 7:    data_info       数据信息字节（每帧独立携带）
  byte 8~N:  chunk           本帧的 EPO bit-stream 分片
  byte N+1~3: CRC-24Q        覆盖 preamble 到 chunk 末尾

用法：
  python -m core.ksrtcm_decoder --input output/epo_ksrtcm/epo_4047_xxx.bin \\
                                  --output decoded_EE.txt \\
                                  --cfg xh_ee.json
"""

import sys
import argparse
from pathlib import Path
from typing import List, Optional, Tuple, Dict

_project_root = Path(__file__).resolve().parent.parent
if str(_project_root) not in sys.path:
    sys.path.insert(0, str(_project_root))

try:
    from utils.logger import get_processing_logger, get_error_logger
except ImportError:
    import logging
    def get_processing_logger():
        return logging.getLogger("ksrtcm_decoder")
    def get_error_logger():
        return logging.getLogger("ksrtcm_decoder.error")

# ── KSRTCM 协议常量 ───────────────────────────────────────────────────────────
_PREAMBLE   = 0xD3
_MSGID_H    = 0xFC
_MSGID_L    = 0xFA
_MSGID_KS   = 0x03
_CRC_POLY   = 0x1864CFB

# body 内固定字段偏移（相对于 body 起始，即 frame[3]）
_BODY_OFFSET_MSGID_H    = 0   # msgID_h
_BODY_OFFSET_MSGID_L    = 1   # msgID_l
_BODY_OFFSET_KSMSGID    = 2   # KSMsgID
_BODY_OFFSET_PKT_INFO   = 3   # packet_info
_BODY_OFFSET_DATA_INFO  = 4   # data_info (2 bytes)
_BODY_OFFSET_CHUNK      = 6   # chunk 起始 (data_info 之后)
_BODY_FIXED_OVERHEAD    = 6   # 上面5个字段的总字节数 + data_info 2B


def _crc24q(data: bytes) -> int:
    """CRC-24Q 校验算法（与 EpoKsrtcmProcessor._crc24q 完全一致）"""
    crc = 0
    for b in data:
        crc ^= (b << 16)
        for _ in range(8):
            if crc & 0x800000:
                crc = ((crc << 1) ^ _CRC_POLY) & 0xFFFFFF
            else:
                crc = (crc << 1) & 0xFFFFFF
    return crc


# ── 帧解析 ────────────────────────────────────────────────────────────────────

def parse_ksrtcm_frames(data: bytes, logger=None) -> List[dict]:
    """
    从字节流中顺序解析所有 4047 KSRTCM 帧。

    Returns:
        list[dict]，每项包含：
          seq          int   当前帧序号（0-based）
          total_pkts   int   本卫星消息总帧数
          data_info    int   数据信息字节
          chunk        bytes 本帧 EPO 数据分片
          crc_ok       bool  CRC 校验是否通过
          offset       int   帧在原始数据中的起始偏移
    """
    frames = []
    pos = 0
    n = len(data)
    crc_errors = 0

    while pos < n:
        # 搜索 preamble
        if data[pos] != _PREAMBLE:
            pos += 1
            continue

        # 至少需要 preamble(1) + length_field(2) + body_min(5) + CRC(3) = 11 bytes
        if pos + 11 > n:
            break

        length_h = data[pos + 1] & 0x03
        length_l = data[pos + 2]
        length   = (length_h << 8) | length_l

        # 最小 body 长度：msgID_h + msgID_l + KSMsgID + packet_info + data_info = 5
        if length < _BODY_FIXED_OVERHEAD:
            pos += 1
            continue

        frame_size = 3 + length + 3   # preamble+len_field + body + CRC
        if pos + frame_size > n:
            pos += 1
            continue

        frame_bytes = data[pos: pos + frame_size]
        body = frame_bytes[3:]           # body = frame_bytes[3:-3] (CRC 在末3字节)

        # 验证 msgID
        if (body[_BODY_OFFSET_MSGID_H] != _MSGID_H or
                body[_BODY_OFFSET_MSGID_L] != _MSGID_L or
                body[_BODY_OFFSET_KSMSGID] != _MSGID_KS):
            pos += 1
            continue

        # CRC 验证（覆盖 preamble 到 body 末尾，不含末3字节CRC本身）
        crc_data  = frame_bytes[:-3]
        crc_calc  = _crc24q(crc_data)
        crc_frame = (frame_bytes[-3] << 16) | (frame_bytes[-2] << 8) | frame_bytes[-1]
        crc_ok = (crc_calc == crc_frame)
        if not crc_ok:
            crc_errors += 1

        packet_info = body[_BODY_OFFSET_PKT_INFO]
        seq         = (packet_info >> 4) & 0x0F
        total_pkts  = (packet_info & 0x0F) + 1
        # data_info 是 2 字节，取低 8 位或根据需要解析
        data_info   = body[_BODY_OFFSET_DATA_INFO] | (body[_BODY_OFFSET_DATA_INFO + 1] << 8)

        # chunk: body[6 : length]（body 共 length 字节，前6固定：msgID_h + msgID_l + KSMsgID + packet_info + data_info 2B）
        chunk = bytes(body[_BODY_OFFSET_CHUNK: length])

        frames.append({
            'seq':        seq,
            'total_pkts': total_pkts,
            'data_info':  data_info,
            'chunk':      chunk,
            'crc_ok':     crc_ok,
            'offset':     pos,
        })

        pos += frame_size

    if logger and crc_errors:
        logger.warning(f"[KSRTCM] CRC 错误帧数：{crc_errors}")

    return frames


def reassemble_satellite_streams(
    frames: List[dict],
    skip_crc_error: bool = True,
    logger=None,
) -> List[Tuple[int, bytes]]:
    """
    将顺序帧列表重组为逐颗卫星的 EPO bit-stream。

    编码端有两种模式：
    1. 每颗卫星多帧：按 sat_ids_sorted 顺序写入，每颗卫星的所有帧连续出现，
       按 seq==0 判断卫星边界。
    2. 每帧一卫星：每帧包含一颗卫星的完整数据，packet_info 表示当前帧和总帧数。

    Args:
        frames:          parse_ksrtcm_frames() 的输出
        skip_crc_error:  为 True 时跳过 CRC 错误帧；为 False 时仍尝试使用
        logger:          日志对象

    Returns:
        list of (data_info: int, sat_bitstream: bytes)
        顺序与原始 bin 文件中卫星出现顺序一致。
    """
    satellites: List[Tuple[int, bytes]] = []

    buf_chunks:     List[Optional[bytes]] = []
    buf_total:      int = 0
    buf_data_info:  int = 0
    incomplete = 0

    for frame in frames:
        if skip_crc_error and not frame['crc_ok']:
            if logger:
                logger.warning(f"[KSRTCM] 跳过 CRC 错误帧 offset={frame['offset']}")
            continue

        seq        = frame['seq']
        total_pkts = frame['total_pkts']

        if seq == 0:
            # 若上一颗卫星未能完整收集，丢弃
            if buf_chunks and any(c is None for c in buf_chunks):
                incomplete += 1
                if logger:
                    logger.warning("[KSRTCM] 上一颗卫星帧不完整，已丢弃")

            buf_chunks    = [None] * total_pkts
            buf_total     = total_pkts
            buf_data_info = frame['data_info']

        if not buf_chunks:
            # 还没有收到 seq=0 就来了后续帧，跳过
            continue

        if seq < len(buf_chunks):
            buf_chunks[seq] = frame['chunk']

        # 检查是否可以输出
        # 情况1: 多帧模式 - 收到最后一帧
        # 情况2: 单帧模式 (total_pkts == 1) - 收到第0帧即可输出
        if seq == buf_total - 1:
            # 收到最后一帧，尝试拼接
            if all(c is not None for c in buf_chunks):
                sat_bitstream = b''.join(buf_chunks)
                satellites.append((buf_data_info, sat_bitstream))
            else:
                incomplete += 1
                if logger:
                    logger.warning("[KSRTCM] 卫星帧不完整，已丢弃")
            buf_chunks = []

    if incomplete and logger:
        logger.warning(f"[KSRTCM] 共丢弃 {incomplete} 颗卫星（帧不完整）")

    return satellites


# ── 主解码器 ──────────────────────────────────────────────────────────────────

class KsrtcmDecoder:
    """
    4047 KSRTCM → EE.txt 解码器。

    复用 BinaryDecoder 的逐卫星解码逻辑（_decode_satellite）和 EE.txt 输出
    逻辑（_save_ee_txt），仅在外层增加 KSRTCM 帧拆解步骤。
    """

    def __init__(
        self,
        quant_config_json: str = "",
        nav18_constants=None,
    ):
        """
        Args:
            quant_config_json: 量化配置文件路径（同 EpoKsrtcmProcessor）。
                               相对路径以 epo_data_engine 目录为基准。
            nav18_constants:   Nav18ConstantsProvider 对象或 dict（nav18_constants 段）。
                               为 None 时使用内置 legacy 默认值。
        """
        # 解析相对路径
        if quant_config_json:
            p = Path(quant_config_json)
            if not p.is_absolute():
                p = _project_root / p
            quant_config_json = str(p) if p.exists() else quant_config_json

        self.quant_config_json = quant_config_json
        self.logger       = get_processing_logger()
        self.error_logger = get_error_logger()

        # 构建 nav18_constants provider
        self._nav18_constants = self._build_nav18_constants(nav18_constants)

        # 延迟初始化 BinaryDecoder（避免循环导入）
        self._binary_decoder = None

    # ── 辅助：构建 nav18_constants ────────────────────────────────────────────

    def _build_nav18_constants(self, nav18_constants):
        """将 dict / provider / None 统一转换为 Nav18ConstantsProvider"""
        try:
            from xh_epo.nav18_constants_provider import (
                Nav18ConstantsProvider,
                default_provider,
                build_provider_from_nav18_constants_section,
            )
        except ImportError:
            if str(_project_root) not in sys.path:
                sys.path.insert(0, str(_project_root))
            from xh_epo.nav18_constants_provider import (
                Nav18ConstantsProvider,
                default_provider,
                build_provider_from_nav18_constants_section,
            )

        if nav18_constants is None:
            return default_provider()
        if isinstance(nav18_constants, Nav18ConstantsProvider):
            return nav18_constants
        if isinstance(nav18_constants, dict):
            return build_provider_from_nav18_constants_section(nav18_constants)
        raise TypeError(f"nav18_constants 类型不支持: {type(nav18_constants)}")

    # ── 辅助：获取（懒加载） BinaryDecoder ───────────────────────────────────

    def _get_binary_decoder(self):
        if self._binary_decoder is None:
            try:
                from xh_epo.epo_decoder import BinaryDecoder
            except ImportError:
                sys.path.insert(0, str(_project_root))
                from xh_epo.epo_decoder import BinaryDecoder

            self._binary_decoder = BinaryDecoder(
                quant_config_json=self.quant_config_json,
                nav18_constants=self._nav18_constants,
            )
        return self._binary_decoder

    # ── 主入口 ────────────────────────────────────────────────────────────────

    def decode_from_ksrtcm(
        self,
        ksrtcm_file: str,
        output_file: str,
        skip_crc_error: bool = True,
    ) -> Dict:
        """
        从 4047 KSRTCM 二进制文件解码为 EE.txt。

        Args:
            ksrtcm_file:    输入 .bin 文件路径
            output_file:    输出 EE.txt 路径
            skip_crc_error: 是否跳过 CRC 校验失败的帧

        Returns:
            dict: {
                'ksrtcm_file':      str,
                'output_file':      str,
                'total_frames':     int,
                'crc_errors':       int,
                'num_satellites':   int,
                'satellites':       list[str],
            }
        """
        ksrtcm_path = Path(ksrtcm_file)
        if not ksrtcm_path.exists():
            raise FileNotFoundError(f"KSRTCM 文件不存在: {ksrtcm_file}")

        Path(output_file).parent.mkdir(parents=True, exist_ok=True)

        self.logger.info(f"[KSRTCM-DEC] 读取: {ksrtcm_file}")
        raw = ksrtcm_path.read_bytes()

        # ── 步骤 1：解析帧 ─────────────────────────────────────────────────
        frames = parse_ksrtcm_frames(raw, logger=self.logger)
        total_frames = len(frames)
        crc_errors   = sum(1 for f in frames if not f['crc_ok'])
        self.logger.info(
            f"[KSRTCM-DEC] 解析到 {total_frames} 帧，CRC 错误 {crc_errors} 帧"
        )

        # ── 步骤 2：重组每颗卫星的 bit-stream ─────────────────────────────
        sat_streams = reassemble_satellite_streams(
            frames, skip_crc_error=skip_crc_error, logger=self.logger
        )
        self.logger.info(f"[KSRTCM-DEC] 重组出 {len(sat_streams)} 颗卫星的 bit-stream")

        if not sat_streams:
            raise RuntimeError("未能重组出任何卫星 bit-stream，请检查文件格式")

        # ── 步骤 3：逐颗卫星解码 ──────────────────────────────────────────
        try:
            from xh_epo.epo_decoder import _BitReader
        except ImportError:
            sys.path.insert(0, str(_project_root))
            from xh_epo.epo_decoder import _BitReader

        decoder = self._get_binary_decoder()
        decoded_records: Dict[str, list] = {}
        sat_ids: List[str] = []
        sat_epochs: Dict[str, int] = {}  # 每颗卫星的历元数

        for data_info, sat_bitstream in sat_streams:
            try:
                reader = _BitReader(sat_bitstream)
                sat_id, records = decoder._decode_satellite(reader)
                decoded_records[sat_id] = records
                sat_ids.append(sat_id)
                sat_epochs[sat_id] = len(records)
                self.logger.info(
                    f"[KSRTCM-DEC] {sat_id}: {len(records)} 历元  "
                    f"(data_info=0x{data_info:02X})"
                )
            except Exception as e:
                self.error_logger.error(
                    f"[KSRTCM-DEC] 卫星解码失败（data_info=0x{data_info:02X}）: {e}"
                )

        # ── 步骤 4：输出 EE.txt ────────────────────────────────────────────
        decoder._save_ee_txt(decoded_records, output_file)
        self.logger.info(
            f"[KSRTCM-DEC] 已输出 {len(sat_ids)} 颗卫星 → {output_file}"
        )

        # 计算总历元数
        total_epochs = sum(sat_epochs.values())

        return {
            'ksrtcm_file':    str(ksrtcm_file),
            'output_file':    str(output_file),
            'total_frames':   total_frames,
            'crc_errors':     crc_errors,
            'num_satellites': len(sat_ids),
            'satellites':     sat_ids,
            'sat_epochs':     sat_epochs,
            'total_epochs':   total_epochs,
        }


# ── 命令行入口 ────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(
        description="从 4047 KSRTCM 二进制文件解码为 EE.txt（RINEX 3.04）"
    )
    ap.add_argument(
        "--input", "-i", required=True,
        help="输入 KSRTCM .bin 文件路径"
    )
    ap.add_argument(
        "--output", "-o", default=None,
        help="输出 EE.txt 路径（默认：与输入同目录，文件名 decoded_EE.txt）"
    )
    ap.add_argument(
        "--quant-config", default="",
        help="量化配置 JSON 路径（默认: 自动使用 xh_epo/quant_cfg.json）"
    )
    ap.add_argument(
        "--cfg", default=None,
        help="可选：包含 nav18_constants 段的 JSON（Aref/dOMGref），"
             "保证与编码端一致"
    )
    ap.add_argument(
        "--allow-crc-errors", action="store_true",
        help="不跳过 CRC 校验失败的帧（默认跳过）"
    )
    args = ap.parse_args()

    input_path  = Path(args.input)
    output_path = Path(args.output) if args.output else (input_path.parent / "decoded_EE.txt")

    # 读取 nav18_constants
    nav18_constants = None
    if args.cfg:
        cfg_path = Path(args.cfg)
        if cfg_path.exists():
            import json
            cfg_obj = json.loads(cfg_path.read_text(encoding="utf-8"))
            nav18_constants = (cfg_obj or {}).get("nav18_constants", None)
            if nav18_constants:
                print(f"[INFO] 使用 nav18_constants from: {args.cfg}")
            else:
                print(f"[WARN] {args.cfg} 中无 nav18_constants 段，使用默认值")
        else:
            print(f"[WARN] --cfg 文件不存在: {args.cfg}，使用默认 nav18_constants")

    print("=" * 70)
    print("4047 KSRTCM → EE.txt 解码")
    print("=" * 70)
    print(f"  输入: {input_path}")
    print(f"  输出: {output_path}")
    print(f"  量化配置: {args.quant_config}")
    print()

    decoder = KsrtcmDecoder(
        quant_config_json=args.quant_config,
        nav18_constants=nav18_constants,
    )

    result = decoder.decode_from_ksrtcm(
        ksrtcm_file    = str(input_path),
        output_file    = str(output_path),
        skip_crc_error = not args.allow_crc_errors,
    )

    print(f"[OK] 解码完成")
    print(f"  总帧数:   {result['total_frames']}")
    print(f"  CRC错误:  {result['crc_errors']}")
    print(f"  卫星数:   {result['num_satellites']}")
    print(f"  卫星列表: {result['satellites'][:8]}"
          f"{'...' if len(result['satellites']) > 8 else ''}")
    print(f"  输出文件: {result['output_file']}")


if __name__ == "__main__":
    main()
