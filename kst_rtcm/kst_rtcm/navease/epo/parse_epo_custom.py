#!/usr/bin/env python3
"""
按 navease/epo/epo编码.md 自定义 EPO 编码方案解析 .bin 文件。
结构：Block Header (64 bit) → Static (156 bit) → BaseOrbit (417 bit) → DeltaOrbit × num_epochs (按系统)
"""

import os
import sys
import struct
import json

# 系统标识 3 bit -> 名称与每历元 Delta 比特数
SYSTEM_DELTA_BITS = {
    0: ("G", 253),   # GPS
    1: ("R", 232),   # GLONASS
    2: ("C", 265),   # BDS
    3: ("E", 287),   # Galileo
    4: ("J", 261),   # QZSS
}


def read_bits_signed(data: bytes, bit_offset: int, n_bits: int) -> int:
    """从 data 的 bit_offset 起读 n_bits 位，有符号（补码）。MSB 先。"""
    val = 0
    for i in range(n_bits):
        byte_ix = (bit_offset + i) // 8
        bit_ix = 7 - (bit_offset + i) % 8
        if byte_ix < len(data) and (data[byte_ix] >> bit_ix) & 1:
            val |= 1 << (n_bits - 1 - i)
    if n_bits > 0 and (val >> (n_bits - 1)) & 1:
        val -= 1 << n_bits
    return val


def read_bits_unsigned(data: bytes, bit_offset: int, n_bits: int) -> int:
    """无符号读取。"""
    val = 0
    for i in range(n_bits):
        byte_ix = (bit_offset + i) // 8
        bit_ix = 7 - (bit_offset + i) % 8
        if byte_ix < len(data) and (data[byte_ix] >> bit_ix) & 1:
            val |= 1 << (n_bits - 1 - i)
    return val


def parse_header(data: bytes, offset: int) -> dict:
    """解析 64 bit Block Header。"""
    prn = read_bits_unsigned(data, offset, 8)
    system = read_bits_unsigned(data, offset + 8, 3)
    start_week = read_bits_unsigned(data, offset + 11, 13)
    start_tow = read_bits_unsigned(data, offset + 24, 20)
    num_epochs = read_bits_unsigned(data, offset + 44, 5)
    epoch_interval = read_bits_unsigned(data, offset + 49, 4)
    version = read_bits_unsigned(data, offset + 53, 4)
    reserved = read_bits_unsigned(data, offset + 57, 7)
    return {
        "prn": prn,
        "system": system,
        "system_name": SYSTEM_DELTA_BITS.get(system, ("?", 0))[0],
        "start_week": start_week,
        "start_tow": start_tow,
        "num_epochs": num_epochs,
        "epoch_interval": epoch_interval,
        "version": version,
        "reserved": reserved,
    }


def parse_static(data: bytes, offset: int) -> dict:
    """解析 156 bit Static。LSB 见文档。"""
    af0 = read_bits_signed(data, offset, 26) * (2 ** -31)
    af1 = read_bits_signed(data, offset + 26, 44) * (2 ** -43)
    af2 = read_bits_signed(data, offset + 70, 61) * (2 ** -55)
    tgd1 = read_bits_signed(data, offset + 131, 10) * (2 ** -30)
    tgd2 = read_bits_signed(data, offset + 141, 10) * (2 ** -30)
    health = read_bits_unsigned(data, offset + 151, 2)
    return {
        "af0_s": af0,
        "af1_s/s": af1,
        "af2_s/s2": af2,
        "TGD1_s": tgd1,
        "TGD2_s": tgd2,
        "health": health,
    }


