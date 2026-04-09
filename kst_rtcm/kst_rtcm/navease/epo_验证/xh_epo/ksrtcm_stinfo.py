import struct
import time
from dataclasses import dataclass
from typing import List, Optional, Tuple

from constants import (
    KSRTCM_PREAMBLE, KSRTCM_MAX_PAYLOAD, KSRTCM_MAX_PACKETS,
    KS_MSG_TYPE_DEBUG, KS_MSG_ID_STINFO, KS_MSG_ID_4047,
    STINFO_TEST_TYPE_REQUEST, STINFO_TEST_TYPE_RESPONSE,
    ASSEMBLY_TIMEOUT, CRC24Q_POLY
)


def _crc24q(data: bytes) -> int:
    """
    RTCM 标准 CRC-24Q，实现与 kst_rtcm 一致。
    这里内置查表算法，避免额外依赖。
    """
    poly = CRC24Q_POLY
    crc = 0
    for b in data:
        crc ^= (b << 16)
        for _ in range(8):
            if crc & 0x800000:
                crc = ((crc << 1) ^ poly) & 0xFFFFFF
            else:
                crc = (crc << 1) & 0xFFFFFF
    return crc


@dataclass
class StInfoMessage:
    """上层看到的 STInfo 消息对象"""

    timestamp: float
    direction: str  # "rx" or "tx"
    test_type: int
    api_id: int
    raw_payload: bytes  # 完整 payload（从 test_type 开始）

    # 以下字段可选，用于解析请求和响应
    api_response_time: Optional[int] = None  # 响应时间（新增）
    api_call_len: Optional[int] = None
    api_call_bytes: Optional[bytes] = None
    api_data_len: Optional[int] = None  # 响应数据长度（新增）
    api_data_bytes: Optional[bytes] = None  # 响应数据（新增）


def _build_ksrtcm_frames(payload: bytes, direction: str = "tx") -> List[bytes]:
    """
    将一整个 payload 切分并封装成一条或多条 KSRTCM(4047) 帧。

    payload：即 STInfo 的 payload（从 test_type 开始）。
    返回：每一元素都是完整的一帧 KSRTCM 字节数组。
    """
    frames: List[bytes] = []

    total_len = len(payload)
    if total_len <= KSRTCM_MAX_PAYLOAD:
        # 单包
        total_pkts = 1
    else:
        # 分包，按协议最大 16 包，这里直接按 1019 分割
        total_pkts = (total_len + KSRTCM_MAX_PAYLOAD - 1) // KSRTCM_MAX_PAYLOAD
        if total_pkts > KSRTCM_MAX_PACKETS:
            raise ValueError(f"payload 过大，超过协议最大支持长度: {total_len} bytes")

    for seq in range(total_pkts):
        start = seq * KSRTCM_MAX_PAYLOAD
        end = min(start + KSRTCM_MAX_PAYLOAD, total_len)
        chunk = payload[start:end]
        packet_info = ((seq & 0x0F) << 4) | ((total_pkts - 1) & 0x0F)

        # msgID 部分固定为 0xFCF (4047)
        msg_id_h = 0xFC
        msg_id_l = (0xF << 4) | (KS_MSG_TYPE_DEBUG & 0x0F)

        body = bytearray()
        body.append(msg_id_h)
        body.append(msg_id_l)
        body.append(KS_MSG_ID_STINFO)
        body.append(packet_info)
        body.extend(chunk)

        length = len(body)  # 从 msgID 开始到 payload 结束
        length_h = (length >> 8) & 0x03
        length_l = length & 0xFF

        frame = bytearray()
        frame.append(KSRTCM_PREAMBLE)
        frame.append(length_h)
        frame.append(length_l)
        frame.extend(body)

        crc = _crc24q(bytes(frame))
        frame.append((crc >> 16) & 0xFF)
        frame.append((crc >> 8) & 0xFF)
        frame.append(crc & 0xFF)

        frames.append(bytes(frame))

    return frames


