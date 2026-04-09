#!/usr/bin/env python3
"""解析 bundle (29).bin 并输出每条 RTCM 消息的详细结果（含 EPO msg 4047）。"""
import os
import sys

BIN_PATH = os.path.join(os.path.dirname(__file__), "bundle (29).bin")
OUT_PATH = os.path.join(os.path.dirname(__file__), "bundle (29)_parsed_result.txt")

def crc24q(data):
    crc = 0
    for byte in data:
        crc ^= (byte << 16)
        for _ in range(8):
            if crc & 0x800000:
                crc = (crc << 1) ^ 0x1864CFB
            else:
                crc = crc << 1
            crc &= 0xFFFFFF
    return crc

def main():
    with open(BIN_PATH, "rb") as f:
        raw = f.read()
    n = len(raw)
    lines = []
    lines.append("=" * 60)
    lines.append("bundle (29).bin 解析详细结果")
    lines.append("=" * 60)
    lines.append(f"文件大小: {n} 字节")
    lines.append("")

    i = 0
    msg_index = 0
    while i + 6 <= n:
        if raw[i] != 0xD3:
            i += 1
            continue
        length = ((raw[i+1] & 0x03) << 8) | raw[i+2]
        total = 3 + length + 3
        if i + total > n:
            break
        frame = raw[i : i + total]
        crc_data = frame[:-3]
        received_crc = (frame[-3] << 16) | (frame[-2] << 8) | frame[-1]
        calculated_crc = crc24q(crc_data)
        if calculated_crc != received_crc:
            lines.append(f"[消息 {msg_index+1}] 位置 0x{i:X}  CRC 校验失败，跳过")
            i += 1
            continue

        msg_id_12 = ((frame[3] << 4) | (frame[4] >> 4)) & 0xFFF
        msg_index += 1
        lines.append(f"[消息 {msg_index}] 位置 0x{i:X}  长度 {total} 字节")
        lines.append(f"  12bit 消息ID: {msg_id_12} (0x{msg_id_12:03X})")

        if msg_id_12 == 4047:
            ks_dbg_type = frame[4] & 0x0F
            ks_dbg_id = frame[5] & 0xFF
            extended_id = 40470000 + ks_dbg_type * 100 + ks_dbg_id
            lines.append(f"  EPO msg 4047: ks_dbg_type={ks_dbg_type}, ks_dbg_id={ks_dbg_id}  => 扩展ID={extended_id}")
            payload = frame[6:-3]
            lines.append(f"  载荷长度: {len(payload)} 字节")
            hex_preview = payload[:80].hex()
            if len(payload) > 40:
                hex_preview = hex_preview[:80] + "..."
            lines.append(f"  载荷(hex 前40字节): {hex_preview}")
        else:
            lines.append(f"  非 4047，为 EPH 等类型")

        lines.append("")
        i += total

    lines.append("=" * 60)
    lines.append(f"共解析到 {msg_index} 条有效 RTCM 消息")
    lines.append("=" * 60)
    text = "\n".join(lines)
    print(text)
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"\n结果已写入: {OUT_PATH}")

if __name__ == "__main__":
    main()