def parse_base_orbit(data: bytes, offset: int) -> dict:
    """解析 417 bit BaseOrbit。"""
    sqrt_A = read_bits_signed(data, offset, 32) * (2 ** -19)
    e = read_bits_unsigned(data, offset + 32, 32) * (2 ** -33)
    i0 = read_bits_signed(data, offset + 64, 33) * (2 ** -31)
    Omega0_bar = read_bits_signed(data, offset + 97, 32) * (2 ** -28)
    omega = read_bits_signed(data, offset + 129, 32) * (2 ** -28)
    M0 = read_bits_signed(data, offset + 161, 32) * (2 ** -28)
    Delta_n = read_bits_signed(data, offset + 193, 20) * (2 ** -43)
    Omegadot = read_bits_signed(data, offset + 213, 24) * (2 ** -43)
    sqrt_A_dot = read_bits_signed(data, offset + 237, 24) * (2 ** -30)
    Delta_n_dot = read_bits_signed(data, offset + 261, 24) * (2 ** -55)
    IDOT = read_bits_signed(data, offset + 285, 24) * (2 ** -43)
    Crs = read_bits_signed(data, offset + 309, 18) * (2 ** -5)
    Cuc = read_bits_signed(data, offset + 327, 18) * (2 ** -29)
    Cus = read_bits_signed(data, offset + 345, 18) * (2 ** -29)
    Cic = read_bits_signed(data, offset + 363, 18) * (2 ** -29)
    Cis = read_bits_signed(data, offset + 381, 18) * (2 ** -29)
    Crc = read_bits_signed(data, offset + 399, 18) * (2 ** -5)
    return {
        "sqrt_A": sqrt_A,
        "e": e,
        "i0": i0,
        "Omega0_bar": Omega0_bar,
        "omega": omega,
        "M0": M0,
        "Delta_n": Delta_n,
        "Omegadot": Omegadot,
        "sqrt_A_dot": sqrt_A_dot,
        "Delta_n_dot": Delta_n_dot,
        "IDOT": IDOT,
        "Crs": Crs,
        "Cuc": Cuc,
        "Cus": Cus,
        "Cic": Cic,
        "Cis": Cis,
        "Crc": Crc,
    }