def build_stinfo_request(api_id: int, api_call_bytes: bytes, api_data_bytes: bytes = b"") -> List[bytes]:
    """
    构造一个 test_type=0 的 STInfo API 测试请求，并封装为一组 KSRTCM 帧。
    
    新版本格式（对应 api_adapter/new 版本）：
        字节 0:        test_type
        字节 1-2:      api_id (UINT16, big-endian)
        字节 3-4:      api_response_time (UINT16, big-endian)
        字节 5:        rsv1 (保留字段1)
        字节 6:        rsv2 (保留字段2)
        字节 7-8:      api_call_len (UINT16, big-endian)
        字节 9-10:     api_data_len (UINT16, big-endian)
        字节 11+:      api_call (可变长度)
        字节 11+len:   api_data (可变长度，可选)
    """
    if not (0 <= api_id <= 0xFFFF):
        raise ValueError("api_id 必须在 0~65535 之间")

    api_call_len = len(api_call_bytes)
    if api_call_len > 0xFFFF:
        raise ValueError("api_call 长度过大，超过 uint16 范围")
    
    api_data_len = len(api_data_bytes)
    if api_data_len > 0xFFFF:
        raise ValueError("api_data 长度过大，超过 uint16 范围")

    payload = bytearray()
    # test_type
    payload.append(STINFO_TEST_TYPE_REQUEST & 0xFF)
    # api_id (big-endian, UINT16)
    payload.extend(struct.pack(">H", api_id & 0xFFFF))
    # api_response_time (big-endian UINT16)，请求时为 0
    payload.extend(struct.pack(">H", 0))
    # rsv1, rsv2 (保留字段)
    payload.append(0)
    payload.append(0)
    # api_call_len (big-endian UINT16)
    payload.extend(struct.pack(">H", api_call_len & 0xFFFF))
    # api_data_len (big-endian UINT16)
    payload.extend(struct.pack(">H", api_data_len & 0xFFFF))
    # api_call 数据
    payload.extend(api_call_bytes)
    # api_data 数据（如果有）
    if api_data_len > 0:
        payload.extend(api_data_bytes)

    return _build_ksrtcm_frames(bytes(payload), direction="tx")


