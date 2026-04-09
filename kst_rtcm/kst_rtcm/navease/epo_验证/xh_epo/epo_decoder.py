#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
EPO 二进制/JSON 解码器

支持：
- 从二进制文件解码为 EE.txt
- 从 JSON 文件解码为 EE.txt

CNAV 参数索引对照表：
  索引 | 真实名称      | 中文描述                    | 单位
  -----|--------------|---------------------------|------
  X[0] | a_delta      | Δa (半长轴偏差)            | m
  X[1] | a_dot        | ȧ (半长轴变化率)           | m/s
  X[2] | e            | e (偏心率)                 | -
  X[3] | i0           | i₀ (轨道倾角)              | rad
  X[4] | Omega0       | Ω₀ (升交点赤经)            | rad
  X[5] | omega        | ω (近地点幅角)             | rad
  X[6] | M0           | M₀ (平近点角)              | rad
  X[7] | Delta_n      | Δn (平均角速度修正)        | rad/s
  X[8] | Delta_n_dot  | Δṅ (平均角速度修正变化率)  | rad/s²
  X[9] | Omegadot     | Ω̇ (升交点赤经变化率)       | rad/s
  X[10]| IDOT         | i̇ (轨道倾角变化率)         | rad/s
  X[11]| Cuc          | Cuc (纬度幅角余弦调和)     | rad
  X[12]| Cus          | Cus (纬度幅角正弦调和)     | rad
  X[13]| Cic          | Cic (轨道倾角余弦调和)     | rad
  X[14]| Cis          | Cis (轨道倾角正弦调和)     | rad
  X[15]| Crc          | Crc (轨道半径余弦调和)     | m
  X[16]| Crs          | Crs (轨道半径正弦调和)     | m