def parse_one_block(data: bytes, offset: int, system: int):
    """解析一个卫星块：Header + Static + BaseOrbit + num_epochs × DeltaOrbit。返回 (block_bits, dict)。
    若按 header 的 num_epochs 会超出剩余比特，则用能容纳的历元数重算（兼容 4047 载荷边界）。"""
    delta_bits = SYSTEM_DELTA_BITS.get(system, (None, 253))[1]
    header = parse_header(data, offset)
    num_epochs = header["num_epochs"]
    sys_name = header["system_name"]
    fixed_bits = 64 + 156 + 417
    remaining = len(data) * 8 - offset
    if remaining < fixed_bits:
        return None, None
    max_delta_bits = remaining - fixed_bits
    max_epochs = max(0, max_delta_bits // delta_bits)
    if num_epochs > max_epochs:
        num_epochs = max_epochs
        header = dict(header)
        header["num_epochs"] = num_epochs

    o = offset + 64
    static = parse_static(data, o)
    o += 156
    base = parse_base_orbit(data, o)
    o += 417
    total_delta_bits = num_epochs * delta_bits
    if o + total_delta_bits > len(data) * 8:
        return None, None
    o += total_delta_bits
    block_bits = o - offset
    return block_bits, {
        "header": header,
        "static": static,
        "base_orbit": base,
        "num_delta_epochs": num_epochs,
        "delta_bits_per_epoch": delta_bits,
    }


def parse_epo_payload(data: bytes):
    """对一段字节（自定义 EPO 比特流）解析，返回 (blocks, used_bits, total_bits)。"""
    n_bits = len(data) * 8
    blocks = []
    offset = 0
    while offset + 64 <= n_bits:
        system = read_bits_unsigned(data, offset + 8, 3)
        block_bits, block = parse_one_block(data, offset, system)
        if block is None or block_bits <= 0:
            break
        blocks.append(block)
        offset += block_bits
        if offset >= n_bits:
            break
    return blocks, offset, n_bits


def extract_rtcm4047_payloads(data: bytes):
    """若数据为 RTCM3 流，提取所有 msg 4047 的载荷（不含 6 字节头、不含 CRC）。返回 [(payload_bytes, pos), ...]。"""
    payloads = []
    i = 0
    n = len(data)
    while i + 6 <= n:
        if data[i] != 0xD3:
            i += 1
            continue
        length = ((data[i + 1] & 0x03) << 8) | data[i + 2]
        total = 3 + length + 3
        if i + total > n:
            break
        msg_id = ((data[i + 3] << 4) | (data[i + 4] >> 4)) & 0xFFF
        if msg_id == 4047:
            # 载荷：从 data 第 6 字节到 CRC 前（即 data[6:6+length-3] = data[6:3+length]）
            payload = data[i + 6 : i + 3 + length]
            payloads.append((payload, i))
        i += total
    return payloads


def parse_epo_file(path: str):
    """解析整个 EPO 文件。若为 RTCM3 且含 msg 4047，则先提 4047 载荷再按自定义编码解析；否则按整文件为自定义比特流解析。"""
    with open(path, "rb") as f:
        data = f.read()
    n_bits_total = len(data) * 8
    all_blocks = []
    used_bits = 0

    if len(data) >= 3 and data[0] == 0xD3:
        payloads = extract_rtcm4047_payloads(data)
        if payloads:
            for idx, (payload, pos) in enumerate(payloads):
                blocks, used, total = parse_epo_payload(payload)
                for b in blocks:
                    b["_from_rtcm_frame"] = idx + 1
                    b["_rtcm_pos"] = pos
                all_blocks.extend(blocks)
                used_bits += used
            return all_blocks, used_bits, n_bits_total
    # 否则整文件按自定义比特流
    return parse_epo_payload(data)


def run_one(path: str):
    """解析单个文件并打印结果，写入 _epo_custom.json。返回块数。"""
    if not os.path.isfile(path):
        print(f"文件不存在: {path}")
        return 0
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        head = f.read(1)
    is_rtcm = head == b"\xD3"
    print(f"按 epo编码.md 自定义格式解析: {path}")
    print(f"  文件大小: {size} 字节  首字节 0xD3(RTCM): {is_rtcm}\n")
    blocks, used_bits, total_bits = parse_epo_file(path)
    print(f"解析结果:")
    print(f"  总比特数: {total_bits}")
    print(f"  已解析比特: {used_bits}")
    print(f"  卫星块数: {len(blocks)}")
    if not blocks:
        print("  未解析出任何完整块。")
        return 0
    sys_count = {}
    for b in blocks:
        name = b["header"]["system_name"]
        sys_count[name] = sys_count.get(name, 0) + 1
    print(f"  按系统: {dict(sorted(sys_count.items()))}")
    prn_211 = sum(1 for b in blocks if b["header"]["prn"] == 211)
    if prn_211 > 0:
        print(f"  说明: prn=211(0xD3) 出现 {prn_211} 次，可能为 RTCM 误解析。")
    print("  前 3 个块摘要:")
    for i, b in enumerate(blocks[:3]):
        h = b["header"]
        print(f"    [{i}] prn={h['prn']} system={h['system_name']} week={h['start_week']} tow={h['start_tow']} "
              f"num_epochs={h['num_epochs']} base.sqrt_A={b['base_orbit']['sqrt_A']:.6f}")
    out_json = path.rsplit(".", 1)[0] + "_epo_custom.json"
    # 写入前去掉内部标记，避免 JSON 序列化重复
    out_blocks = []
    for b in blocks:
        c = {k: v for k, v in b.items() if not k.startswith("_")}
        out_blocks.append(c)
    with open(out_json, "w", encoding="utf-8") as f:
        def default(obj):
            if isinstance(obj, float):
                return round(obj, 10)
            raise TypeError
        json.dump({"blocks": out_blocks, "used_bits": used_bits, "total_bits": total_bits},
                  f, ensure_ascii=False, indent=2, default=default)
    print(f"  完整结果已写入: {out_json}\n")
    return len(blocks)


def main():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    if len(sys.argv) > 1:
        paths = [os.path.abspath(p) for p in sys.argv[1:]]
    else:
        paths = [
            os.path.join(script_dir, "bundle (29).bin"),
            os.path.join(script_dir, "bundle (30).bin"),
            os.path.join(script_dir, "bundle (31).bin"),
        ]
    print("=" * 60)
    print("EPO 自定义编码解析（epo编码.md）")
    print("=" * 60)
    for path in paths:
        run_one(path)
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