class KsrtcmStreamDecoder:
    """
    串口流上的 KSRTCM / STInfo 解码器。
    - 使用 feed(data) 持续喂入原始字节流
    - 返回解析出的 StInfoMessage 列表
    """

    def __init__(self) -> None:
        self._buf = bytearray()
        # 当前正在重组的多包 STInfo
        self._assembling = False
        self._assem_type: Optional[int] = None
        self._assem_id: Optional[int] = None
        self._expected_pkts: int = 0
        self._assem_header: Optional[bytes] = None  # 第一个包的头部+api_call部分
        self._assem_api_data_chunks: List[Optional[bytes]] = []  # 后续包的api_data部分
        self._assem_received: int = 0
        self._assem_last_ts: float = 0.0

    def _reset_assembly(self) -> None:
        self._assembling = False
        self._assem_type = None
        self._assem_id = None
        self._expected_pkts = 0
        self._assem_header = None
        self._assem_api_data_chunks = []
        self._assem_received = 0
        self._assem_last_ts = 0.0

    def _start_assembly(self, ks_msg_type: int, ks_msg_id: int, total_pkts: int) -> None:
        self._assembling = True
        self._assem_type = ks_msg_type
        self._assem_id = ks_msg_id
        self._expected_pkts = total_pkts
        self._assem_header = None
        self._assem_api_data_chunks = [None] * total_pkts
        self._assem_received = 0
        self._assem_last_ts = time.time()

    def _extract_header_from_first_packet(self, payload: bytes) -> bytes:
        """
        从第一个包中提取头部+api_call部分
        返回：包含test_type到api_call的完整头部数据
        """
        if len(payload) < 11:  # 最小头部长度
            return payload

        api_call_len = struct.unpack_from(">H", payload, 7)[0]
        header_end = 11 + api_call_len

        if header_end > len(payload):
            # 如果payload不完整，返回已有部分
            return payload

        return payload[:header_end]

    def feed(self, data: bytes, direction: str = "rx") -> List[StInfoMessage]:
        self._buf.extend(data)
        messages: List[StInfoMessage] = []

        while True:
            if len(self._buf) < 3:
                break

            # 查找前导 0xD3
            try:
                start = self._buf.index(KSRTCM_PREAMBLE)
            except ValueError:
                # 无前导码，清空缓冲
                self._buf.clear()
                break

            if start > 0:
                # 丢弃前面的垃圾数据
                del self._buf[:start]

            if len(self._buf) < 3:
                break

            _, length_h, length_l = self._buf[:3]
            length = ((length_h & 0x03) << 8) | length_l
            frame_len = 3 + length + 3  # header + body + CRC

            if len(self._buf) < frame_len:
                # 不完整帧，等待更多数据
                break

            frame = bytes(self._buf[:frame_len])
            del self._buf[:frame_len]

            # CRC 校验
            recv_crc = (frame[-3] << 16) | (frame[-2] << 8) | frame[-1]
            calc_crc = _crc24q(frame[:-3])
            if recv_crc != calc_crc:
                # CRC 错误，跳过本帧
                continue

            # 解析 msgID 和 KS 扩展头
            if len(frame) < 3 + 4:  # 至少要有 msgID_h/l + KSMsgID + packet_info
                continue

            msg_id_h = frame[3]
            msg_id_l = frame[4]
            msg_id = ((msg_id_h << 4) | (msg_id_l >> 4)) & 0xFFF
            if msg_id != KS_MSG_ID_4047:
                # 非 KSRTCM 4047，忽略
                continue

            ks_msg_type = msg_id_l & 0x0F
            ks_msg_id = frame[5]
            packet_info = frame[6]
            payload = frame[7:-3]

            if ks_msg_type != KS_MSG_TYPE_DEBUG or ks_msg_id != KS_MSG_ID_STINFO:
                # 不是 STInfo
                continue

            seq = (packet_info >> 4) & 0x0F
            total_minus_1 = packet_info & 0x0F
            total_pkts = total_minus_1 + 1

            # 处理分包逻辑
            if total_pkts == 1:
                # 单包，直接解析 STInfo payload
                msg = self._parse_stinfo_payload(payload, direction)
                if msg:
                    messages.append(msg)
            else:
                # 分包收集：按 seq 号缓存片段，全部到齐后再拼接解析。
                # 允许：重复包（忽略）、丢包后重新从 seq=0 重新开始、以及组包超时自动丢弃。
                now = time.time()
                # 超时保护：避免丢包后一直卡在 assembling 状态
                # if self._assembling and self._assem_last_ts and now - self._assem_last_ts > 1.0:
                #     self._reset_assembly()

                if not self._assembling:
                    # 只有当 seq == 0 时才开始组包
                    if seq != 0:
                        continue
                    self._start_assembly(ks_msg_type, ks_msg_id, total_pkts)
                else:
                    # 验证 KSMsgType / KSMsgID / total_pkts
                    if self._assem_type != ks_msg_type or self._assem_id != ks_msg_id or self._expected_pkts != total_pkts:
                        # 如果遇到新一轮 seq=0，则直接重启组包（更易恢复）
                        if seq == 0:
                            self._start_assembly(ks_msg_type, ks_msg_id, total_pkts)
                        else:
                            self._reset_assembly()
                            continue

                # seq 范围检查
                if seq < 0 or seq >= self._expected_pkts:
                    # 非法 seq，丢弃当前组包
                    self._reset_assembly()
                    continue

                # 存片段（优化：第一个包存头部，后续包只存api_data）
                if seq == 0:
                    # 第一个包：提取头部+api_call
                    if self._assem_header is None:
                        self._assem_header = self._extract_header_from_first_packet(payload)
                        # 从第一个包中提取api_data部分（如果有）
                        api_call_len = struct.unpack_from(">H", payload, 7)[0] if len(payload) >= 11 else 0
                        api_data_start = 11 + api_call_len
                        if api_data_start < len(payload):
                            api_data = payload[api_data_start:]
                            self._assem_api_data_chunks[0] = api_data
                        else:
                            self._assem_api_data_chunks[0] = b""
                        self._assem_received += 1
                else:
                    # 后续包：只存api_data
                    if self._assem_api_data_chunks[seq] is None:
                        api_call_len = struct.unpack_from(">H", payload, 7)[0] if len(payload) >= 11 else 0
                        api_data_start = 11 + api_call_len
                        if api_data_start < len(payload):
                            api_data = payload[api_data_start:]
                            self._assem_api_data_chunks[seq] = api_data
                        else:
                            self._assem_api_data_chunks[seq] = b""
                        self._assem_received += 1
                self._assem_last_ts = now

                if self._assem_received >= self._expected_pkts and self._assem_header is not None and all(c is not None for c in self._assem_api_data_chunks):
                    # all chunks present => reconstruct payload
                    # 合并头部和所有api_data片段
                    api_data_chunks = [chunk for chunk in self._assem_api_data_chunks if chunk is not None]
                    full_payload = self._assem_header + b"".join(api_data_chunks)  # type: ignore[arg-type]
                    msg = self._parse_stinfo_payload(full_payload, direction)
                    if msg:
                        messages.append(msg)
                    self._reset_assembly()

        return messages

    @staticmethod
    def _parse_stinfo_payload(payload: bytes, direction: str) -> Optional[StInfoMessage]:
        """
        解析 STInfo payload（不含 KSRTCM/KS 头）。
        
        新版本格式（对应 api_adapter/new 版本）：
            字节 0:        test_type
            字节 1-2:      api_id (UINT16, big-endian)
            字节 3-4:      api_response_time (UINT16, big-endian)
            字节 5:        rsv1 (保留字段1)
            字节 6:        rsv2 (保留字段2)
            字节 7-8:      api_call_len (UINT16, big-endian)
            字节 9-10:     api_data_len (UINT16, big-endian)
            字节 11+:      api_call (可变长度)
            字节 11+len:   api_data (可变长度，可选)
        """
        if len(payload) < 11:  # 最小长度：头部11字节
            return None

        test_type = payload[0]
        api_id = struct.unpack_from(">H", payload, 1)[0]
        api_response_time = struct.unpack_from(">H", payload, 3)[0]
        # rsv1 = payload[5], rsv2 = payload[6]
        api_call_len = struct.unpack_from(">H", payload, 7)[0]
        api_data_len = struct.unpack_from(">H", payload, 9)[0]

        msg = StInfoMessage(
            timestamp=time.time(),
            direction=direction,
            test_type=test_type,
            api_id=api_id,
            api_response_time=api_response_time,
            raw_payload=payload,
        )

        # 解析 api_call 数据
        if api_call_len > 0 and 11 + api_call_len <= len(payload):
            api_call_bytes = payload[11 : 11 + api_call_len]
            msg.api_call_len = api_call_len
            msg.api_call_bytes = api_call_bytes
        
        # 解析 api_data 数据
        # NOTE: 在某些大数据包（如 IDCavNavPvtMeas）场景，api_data_len 字段可能被上限截断，
        # 但实际 payload 中仍然跟着更多的 api_data 续包数据。这里把“剩余字节”也并入 api_data。
        data_start = 11 + api_call_len
        if data_start < len(payload) and api_data_len > 0:
            declared_end = data_start + api_data_len
            if declared_end <= len(payload):
                api_data_bytes = payload[data_start:declared_end]
                # merge any continuation bytes after declared_end
                if declared_end < len(payload):
                    api_data_bytes += payload[declared_end:]
            else:
                # declared_end beyond payload => take all remaining as best-effort
                api_data_bytes = payload[data_start:]

            msg.api_data_bytes = api_data_bytes
            msg.api_data_len = len(api_data_bytes)
        
        return msg


__all__ = [
    "StInfoMessage",
    "KsrtcmStreamDecoder",
    "build_stinfo_request",
    "STINFO_TEST_TYPE_REQUEST",
    "STINFO_TEST_TYPE_RESPONSE",
]