"""

import sys
import math
from pathlib import Path
from typing import Dict, List

# 确保 xh_epo 子目录可被导入（支持从 code 目录直接运行）
_current_dir = Path(__file__).resolve().parent
_workspace_root = _current_dir
while _workspace_root.name and not (_workspace_root / "__init__.py").exists():
    _workspace_root = _workspace_root.parent
_code_dir = _workspace_root / "code"

if str(_code_dir) not in sys.path:
    sys.path.insert(0, str(_code_dir))

# 检测是否作为模块运行
_is_module_run = (_workspace_root / "__init__.py").exists()

if _is_module_run:
    from .cnav_param_names import (
        GME, WEARTH, WEARTH_CGCS2000,
        wrap_pi,
        GNSSSystem, EpochInterval,
        BASE_QUANT, DELTA_QUANT, STATIC_QUANT,
        apply_quant_preset, apply_quant_overrides,
        Nav18Cnav
    )
    from .epo_quantization import dequantize
    from .nav18_constants_provider import Nav18ConstantsProvider, default_provider_legacy
    from .nav18_ephemeris_normalizer import normalize_cnav
    from .epo_data_structures import (
        QUANT_CFG_DEFAULT_PATH,
        load_quant_config_json
    )
else:
    from xh_epo.cnav_param_names import (
        GME, WEARTH, WEARTH_CGCS2000,
        wrap_pi,
        GNSSSystem, EpochInterval,
        BASE_QUANT, DELTA_QUANT, STATIC_QUANT,
        apply_quant_preset, apply_quant_overrides,
        Nav18Cnav
    )
    from xh_epo.epo_quantization import dequantize
    from xh_epo.nav18_constants_provider import Nav18ConstantsProvider, default_provider_legacy
    from xh_epo.nav18_ephemeris_normalizer import normalize_cnav
    from xh_epo.epo_data_structures import (
        QUANT_CFG_DEFAULT_PATH,
        load_quant_config_json
    )


class _BitReader:
    """位读取器"""

    def __init__(self, data: bytes):
        self._data = data
        self._pos = 0  # 当前字节位置
        self._bit_pos = 0  # 当前字节内的位位置

    def read_bits(self, nbits: int) -> int:
        """读取指定位数的整数"""
        result = 0

        for _ in range(nbits):
            if self._pos >= len(self._data):
                raise EOFError("Unexpected end of data")

            # 读取当前位
            byte_val = self._data[self._pos]
            bit = (byte_val >> (7 - self._bit_pos)) & 1
            result = (result << 1) | bit

            # 移动到下一位
            self._bit_pos += 1
            if self._bit_pos == 8:
                self._bit_pos = 0
                self._pos += 1

        return result

    def read_signed(self, nbits: int) -> int:
        """读取有符号整数"""
        unsigned = self.read_bits(nbits)
        # 检查符号位
        if unsigned >= (1 << (nbits - 1)):
            # 负数：转换为补码
            return unsigned - (1 << nbits)
        return unsigned


def _read_dequant(reader: _BitReader, params) -> float:
    """读取并反量化"""
    if params.signed:
        q = reader.read_signed(params.bits)
    else:
        q = reader.read_bits(params.bits)
    return dequantize(q, params)


class BinaryDecoder:
    """二进制星历解码器"""

    def __init__(
        self,
        *,
        nav18_constants: Nav18ConstantsProvider | None = None,
        quant_config_json: str = "",
    ):
        """初始化解码器

        Args:
            nav18_constants: Nav18 常量提供者
            quant_config_json: 量化配置文件路径（空字符串 → 自动使用 xh_epo/quant_cfg.json）
        """
        cfg_path = quant_config_json or QUANT_CFG_DEFAULT_PATH
        self._quant_config = load_quant_config_json(cfg_path)
        self.nav18_constants = nav18_constants or default_provider_legacy()

    def _apply_quant_for_sat(self, sat_id: str) -> None:
        """按卫星系统重置量化表（BASE_QUANT 用 v2 默认值，DELTA/STATIC 从 quant_cfg.json 按系统加载）。"""
        sysc = sat_id[0]
        apply_quant_preset("v2")  # 重置 BASE_QUANT 为 v2 默认值
        sys_config = self._quant_config.get(sysc, {})
        delta_quant = sys_config.get("DELTA_QUANT", {})
        if delta_quant:
            apply_quant_overrides({"DELTA_QUANT": delta_quant})
        static_quant = sys_config.get("STATIC_QUANT", {})
        if static_quant:
            apply_quant_overrides({"STATIC_QUANT": static_quant})

    def _get_aref(self, sat_id: str) -> float:
        """
        根据卫星选择正确的 Aref（半长轴参考值，单位：米）。
        重要：编码端 `epo_encoder.py` 会使用 Aref 做 a<->sqrt(a) 参考值变换；
        解码端必须使用同一套 Aref 规则，否则会把 a_delta (x17[0]) 还原错一个常量级别，
        造成轨道位置出现万公里量级误差。
        """
        return float(self.nav18_constants.get_aref_m(sat_id))

    def _get_domgref(self, sat_id: str) -> float:
        """根据卫星获取正确的 dOMGref（rad/s）"""
        return float(self.nav18_constants.get_domgref_radps(sat_id))

    def decode_from_json(self, json_file: str, output_file: str):
        """
        从 JSON 文件解码为 EE.txt

        Args:
            json_file: JSON 文件路径
            output_file: 输出 EE.txt 文件路径
        """
        # 读取 JSON
        with open(json_file, 'r', encoding='utf-8') as f:
            encoded_data = json.load(f)

        # 解码所有卫星
        decoded_records = {}
        for sat_id, epo_data in encoded_data.items():
            records = self._decode_satellite_from_dict(sat_id, epo_data)
            decoded_records[sat_id] = records

        # 输出为 EE.txt 格式
        self._save_ee_txt(decoded_records, output_file)

    def decode_from_binary(self, bin_file: str, output_file: str):
        """
        从二进制文件解码为 EE.txt

        Args:
            bin_file: 二进制文件路径
            output_file: 输出 EE.txt 文件路径
        """
        # 读取二进制文件
        with open(bin_file, 'rb') as f:
            data = f.read()

        reader = _BitReader(data)

        # 读取卫星数量
        num_satellites = reader.read_bits(16)
        print(f"Decoding {num_satellites} satellites...")

        # 解码所有卫星
        decoded_records = {}
        for i in range(num_satellites):
            sat_id, records = self._decode_satellite(reader)
            decoded_records[sat_id] = records
            print(f"  {sat_id}: {len(records)} epochs")

        # 输出为 EE.txt 格式
        self._save_ee_txt(decoded_records, output_file)
        print(f"\nDecoded to: {output_file}")

    def _decode_satellite_from_dict(self, sat_id: str, epo_data: Dict) -> List:
        """
        从 dict 格式解码单颗卫星（用于 JSON 解码）

        Args:
            sat_id: 卫星ID
            epo_data: EPO 编码数据 dict

        Returns:
            records: 解码后的记录列表
        """
        header = epo_data['header']
        static_params = epo_data['static_params']
        base_orbit = epo_data['base_orbit']
        delta_orbits = epo_data['delta_orbits']

        # 解析起始时间
        start_week = header['start_week']
        start_tow = header['start_tow']
        epoch_interval_hours = header['epoch_interval_hours']
        epoch_interval_seconds = epoch_interval_hours * 3600

        # GPS 时间起点
        gps_epoch = datetime(1980, 1, 6, 0, 0, 0)
        start_time = gps_epoch + timedelta(weeks=start_week, seconds=start_tow)

        records = []
        w_e = float(WEARTH_CGCS2000 if sat_id[0] == "C" else WEARTH)

        # 第一个历元
        cnav_base = self._decode_base_orbit_from_dict(sat_id, base_orbit, toe_sow=float(start_tow), w_e=w_e)
        records.append(self._create_record(sat_id, start_week, start_tow, cnav_base,
                                           static_params['af0'], static_params['af1'], static_params['af2']))

        # 后续历元
        prev_cnav = cnav_base
        base_af0, base_af1, base_af2 = static_params['af0'], static_params['af1'], static_params['af2']

        for i, delta in enumerate(delta_orbits):
            curr_tow = start_tow + (i + 1) * epoch_interval_seconds
            curr_week = start_week
            while curr_tow >= 604800:
                curr_tow -= 604800
                curr_week += 1

            curr_time = gps_epoch + timedelta(weeks=curr_week, seconds=curr_tow)

            # 钟差传播（相对于第一个历元）
            dt_to_first = (i + 1) * epoch_interval_seconds
            curr_af0, curr_af1, curr_af2 = self._propagate_clock(
                base_af0, base_af1, base_af2, dt_to_first
            )

            # 解码轨道
            curr_cnav = self._decode_delta_orbit_from_dict(
                sat_id, prev_cnav, delta, epoch_interval_seconds,
                w_e=w_e, prev_toe_sow=float(start_tow), curr_toe_sow=float(curr_tow)
            )

            records.append(self._create_record(sat_id, curr_week, curr_tow, curr_cnav,
                                               curr_af0, curr_af1, curr_af2))
            prev_cnav = curr_cnav

        return records

    def _decode_base_orbit_from_dict(self, sat_id: str, base_orbit: Dict, *, toe_sow: float, w_e: float) -> Nav18Cnav:
        """
        从 dict 格式解码 Base Orbit（用于 JSON 解码）

        Args:
            sat_id: 卫星ID
            base_orbit: Base Orbit 数据 dict
            toe_sow: TOE 周内秒
            w_e: 地球自转角速度

        Returns:
            Nav18Cnav 结构体
        """
        Aref = self._get_aref(sat_id)

        # 反转换：sqrt(a) → a
        sqrt_a_relative = base_orbit['sqrt_A']
        sqrt_a_abs = sqrt_a_relative + math.sqrt(Aref)
        a_abs = sqrt_a_abs ** 2
        a_relative = a_abs - Aref

        # 反转换：sqrt_A_dot → a_dot
        sqrt_a_dot = base_orbit['sqrt_A_dot']
        a_dot = sqrt_a_dot * 2.0 * sqrt_a_abs

        # 构建 Nav18Cnav（使用真实参数名称）
        cnav = Nav18Cnav(
            a_delta=a_relative,
            a_dot=a_dot,
            e=base_orbit['e'],
            i0=base_orbit['i0'],
            # JSON 中存储的是 Omega_bar = Omega0 - w_e * toe_sow，需要反向转换
            Omega0=_wrap_pi(base_orbit['Omega0'] + w_e * float(toe_sow)),
            omega=base_orbit['omega'],
            M0=base_orbit['M0'],
            Delta_n=base_orbit['Delta_n'],
            Delta_n_dot=base_orbit['Delta_n_dot'],
            Omegadot=base_orbit['Omegadot'],
            IDOT=base_orbit['IDOT'],
            Cuc=base_orbit['Cuc'],
            Cus=base_orbit['Cus'],
            Cic=base_orbit['Cic'],
            Cis=base_orbit['Cis'],
            Crc=base_orbit['Crc'],
            Crs=base_orbit['Crs'],
        )

        return normalize_cnav(cnav)

    def _decode_delta_orbit_from_dict(
        self,
        sat_id: str,
        prev_cnav: Nav18Cnav,
        delta: Dict,
        dt: float,
        *,
        w_e: float,
        prev_toe_sow: float,
        curr_toe_sow: float,
    ) -> Nav18Cnav:
        """
        从 dict 格式解码 Delta Orbit 并累积（用于 JSON 解码）

        Args:
            sat_id: 卫星ID
            prev_cnav: 前一个历元的 Nav18Cnav
            delta: Delta Orbit 数据 dict
            dt: 时间间隔（秒）
            w_e: 地球自转角速度
            prev_toe_sow: 前一个历元的 TOE 周内秒
            curr_toe_sow: 当前历元的 TOE 周内秒

        Returns:
            累积后的 Nav18Cnav
        """
        Aref = self._get_aref(sat_id)

        # sqrt(a) → a（使用真实参数名称）
        prev_a_abs = prev_cnav.a_delta + Aref
        prev_sqrt_a_abs = math.sqrt(prev_a_abs)
        prev_sqrt_a_relative = prev_sqrt_a_abs - math.sqrt(Aref)

        curr_sqrt_a_relative = prev_sqrt_a_relative + delta['delta_sqrt_A']
        curr_sqrt_a_abs = curr_sqrt_a_relative + math.sqrt(Aref)
        curr_a_abs = curr_sqrt_a_abs ** 2
        curr_a_delta = curr_a_abs - Aref

        # sqrt_A_dot → a_dot
        prev_sqrt_a_dot = prev_cnav.a_dot / (2.0 * prev_sqrt_a_abs)
        curr_sqrt_a_dot = prev_sqrt_a_dot + delta['delta_sqrt_A_dot']
        curr_a_dot = curr_sqrt_a_dot * 2.0 * curr_sqrt_a_abs

        # 其他参数累积
        curr_e = prev_cnav.e + delta['delta_e']
        curr_i0 = prev_cnav.i0 + delta['delta_i0']

        # Omega0
        domgref = self._get_domgref(sat_id)
        prev_Omega_bar = prev_cnav.Omega0 - w_e * float(prev_toe_sow)
        curr_Omega_bar = prev_Omega_bar + (prev_cnav.Omegadot + domgref - w_e) * dt + delta['delta_Omega0']
        curr_Omega0 = _wrap_pi(curr_Omega_bar + w_e * float(curr_toe_sow))

        curr_omega = _wrap_pi(prev_cnav.omega + delta['delta_omega'])

        # M0
        # 编码时: ΔM0' = M0(n) - [M0(n-1) + (n0 + Δn(n-1))*Δt + 0.25*Δṅ(n-1)*Δt²]
        # 解码时: M0(n) = ΔM0' + M0(n-1) + (n0 + Δn(n-1))*Δt + 0.25*Δṅ(n-1)*Δt²
        n0 = math.sqrt(GME / (prev_a_abs ** 3))
        curr_M0 = _wrap_pi(prev_cnav.M0 + (n0 + prev_cnav.Delta_n) * dt + 0.25 * prev_cnav.Delta_n_dot * dt * dt + delta['delta_M0'])

        curr_Delta_n = prev_cnav.Delta_n + delta['delta_Delta_n']
        curr_Delta_n_dot = prev_cnav.Delta_n_dot + delta['delta_Delta_n_dot']
        curr_Omegadot = prev_cnav.Omegadot + delta['delta_Omegadot']
        curr_IDOT = prev_cnav.IDOT + delta['delta_IDOT']
        curr_Cuc = prev_cnav.Cuc + delta['delta_Cuc']
        curr_Cus = prev_cnav.Cus + delta['delta_Cus']
        curr_Cic = prev_cnav.Cic + delta['delta_Cic']
        curr_Cis = prev_cnav.Cis + delta['delta_Cis']
        curr_Crc = prev_cnav.Crc + delta['delta_Crc']
        curr_Crs = prev_cnav.Crs + delta['delta_Crs']

        # 构建 Nav18Cnav
        curr_cnav = Nav18Cnav(
            a_delta=curr_a_delta,
            a_dot=curr_a_dot,
            e=curr_e,
            i0=curr_i0,
            Omega0=curr_Omega0,
            omega=curr_omega,
            M0=curr_M0,
            Delta_n=curr_Delta_n,
            Delta_n_dot=curr_Delta_n_dot,
            Omegadot=curr_Omegadot,
            IDOT=curr_IDOT,
            Cuc=curr_Cuc,
            Cus=curr_Cus,
            Cic=curr_Cic,
            Cis=curr_Cis,
            Crc=curr_Crc,
            Crs=curr_Crs,
        )

        return normalize_cnav(curr_cnav)

    def _decode_satellite(self, reader: _BitReader):
        """
        解码单颗卫星

        Returns:
            (sat_id, records): 卫星ID和记录列表
        """
        # 读取 Header
        prn = reader.read_bits(8)
        system_code = reader.read_bits(3)
        start_week = reader.read_bits(13)
        start_tow = reader.read_bits(20)  # 20 bit, 不量化
        num_epochs = reader.read_bits(5)
        epoch_interval_code = reader.read_bits(4)
        version = reader.read_bits(4)
        reserved = reader.read_bits(7)  # 7 bit

        # 构造卫星ID
        system = GNSSSystem(system_code)
        sat_id = f"{system.to_char()}{prn:02d}"
        # 按系统选择 bit 宽（必须在读取 Static/Base/Delta 前完成）
        self._apply_quant_for_sat(sat_id)
        aref = self._get_aref(sat_id)
        domgref = float(self.nav18_constants.get_domgref_radps(sat_id))
        w_e = float(WEARTH_CGCS2000 if sat_id[0] == "C" else WEARTH)

        # 解析历元间隔
        epoch_interval = EpochInterval.from_code(epoch_interval_code)
        dt_seconds = epoch_interval.seconds

        # 读取 Static Parameters
        af0 = _read_dequant(reader, STATIC_QUANT['af0'])
        af1 = _read_dequant(reader, STATIC_QUANT['af1'])
        af2 = _read_dequant(reader, STATIC_QUANT['af2'])
        tgd1 = _read_dequant(reader, STATIC_QUANT['TGD1'])
        tgd2 = _read_dequant(reader, STATIC_QUANT['TGD2'])
        health = _read_dequant(reader, STATIC_QUANT['health'])
        reader.read_bits(4)  # reserved

        # 读取 Base Orbit（注意：编码端 Omega0 字段存的是 Omega_bar=Omega0-we*toe_sow）
        base_cnav = self._decode_base_orbit(reader, aref, toe_sow=start_tow, w_e=w_e)

        # 构造第一个历元的记录
        records = []
        toe_sow = start_tow  # 不量化 TOE，直接使用整数秒
        records.append(self._create_record(sat_id, start_week, toe_sow,
                                          base_cnav, af0, af1, af2))

        # 读取并累积 Delta Orbits
        current_cnav = base_cnav
        current_week = start_week
        current_tow = toe_sow
        # 记录第一个历元的钟差参数用于后续传播
        base_af0, base_af1, base_af2 = af0, af1, af2
        prev_af0, prev_af1, prev_af2 = base_af0, base_af1, base_af2

        for i in range(1, num_epochs):
            next_tow = current_tow + dt_seconds
            next_week = current_week
            while next_tow >= 604800:
                next_tow -= 604800
                next_week += 1

            delta_cnav = self._decode_delta_orbit(
                reader,
                current_cnav,
                dt_seconds,
                aref,
                domgref,
                w_e=w_e,
                prev_toe_sow=float(current_tow),
                curr_toe_sow=float(next_tow),
            )
            current_cnav = delta_cnav
            current_tow = next_tow
            current_week = next_week

            # 传播钟差参数到当前历元（相对于第一个历元的时间差）
            dt_to_first = (i) * dt_seconds
            curr_af0, curr_af1, curr_af2 = self._propagate_clock(
                base_af0, base_af1, base_af2, dt_to_first
            )

            records.append(self._create_record(sat_id, current_week, current_tow,
                                              current_cnav, curr_af0, curr_af1, curr_af2))

        return sat_id, records

    def _decode_base_orbit(self, reader: _BitReader, aref: float, *, toe_sow: float, w_e: float) -> Nav18Cnav:
        """
        解码 Base Orbit

        Returns:
            Nav18Cnav: 结构化的 CNAV 参数
        """
        # 读取并反量化所有参数
        sqrt_A = _read_dequant(reader, BASE_QUANT['sqrt_A'])
        e = _read_dequant(reader, BASE_QUANT['e'])
        i0 = _read_dequant(reader, BASE_QUANT['i0'])
        Omega_bar = _read_dequant(reader, BASE_QUANT['Omega0'])
        omega = _read_dequant(reader, BASE_QUANT['omega'])
        M0 = _read_dequant(reader, BASE_QUANT['M0'])
        Delta_n = _read_dequant(reader, BASE_QUANT['Delta_n'])
        Omegadot = _read_dequant(reader, BASE_QUANT['Omegadot'])
        sqrt_A_dot = _read_dequant(reader, BASE_QUANT['sqrt_A_dot'])
        Delta_n_dot = _read_dequant(reader, BASE_QUANT['Delta_n_dot'])
        IDOT = _read_dequant(reader, BASE_QUANT['IDOT'])
        Crs = _read_dequant(reader, BASE_QUANT['Crs'])
        Cuc = _read_dequant(reader, BASE_QUANT['Cuc'])
        Cus = _read_dequant(reader, BASE_QUANT['Cus'])
        Cic = _read_dequant(reader, BASE_QUANT['Cic'])
        Cis = _read_dequant(reader, BASE_QUANT['Cis'])
        Crc = _read_dequant(reader, BASE_QUANT['Crc'])

        # 转换回 a（反向转换）
        sqrt_a_abs = sqrt_A + math.sqrt(aref)
        a_abs = sqrt_a_abs ** 2
        a_relative = a_abs - aref

        # 转换 sqrt_A_dot 回 a_dot
        a_dot = sqrt_A_dot * 2.0 * sqrt_a_abs

        # 还原回绝对 Omega0（与 brd18.cpp 的 L=...-we*toe 一致）
        Omega0 = Omega_bar + w_e * float(toe_sow)

        # 构造 Nav18Cnav（使用真实参数名称）
        cnav = Nav18Cnav(
            a_delta=a_relative,
            a_dot=a_dot,
            e=e,
            i0=i0,
            Omega0=Omega0,
            omega=omega,
            M0=M0,
            Delta_n=Delta_n,
            Delta_n_dot=Delta_n_dot,
            Omegadot=Omegadot,
            IDOT=IDOT,
            Cuc=Cuc,
            Cus=Cus,
            Cic=Cic,
            Cis=Cis,
            Crc=Crc,
            Crs=Crs,
        )

        return normalize_cnav(cnav)

    def _decode_delta_orbit(
        self,
        reader: _BitReader,
        prev_cnav: Nav18Cnav,
        dt_seconds: float,
        aref: float,
        domgref: float,
        *,
        w_e: float,
        prev_toe_sow: float,
        curr_toe_sow: float,
    ) -> Nav18Cnav:
        """
        解码 Delta Orbit 并累积

        Args:
            reader: 位读取器
            prev_cnav: 前一个历元的 Nav18Cnav
            dt_seconds: 历元间隔（秒）

        Returns:
            Nav18Cnav: 累积后的结构化 CNAV 参数
        """
        # 读取并反量化所有差分参数
        delta_sqrt_A = _read_dequant(reader, DELTA_QUANT['sqrt_A'])
        delta_e = _read_dequant(reader, DELTA_QUANT['e'])
        delta_i0 = _read_dequant(reader, DELTA_QUANT['i0'])
        delta_Omega0 = _read_dequant(reader, DELTA_QUANT['Omega0'])
        delta_omega = _read_dequant(reader, DELTA_QUANT['omega'])
        delta_M0 = _read_dequant(reader, DELTA_QUANT['M0'])
        delta_Delta_n = _read_dequant(reader, DELTA_QUANT['Delta_n'])
        delta_Omegadot = _read_dequant(reader, DELTA_QUANT['Omegadot'])
        delta_sqrt_A_dot = _read_dequant(reader, DELTA_QUANT['sqrt_A_dot'])
        delta_Delta_n_dot = _read_dequant(reader, DELTA_QUANT['Delta_n_dot'])
        delta_IDOT = _read_dequant(reader, DELTA_QUANT['IDOT'])
        delta_Crs = _read_dequant(reader, DELTA_QUANT['Crs'])
        delta_Cuc = _read_dequant(reader, DELTA_QUANT['Cuc'])
        delta_Cus = _read_dequant(reader, DELTA_QUANT['Cus'])
        delta_Cic = _read_dequant(reader, DELTA_QUANT['Cic'])
        delta_Cis = _read_dequant(reader, DELTA_QUANT['Cis'])
        delta_Crc = _read_dequant(reader, DELTA_QUANT['Crc'])

        # 从前一个历元提取参数（需要转换为 sqrt_A 形式）
        prev_a_abs = prev_cnav.a_delta + aref
        prev_sqrt_a_abs = math.sqrt(prev_a_abs)
        prev_sqrt_A = prev_sqrt_a_abs - math.sqrt(aref)
        prev_sqrt_A_dot = prev_cnav.a_dot / (2.0 * prev_sqrt_a_abs)

        # 累积 sqrt_A 和 sqrt_A_dot
        curr_sqrt_A = prev_sqrt_A + delta_sqrt_A
        curr_sqrt_A_dot = prev_sqrt_A_dot + delta_sqrt_A_dot

        # 转换回 a 和 a_dot
        curr_sqrt_a_abs = curr_sqrt_A + math.sqrt(aref)
        curr_a_abs = curr_sqrt_a_abs ** 2
        curr_a_delta = curr_a_abs - aref
        curr_a_dot = curr_sqrt_A_dot * 2.0 * curr_sqrt_a_abs

        # 累积其他参数（简单差分）
        curr_e = prev_cnav.e + delta_e
        curr_i0 = prev_cnav.i0 + delta_i0
        curr_omega = _wrap_pi(prev_cnav.omega + delta_omega)
        curr_Delta_n = prev_cnav.Delta_n + delta_Delta_n
        curr_Delta_n_dot = prev_cnav.Delta_n_dot + delta_Delta_n_dot
        curr_Omegadot = prev_cnav.Omegadot + delta_Omegadot
        curr_IDOT = prev_cnav.IDOT + delta_IDOT
        curr_Cuc = prev_cnav.Cuc + delta_Cuc
        curr_Cus = prev_cnav.Cus + delta_Cus
        curr_Cic = prev_cnav.Cic + delta_Cic
        curr_Cis = prev_cnav.Cis + delta_Cis
        curr_Crc = prev_cnav.Crc + delta_Crc
        curr_Crs = prev_cnav.Crs + delta_Crs

        # 累积 M0 和 Omega0（需要反向预测公式）
        # 编码时：ΔM0' = M0(n) - [M0(n-1) + (n0 + Δn(n-1)) × Δt]
        # 解码时：M0(n) = ΔM0' + M0(n-1) + (n0 + Δn(n-1))*Δt + 0.25*Δn_dot(n-1)*Δt^2
        n0 = math.sqrt(GME / (prev_a_abs ** 3))
        curr_M0 = _wrap_pi(
            delta_M0
            + prev_cnav.M0
            + (n0 + prev_cnav.Delta_n) * dt_seconds
            + 0.25 * prev_cnav.Delta_n_dot * dt_seconds * dt_seconds
        )

        # 编码端：Omega0 字段实际存储/差分的是 Omega_bar = Omega0 - we*toe_sow
        # 解码端：先恢复 curr_Omega_bar，再加回 we*toe_sow 得到 curr_Omega0
        prev_Omega_bar = prev_cnav.Omega0 - w_e * float(prev_toe_sow)
        curr_Omega_bar = delta_Omega0 + prev_Omega_bar + (prev_cnav.Omegadot + domgref - w_e) * dt_seconds
        curr_Omega0 = _wrap_pi(curr_Omega_bar + w_e * float(curr_toe_sow))

        # 构造 Nav18Cnav
        curr_cnav = Nav18Cnav(
            a_delta=curr_a_delta,
            a_dot=curr_a_dot,
            e=curr_e,
            i0=curr_i0,
            Omega0=curr_Omega0,
            omega=curr_omega,
            M0=curr_M0,
            Delta_n=curr_Delta_n,
            Delta_n_dot=curr_Delta_n_dot,
            Omegadot=curr_Omegadot,
            IDOT=curr_IDOT,
            Cuc=curr_Cuc,
            Cus=curr_Cus,
            Cic=curr_Cic,
            Cis=curr_Cis,
            Crc=curr_Crc,
            Crs=curr_Crs,
        )

        return normalize_cnav(curr_cnav)

    def _propagate_clock(self, af0: float, af1: float, af2: float, dt_seconds: float) -> tuple:
        """
        传播钟差参数到新历元

        GNSS钟差模型：
            Δt(t) = a0 + a1·t + 0.5·a2·t²

        其中 t 是相对于参考历元的时间差（小时）

        传播公式（C++ 用户端逻辑）：
            af1_new = af1 + af2 * dt_hours
            af0_new = af0 + af1_new * dt_hours + 0.5 * af2 * dt_hours²

        Args:
            af0: 参考历元的钟差 (s)
            af1: 参考历元的钟差漂移 (s/s)
            af2: 参考历元的钟差漂移率 (s/s²)
            dt_seconds: 时间差（秒）

        Returns:
            (af0_new, af1_new, af2_new): 传播后的钟差参数
        """
        # dt_seconds = dt_seconds  # 转换为小时

        # a2 保持不变 (rate=0)
        af2_new = af2
        af1_new = af1

        # af0 更新：new_af0 = af0 + af1_new * dt_hours + 0.5 * af2_new * dt_hours²
        af0_new = af0 + af1_new * dt_seconds + 0.5 * af2_new * dt_seconds * dt_seconds

        # af1 更新：new_af1 = af1 + af2_new * dt_hours
        af1_new += af2_new * dt_seconds

        return af0_new, af1_new, af2_new

    def _create_record(self, sat_id: str, toe_week: int, toe_sow: float,
                      cnav: Nav18Cnav, af0: float, af1: float, af2: float):
        """
        创建 Nav18Record 对象

        Args:
            sat_id: 卫星ID
            toe_week: GPS周
            toe_sow: GPS周内秒
            cnav: Nav18Cnav 结构体
            af0, af1, af2: 钟差参数

        Returns:
            Nav18Record 对象（简化版，仅包含必要字段）
        """
        from datetime import datetime, timedelta

        # 构造一个简化的记录对象
        class SimpleRecord:
            def __init__(self):
                self.satellite_id = sat_id
                self.toe_week = toe_week
                self.toe_sow = toe_sow
                self.cnav = cnav
                self.af0 = af0
                self.af1 = af1
                self.af2 = af2

                # 向后兼容：x17 属性
                self.x17 = cnav.to_x17()

                # 计算 TOC (假设与 TOE 相同)
                gps_epoch = datetime(1980, 1, 6, 0, 0, 0)
                self.toc = gps_epoch + timedelta(weeks=toe_week, seconds=toe_sow)
                self.toe = self.toc

        return SimpleRecord()

    def _save_ee_txt(self, decoded_records: Dict, output_file: str):
        """
        保存为 RINEX 3.04 格式

        Args:
            decoded_records: {sat_id: [records]}
            output_file: 输出文件路径
        """
        with open(output_file, 'w', encoding='utf-8') as f:
            # 写入 RINEX 头部
            f.write("     3.04           NAVIGATION DATA     M                   RINEX VERSION / TYPE\n")
            f.write("                                                            END OF HEADER       \n")

            # 按卫星ID排序
            for sat_id in sorted(decoded_records.keys()):
                records = decoded_records[sat_id]

                for rec in records:
                    self._write_rinex_epoch(f, rec)

    def _write_rinex_epoch(self, f, rec):
        """
        写入单个历元的 RINEX 格式数据

        参考 brd18.cpp 的 writeBrd18 函数
        """
        # 提取时间信息
        year = rec.toc.year
        month = rec.toc.month
        day = rec.toc.day
        hour = rec.toc.hour
        minute = rec.toc.minute
        second = rec.toc.second

        # x17 参数映射（EE.txt 文件格式）
        # X[0]=a_delta, X[1]=a_dot, X[2]=e, X[3]=i0, X[4]=Omega0,
        # X[5]=omega, X[6]=M0, X[7]=Delta_n, X[8]=Delta_n_dot,
        # X[9]=Omegadot, X[10]=IDOT, X[11]=Cuc, X[12]=Cus,
        # X[13]=Cic, X[14]=Cis, X[15]=Crc, X[16]=Crs
        x17 = rec.x17
        value = 0.0  # 占位符

        # TOE 信息
        sow = rec.toe_sow
        week = float(rec.toe_week)

        # 第0行：卫星ID、时间、钟差参数 (af0, af1, af2)
        f.write(f"{rec.satellite_id:3s} {year:4d} {month:2d} {day:2d} {hour:2d} {minute:2d} {second:2d}")
        f.write(f"{rec.af0:19.12e}{rec.af1:19.12e}{rec.af2:19.12e}\n")

        # 第1行：value, Crs(X[16]), Delta_n(X[7]), M0(X[6])
        # 注意：原先字段之间没有空格，遇到 "...e+00-..." 时用 split() 会把两列黏成一列，
        # 容易被误判为"X[1]为空/缺失"。这里显式加空格分隔，提高可读性与鲁棒性。
        f.write(f"    {value:19.12e} {x17[16]:19.12e} {x17[7]:19.12e} {x17[6]:19.12e}\n")

        # 第2行：Cuc(X[11]), e(X[2]), Cus(X[12]), value
        f.write(f"    {x17[11]:19.12e} {x17[2]:19.12e} {x17[12]:19.12e} {value:19.12e}\n")

        # 第3行：TOE(sow), Cic(X[13]), Omega0(X[4]), Cis(X[14])
        f.write(f"    {sow:19.12e} {x17[13]:19.12e} {x17[4]:19.12e} {x17[14]:19.12e}\n")

        # 第4行：i0(X[3]), Crc(X[15]), omega(X[5]), Omegadot(X[9])
        f.write(f"    {x17[3]:19.12e} {x17[15]:19.12e} {x17[5]:19.12e} {x17[9]:19.12e}\n")

        # 第5行：IDOT(X[10]), value, week, value
        f.write(f"    {x17[10]:19.12e} {value:19.12e} {week:19.12e} {value:19.12e}\n")

        # 第6行：value, health, TGD1, TGD2
        f.write(f"    {value:19.12e} {value:19.12e} {value:19.12e} {value:19.12e}\n")

        # 第7行：value
        f.write(f"    {value:19.12e}\n")

        # 第8行：a_delta(X[0]), a_dot(X[1]), Delta_n_dot(X[8]), value
        f.write(f"    {x17[0]:19.12e} {x17[1]:19.12e} {x17[8]:19.12e} {value:19.12e}\n")


def _wrap_pi(x: float) -> float:
    """将角度包裹到 (-pi, pi] 区间，避免跨2π导致的偏差。

    已在 cnav_param_names.py 中定义 wrap_pi，此处保留别名以保持兼容性。
    """
    return wrap_pi(x)
