#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
EPO 差分编码器

将 ee.txt 编码为差分格式（JSON + 二进制）
"""

import sys
import math
import json
from pathlib import Path
from typing import Optional, List, Dict

# 确保 xh_epo 子目录可被导入（支持从 code 目录直接运行）
_current_dir = Path(__file__).resolve().parent
_workspace_root = _current_dir
while _workspace_root.name and not (_workspace_root / "__init__.py").exists():
    _workspace_root = _workspace_root.parent
_code_dir = _workspace_root / "code"

if str(_code_dir) not in sys.path:
    sys.path.insert(0, str(_code_dir))

# 检测是否作为模块运行（通过检查是否能在上级目录找到 __init__.py）
_is_module_run = (_workspace_root / "__init__.py").exists()

if _is_module_run:
    from .cnav_param_names import (
        GME, WEARTH, WEARTH_CGCS2000,
        wrap_pi,
        GNSSSystem, EpochInterval, OverflowStrategy,
        QuantizationParams,
        BASE_QUANT, DELTA_QUANT, STATIC_QUANT,
        apply_quant_preset, apply_quant_overrides,
        Nav18Cnav
    )
    from .ee_xh_cnav_parser import nav_record, FlexibleNavParser
    from .epo_data_structures import (
        BlockHeader, StaticParameters, BaseOrbit, DeltaOrbit, SatelliteEPO,
        EPOConfig, load_quant_config_json
    )
    from .epo_quantization import quantize, dequantize, OverflowError
    from .nav18_ephemeris_normalizer import normalize_cnav
else:
    from xh_epo.cnav_param_names import (
        GME, WEARTH, WEARTH_CGCS2000,
        wrap_pi,
        GNSSSystem, EpochInterval, OverflowStrategy,
        QuantizationParams,
        BASE_QUANT, DELTA_QUANT, STATIC_QUANT,
        apply_quant_preset, apply_quant_overrides,
        Nav18Cnav
    )
    from xh_epo.ee_xh_cnav_parser import nav_record, FlexibleNavParser
    from xh_epo.epo_data_structures import (
        BlockHeader, StaticParameters, BaseOrbit, DeltaOrbit, SatelliteEPO,
        EPOConfig, load_quant_config_json
    )
    from xh_epo.epo_quantization import quantize, dequantize, OverflowError
    from xh_epo.nav18_ephemeris_normalizer import normalize_cnav

def _wrap_pi(x: float) -> float:
    """将角度包裹到 (-pi, pi] 区间，避免跨2π导致的大残差。

    已在 cnav_param_names.py 中定义 wrap_pi，此处保留别名以保持兼容性。
    """
    return wrap_pi(x)


_BASE_ORDER = [
    "sqrt_A", "e", "i0", "Omega0", "omega", "M0",
    "Delta_n", "Omegadot", "sqrt_A_dot", "Delta_n_dot",
    "IDOT", "Crs", "Cuc", "Cus", "Cic", "Cis", "Crc",
]

_DELTA_ORDER = [
    "sqrt_A", "e", "i0", "Omega0", "omega", "M0",
    "Delta_n", "Omegadot", "sqrt_A_dot", "Delta_n_dot",
    "IDOT", "Crs", "Cuc", "Cus", "Cic", "Cis", "Crc",
]


def _write_quant(writer: "_BitWriter", value: float, params, strategy):
    q, overflow = quantize(value, params, strategy=strategy)
    if overflow and strategy == OverflowStrategy.REPORT_ERROR:
        raise OverflowError(f"Overflow: value={value} bits={params.bits}")
    if params.signed and q < 0:
        q = (1 << params.bits) + q
    writer.write_bits(q, params.bits)


def _write_quant_bin(enc: "DifferentialEncoder", writer: "_BitWriter", value: float, params, field: str, sat_id: str):
    # bit流阶段一律饱和处理，记录溢出但不中断
    q, overflow = quantize(value, params, strategy=OverflowStrategy.SATURATE)
    if overflow:
        enc.bin_overflow_count += 1
        enc.bin_overflow_details.append({
            "satellite": sat_id,
            "field": field,
            "value": value,
            "range": params.range_real,
            "bits": params.bits,
            "lsb": params.lsb,
        })
    if params.signed and q < 0:
        q = (1 << params.bits) + q
    writer.write_bits(q, params.bits)


class _BitWriter:
    def __init__(self):
        self._buf = bytearray()
        self._cur = 0
        self._nbits = 0

    def write_bits(self, value: int, nbits: int):
        for i in range(nbits - 1, -1, -1):
            bit = (value >> i) & 1
            self._cur = (self._cur << 1) | bit
            self._nbits += 1
            if self._nbits == 8:
                self._buf.append(self._cur)
                self._cur = 0
                self._nbits = 0

    def to_bytes(self) -> bytes:
        if self._nbits > 0:
            self._cur = self._cur << (8 - self._nbits)
            self._buf.append(self._cur)
            self._cur = 0
            self._nbits = 0
        return bytes(self._buf)


class DifferentialEncoder:
    """差分星历编码器"""

    def __init__(self, config: Optional[EPOConfig] = None):
        """
        初始化编码器

        Args:
            config: 编码配置
        """
        self.config = config or EPOConfig()
        self._quant_config = load_quant_config_json(self.config.quant_config_json)

        self.overflow_count = 0
        self.overflow_details = []
        self.bin_overflow_count = 0
        self.bin_overflow_details = []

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

    def encode_from_file(self, ee_file: str, output_dir: str) -> Dict[str, any]:
        """
        从 ee.txt 文件编码

        Args:
            ee_file: ee.txt 文件路径
            output_dir: 输出目录

        Returns:
            编码统计信息
        """
        # 解析 ee.txt
        if self.config.verbose:
            print(f"解析 {ee_file}...")
        parser = FlexibleNavParser()
        nav_data = parser.parse_file(ee_file)

        if self.config.verbose:
            print(f"共解析 {len(nav_data)} 颗卫星")

        # 编码所有卫星
        encoded_satellites = {}
        for sat_id, records in nav_data.items():
            if self.config.verbose:
                print(f"编码 {sat_id}...")
            try:
                self._apply_quant_for_sat(sat_id)
                epo_data = self._encode_satellite(sat_id, records)
                encoded_satellites[sat_id] = epo_data
            except Exception as e:
                print(f"警告: {sat_id} 编码失败: {e}")
                continue

        # 输出 JSON（调试）
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)

        json_file = output_path / "epo_encoded.json"
        self._save_json(encoded_satellites, json_file)

        # 输出二进制（生产）
        bin_file = output_path / "epo_compressed.bin"
        self._save_binary(encoded_satellites, bin_file)

        # 统计信息
        stats = self._compute_statistics(encoded_satellites, ee_file)

        # 保存统计信息
        stats_file = output_path / "epo_statistics.json"
        with open(stats_file, 'w', encoding='utf-8') as f:
            json.dump(stats, f, indent=2, ensure_ascii=False)

        if self.config.verbose:
            print(f"\n编码完成:")
            print(f"  JSON: {json_file}")
            print(f"  Binary: {bin_file}")
            print(f"  Statistics: {stats_file}")
            print(f"\n压缩率: {stats['compression_ratio']:.1f}:1")
            print(f"溢出次数: {self.overflow_count}")

        return stats

    def _encode_satellite(self, sat_id: str, records: List[nav_record]) -> SatelliteEPO:
        """
        编码单颗卫星

        Args:
            sat_id: 卫星ID
            records: 星历记录列表

        Returns:
            SatelliteEPO 对象
        """
        if len(records) < 2:
            raise ValueError(f"{sat_id}: 至少需要2个历元")

        # 按时间排序
        records = sorted(records, key=lambda r: r.toc)

        # 1. 编码 Block Header
        header = self._encode_header(sat_id, records)

        # 2. 编码 Static Parameters（使用第一个历元的钟差参数）
        static_params = self._encode_static_params(records[0])

        # 3. 编码 Base Orbit（第一个历元）
        base_orbit = self._encode_base_orbit(sat_id, records[0])

        # 4. 编码 Delta Orbits（后续历元）
        delta_orbits = []
        for i in range(1, len(records)):
            delta = self._encode_delta_orbit(sat_id, records[i-1], records[i], header.epoch_interval)
            delta_orbits.append(delta)

        return SatelliteEPO(
            header=header,
            static_params=static_params,
            base_orbit=base_orbit,
            delta_orbits=delta_orbits
        )

    def _encode_header(self, sat_id: str, records: List[nav_record]) -> BlockHeader:
        """编码 Block Header"""
        # 提取 PRN
        prn = int(sat_id[1:])

        # 系统类型
        system = GNSSSystem.from_char(sat_id[0])

        # 起始时间（保持整数，不量化）
        first_rec = records[0]
        start_week = first_rec.toe_week
        start_tow = round(first_rec.toe_sow)  # 四舍五入到整数秒

        # 历元数量
        num_epochs = len(records)

        # 历元间隔（从时间差推算）
        if len(records) >= 2:
            dt = (records[1].toc - records[0].toc).total_seconds()
            interval_hours = int(dt / 3600)
            epoch_interval = EpochInterval.from_hours(interval_hours)
        else:
            epoch_interval = EpochInterval.HOUR_8

        return BlockHeader(
            prn=prn,
            system=system,
            start_week=start_week,
            start_tow=start_tow,
            num_epochs=num_epochs,
            epoch_interval=epoch_interval,
            version=self.config.version,
            reserved=0
        )

    def _encode_static_params(self, record: nav_record) -> StaticParameters:
        """编码 Static Parameters（使用第一个历元的钟差）"""
        return StaticParameters(
            af0=record.af0,
            af1=record.af1,
            af2=record.af2,
            tgd1=0.0,  # TODO: 从哪里获取 TGD？
            tgd2=0.0,
            health=0,
            reserved=0
        )

    def _encode_base_orbit(self, sat_id: str, record: nav_record) -> BaseOrbit:
        """编码 Base Orbit（第一个历元）- 带量化"""
        import math

        # 规范化：解决供应商偶发 e<0 导致的 ω/M0 ~π 跳变（等价表示，不改变位置）
        # 使用 record.cnav，如果已规范化则直接使用
        cnav = record.cnav
        if cnav.e < 0:
            cnav = normalize_cnav(cnav)

        # CNAV 参数名称对照表（与 brd18.cpp::brd18SatPos 对齐）：
        # 索引 | 真实名称          | 说明
        # -----|------------------|-----------------------------------
        #  0   | a_delta          | 半长轴偏差 (相对于 Aref)，单位：m
        #  1   | a_dot            | 半长轴变化率，单位：m/s
        #  2   | e                | 偏心率
        #  3   | i0               | 轨道倾角，单位：rad
        #  4   | Omega0           | 升交点赤经，单位：rad
        #  5   | omega            | 近地点幅角，单位：rad
        #  6   | M0               | 平近点角，单位：rad
        #  7   | Delta_n          | 平均角速度修正，单位：rad/s
        #  8   | Delta_n_dot      | 平均角速度修正变化率，单位：rad/s²
        #  9   | Omegadot         | 升交点赤经变化率残差（传播时 + dOMGref）
        # 10   | IDOT             | 轨道倾角变化率，单位：rad/s
        # 11   | Cuc              | 纬度幅角余弦调和改正，单位：rad
        # 12   | Cus              | 纬度幅角正弦调和改正，单位：rad
        # 13   | Cic              | 轨道倾角余弦调和改正，单位：rad
        # 14   | Cis              | 轨道倾角正弦调和改正，单位：rad
        # 15   | Crc              | 轨道半径余弦调和改正，单位：m
        # 16   | Crs              | 轨道半径正弦调和改正，单位：m

        # 统一从配置的常量提供器读取 Aref（支持 BDS MEO/IGSO/GEO 等细分）
        Aref = float(self.config.nav18_constants.get_aref_m(sat_id))
        # 地球自转角速度（与 nav18_position_calculator/brd18.cpp 一致）
        w_e = float(WEARTH_CGCS2000 if sat_id[0] == "C" else WEARTH)

        # 单位转换：a → sqrt(a)
        # EE.txt 中 a_delta 实际存储的是 a 相对于 Aref 的偏差（单位：米）
        # 需要转换为 sqrt(a) 相对于 sqrt(Aref) 的偏差（单位：m^(1/2)）
        a_abs = cnav.a_delta + Aref  # 绝对半长轴
        sqrt_a_abs = math.sqrt(a_abs)
        sqrt_a_relative = sqrt_a_abs - math.sqrt(Aref)  # 相对于 sqrt(Aref) 的偏差

        # 转换 sqrt_A_dot: d(sqrt(a))/dt = (1/(2*sqrt(a))) * da/dt
        sqrt_a_dot = cnav.a_dot / (2.0 * sqrt_a_abs)

        # === Omega0 去长尾处理（周跨越 toe_sow 回绕）===
        # brd18.cpp 位置计算实际使用：
        #   L = Ω0 + tk*(Ωdot + dOMGref - ωe) - ωe*toe_sow
        # 为避免 Ω0 在周跨越处出现系统性跳变，这里存储/量化的是：
        #   Ωbar = wrap_pi(Ω0 - ωe*toe_sow)
        # 解码端会用 toe_sow 还原回 Ω0（保证位置计算一致）。
        toe_sow = float(record.toe_sow)
        Omega_bar = _wrap_pi(cnav.Omega0 - w_e * toe_sow)

        # 量化 + 反量化所有参数（使用 SATURATE 策略，记录溢出）
        def quant_dequant(value, param_name):
            q, overflow = quantize(value, BASE_QUANT[param_name], OverflowStrategy.SATURATE)
            if overflow:
                self.overflow_count += 1
                self.overflow_details.append({
                    "satellite": record.satellite_id,
                    "field": f"base.{param_name}",
                    "value": value,
                    "range": BASE_QUANT[param_name].range_real,
                    "bits": BASE_QUANT[param_name].bits,
                    "lsb": BASE_QUANT[param_name].lsb,
                })
            return dequantize(q, BASE_QUANT[param_name])

        return BaseOrbit(
            sqrt_A=quant_dequant(sqrt_a_relative, 'sqrt_A'),
            e=quant_dequant(cnav.e, 'e'),
            i0=quant_dequant(cnav.i0, 'i0'),
            Omega0=quant_dequant(Omega_bar, 'Omega0'),
            omega=quant_dequant(cnav.omega, 'omega'),
            M0=quant_dequant(cnav.M0, 'M0'),
            Delta_n=quant_dequant(cnav.Delta_n, 'Delta_n'),
            Omegadot=quant_dequant(cnav.Omegadot, 'Omegadot'),
            sqrt_A_dot=quant_dequant(sqrt_a_dot, 'sqrt_A_dot'),
            Delta_n_dot=quant_dequant(cnav.Delta_n_dot, 'Delta_n_dot'),
            IDOT=quant_dequant(cnav.IDOT, 'IDOT'),
            Crs=quant_dequant(cnav.Crs, 'Crs'),
            Cuc=quant_dequant(cnav.Cuc, 'Cuc'),
            Cus=quant_dequant(cnav.Cus, 'Cus'),
            Cic=quant_dequant(cnav.Cic, 'Cic'),
            Cis=quant_dequant(cnav.Cis, 'Cis'),
            Crc=quant_dequant(cnav.Crc, 'Crc')
        )

    def _encode_delta_orbit(self, sat_id: str, prev_rec: nav_record, curr_rec: nav_record,
                           epoch_interval: EpochInterval) -> DeltaOrbit:
        """
        编码 Delta Orbit（差分）- 带量化

        Args:
            sat_id: 卫星ID
            prev_rec: 前一个历元
            curr_rec: 当前历元
            epoch_interval: 历元间隔

        Returns:
            DeltaOrbit 对象
        """
        # 规范化：解决供应商偶发 e<0 导致的 ω/M0 ~π 跳变（等价表示，不改变位置）
        prev_cnav = normalize_cnav(prev_rec.cnav)
        curr_cnav = normalize_cnav(curr_rec.cnav)

        # 时间间隔（秒）
        dt = epoch_interval.seconds

        # 统一从配置的常量提供器读取 Aref（支持 BDS MEO/IGSO/GEO 等细分）
        Aref = float(self.config.nav18_constants.get_aref_m(sat_id))
        # 地球自转角速度（与 nav18_position_calculator/brd18.cpp 一致）
        w_e = float(WEARTH_CGCS2000 if sat_id[0] == "C" else WEARTH)

        # 前一个历元的转换
        prev_a_abs = prev_cnav.a_delta + Aref
        prev_sqrt_a_abs = math.sqrt(prev_a_abs)
        prev_sqrt_a_relative = prev_sqrt_a_abs - math.sqrt(Aref)
        prev_sqrt_a_dot = prev_cnav.a_dot / (2.0 * prev_sqrt_a_abs)

        # 当前历元的转换
        curr_a_abs = curr_cnav.a_delta + Aref
        curr_sqrt_a_abs = math.sqrt(curr_a_abs)
        curr_sqrt_a_relative = curr_sqrt_a_abs - math.sqrt(Aref)
        curr_sqrt_a_dot = curr_cnav.a_dot / (2.0 * curr_sqrt_a_abs)

        # 差分公式（与 Nav18PositionCalculator 的传播保持一致）：
        #
        # 传播中：n(t) = n0 + Δn + 0.5*Δn_dot*t
        # 因此跨历元 dt 的平均积分项约为：
        #   ∫0..dt n(t) dt = (n0 + Δn)*dt + 0.25*Δn_dot*dt^2
        #
        # ΔM0' 采用"预测+残差"的方式，避免跨 2π 的大残差：
        #   ΔM0' = M0(n) - [ M0(n-1) + (n0 + Δn(n-1))*dt + 0.25*Δn_dot(n-1)*dt^2 ]
        #
        # ΔΩ0' 也采用预测项：
        #   ΔΩ0' = Ω0(n) - [ Ω0(n-1) + (Ωdot(n-1) + dOMGref)*dt ]
        # 注意：dOMGref 对应 nav18_position_calculator 里的 domgref_radps。
        # 如果你的 Omegadot 已是"绝对 Ωdot"，则应将 domgref_radps 配为 0。
        # 其他参数：简单差分

        # 参数对应关系：M0, Delta_n, Delta_n_dot, Omegadot
        # n0 = sqrt(mu / a^3) using prev a_abs
        n0 = math.sqrt(GME / (prev_a_abs ** 3))
        delta_M0_prime = curr_cnav.M0 - (
            prev_cnav.M0
            + (n0 + prev_cnav.Delta_n) * dt
            + 0.25 * prev_cnav.Delta_n_dot * dt * dt
        )
        delta_M0_prime = _wrap_pi(delta_M0_prime)
        # === Omega0 去长尾处理：用 Ωbar 做差分（见 _encode_base_orbit）===
        # Ωbar = wrap_pi(Ω0 - ωe*toe_sow)
        # 预测项使用 (Ωdot + dOMGref - ωe)*dt
        domgref = float(self.config.nav18_constants.get_domgref_radps(sat_id))
        prev_toe_sow = float(prev_rec.toe_sow)
        curr_toe_sow = float(curr_rec.toe_sow)
        prev_Omega_bar = _wrap_pi(prev_cnav.Omega0 - w_e * prev_toe_sow)
        curr_Omega_bar = _wrap_pi(curr_cnav.Omega0 - w_e * curr_toe_sow)
        delta_Omega0_prime = curr_Omega_bar - (prev_Omega_bar + (prev_cnav.Omegadot + domgref - w_e) * dt)
        delta_Omega0_prime = _wrap_pi(delta_Omega0_prime)

        # 计算所有差分值
        delta_sqrt_A = curr_sqrt_a_relative - prev_sqrt_a_relative
        delta_e = curr_cnav.e - prev_cnav.e
        delta_i0 = curr_cnav.i0 - prev_cnav.i0
        delta_omega = _wrap_pi(curr_cnav.omega - prev_cnav.omega)
        delta_Delta_n = curr_cnav.Delta_n - prev_cnav.Delta_n
        delta_Omegadot = curr_cnav.Omegadot - prev_cnav.Omegadot
        delta_sqrt_A_dot = curr_sqrt_a_dot - prev_sqrt_a_dot
        delta_Delta_n_dot = curr_cnav.Delta_n_dot - prev_cnav.Delta_n_dot
        delta_IDOT = curr_cnav.IDOT - prev_cnav.IDOT
        delta_Crs = curr_cnav.Crs - prev_cnav.Crs
        delta_Cuc = curr_cnav.Cuc - prev_cnav.Cuc
        delta_Cus = curr_cnav.Cus - prev_cnav.Cus
        delta_Cic = curr_cnav.Cic - prev_cnav.Cic
        delta_Cis = curr_cnav.Cis - prev_cnav.Cis
        delta_Crc = curr_cnav.Crc - prev_cnav.Crc

        # 量化 + 反量化所有差分参数（使用 SATURATE 策略，记录溢出）
        def quant_dequant_delta(value, param_name):
            q, overflow = quantize(value, DELTA_QUANT[param_name], OverflowStrategy.SATURATE)
            if overflow:
                self.overflow_count += 1
                self.overflow_details.append({
                    "satellite": curr_rec.satellite_id,
                    "field": f"delta.{param_name}",
                    "value": value,
                    "range": DELTA_QUANT[param_name].range_real,
                    "bits": DELTA_QUANT[param_name].bits,
                    "lsb": DELTA_QUANT[param_name].lsb,
                })
            return dequantize(q, DELTA_QUANT[param_name])

        delta = DeltaOrbit(
            delta_sqrt_A=quant_dequant_delta(delta_sqrt_A, 'sqrt_A'),
            delta_e=quant_dequant_delta(delta_e, 'e'),
            delta_i0=quant_dequant_delta(delta_i0, 'i0'),
            delta_Omega0=quant_dequant_delta(delta_Omega0_prime, 'Omega0'),
            delta_omega=quant_dequant_delta(delta_omega, 'omega'),
            delta_M0=quant_dequant_delta(delta_M0_prime, 'M0'),
            delta_Delta_n=quant_dequant_delta(delta_Delta_n, 'Delta_n'),
            delta_Omegadot=quant_dequant_delta(delta_Omegadot, 'Omegadot'),
            delta_sqrt_A_dot=quant_dequant_delta(delta_sqrt_A_dot, 'sqrt_A_dot'),
            delta_Delta_n_dot=quant_dequant_delta(delta_Delta_n_dot, 'Delta_n_dot'),
            delta_IDOT=quant_dequant_delta(delta_IDOT, 'IDOT'),
            delta_Crs=quant_dequant_delta(delta_Crs, 'Crs'),
            delta_Cuc=quant_dequant_delta(delta_Cuc, 'Cuc'),
            delta_Cus=quant_dequant_delta(delta_Cus, 'Cus'),
            delta_Cic=quant_dequant_delta(delta_Cic, 'Cic'),
            delta_Cis=quant_dequant_delta(delta_Cis, 'Cis'),
            delta_Crc=quant_dequant_delta(delta_Crc, 'Crc')
        )

        return delta

    def _check_delta_overflow(self, delta: DeltaOrbit, sat_id: str):
        """检查差分值是否溢出"""
        params_map = {
            'sqrt_A': (delta.delta_sqrt_A, DELTA_QUANT['sqrt_A']),
            'e': (delta.delta_e, DELTA_QUANT['e']),
            'i0': (delta.delta_i0, DELTA_QUANT['i0']),
            'Omega0': (delta.delta_Omega0, DELTA_QUANT['Omega0']),
            'omega': (delta.delta_omega, DELTA_QUANT['omega']),
            'M0': (delta.delta_M0, DELTA_QUANT['M0']),
            'Delta_n': (delta.delta_Delta_n, DELTA_QUANT['Delta_n']),
            'Omegadot': (delta.delta_Omegadot, DELTA_QUANT['Omegadot']),
            'sqrt_A_dot': (delta.delta_sqrt_A_dot, DELTA_QUANT['sqrt_A_dot']),
            'Delta_n_dot': (delta.delta_Delta_n_dot, DELTA_QUANT['Delta_n_dot']),
            'IDOT': (delta.delta_IDOT, DELTA_QUANT['IDOT']),
            'Crs': (delta.delta_Crs, DELTA_QUANT['Crs']),
            'Cuc': (delta.delta_Cuc, DELTA_QUANT['Cuc']),
            'Cus': (delta.delta_Cus, DELTA_QUANT['Cus']),
            'Cic': (delta.delta_Cic, DELTA_QUANT['Cic']),
            'Cis': (delta.delta_Cis, DELTA_QUANT['Cis']),
            'Crc': (delta.delta_Crc, DELTA_QUANT['Crc']),
        }

        for param_name, (value, quant_params) in params_map.items():
            try:
                _, overflow = quantize(value, quant_params, self.config.overflow_strategy)
                if overflow:
                    self.overflow_count += 1
                    self.overflow_details.append({
                        'satellite': sat_id,
                        'parameter': param_name,
                        'value': value,
                        'range': quant_params.range_real
                    })
            except OverflowError as e:
                self.overflow_count += 1
                self.overflow_details.append({
                    'satellite': sat_id,
                    'parameter': param_name,
                    'value': value,
                    'range': quant_params.range_real,
                    'error': str(e)
                })
                if self.config.overflow_strategy == OverflowStrategy.REPORT_ERROR:
                    raise

    def _save_json(self, encoded_satellites: Dict[str, SatelliteEPO], output_file: Path):
        """保存为 JSON 格式（调试用）"""
        json_data = {}
        for sat_id, epo_data in encoded_satellites.items():
            self._apply_quant_for_sat(sat_id)
            json_data[sat_id] = {
                'header': {
                    'prn': epo_data.header.prn,
                    'system': epo_data.header.system.name,
                    'start_week': epo_data.header.start_week,
                    'start_tow': epo_data.header.start_tow,
                    'num_epochs': epo_data.header.num_epochs,
                    'epoch_interval_hours': epo_data.header.epoch_interval.hours,
                    'version': epo_data.header.version,
                },
                'static_params': {
                    'af0': epo_data.static_params.af0,
                    'af1': epo_data.static_params.af1,
                    'af2': epo_data.static_params.af2,
                    'tgd1': epo_data.static_params.tgd1,
                    'tgd2': epo_data.static_params.tgd2,
                    'health': epo_data.static_params.health,
                },
                'base_orbit': {
                    'sqrt_A': epo_data.base_orbit.sqrt_A,
                    'e': epo_data.base_orbit.e,
                    'i0': epo_data.base_orbit.i0,
                    'Omega0': epo_data.base_orbit.Omega0,
                    'omega': epo_data.base_orbit.omega,
                    'M0': epo_data.base_orbit.M0,
                    'Delta_n': epo_data.base_orbit.Delta_n,
                    'Omegadot': epo_data.base_orbit.Omegadot,
                    'sqrt_A_dot': epo_data.base_orbit.sqrt_A_dot,
                    'Delta_n_dot': epo_data.base_orbit.Delta_n_dot,
                    'IDOT': epo_data.base_orbit.IDOT,
                    'Crs': epo_data.base_orbit.Crs,
                    'Cuc': epo_data.base_orbit.Cuc,
                    'Cus': epo_data.base_orbit.Cus,
                    'Cic': epo_data.base_orbit.Cic,
                    'Cis': epo_data.base_orbit.Cis,
                    'Crc': epo_data.base_orbit.Crc,
                },
                'delta_orbits': [
                    {
                        'delta_sqrt_A': d.delta_sqrt_A,
                        'delta_e': d.delta_e,
                        'delta_i0': d.delta_i0,
                        'delta_Omega0': d.delta_Omega0,
                        'delta_omega': d.delta_omega,
                        'delta_M0': d.delta_M0,
                        'delta_Delta_n': d.delta_Delta_n,
                        'delta_Omegadot': d.delta_Omegadot,
                        'delta_sqrt_A_dot': d.delta_sqrt_A_dot,
                        'delta_Delta_n_dot': d.delta_Delta_n_dot,
                        'delta_IDOT': d.delta_IDOT,
                        'delta_Crs': d.delta_Crs,
                        'delta_Cuc': d.delta_Cuc,
                        'delta_Cus': d.delta_Cus,
                        'delta_Cic': d.delta_Cic,
                        'delta_Cis': d.delta_Cis,
                        'delta_Crc': d.delta_Crc,
                    }
                    for d in epo_data.delta_orbits
                ],
                'total_bits': epo_data.total_bits,
                'total_bytes': epo_data.total_bytes,
            }

        with open(output_file, 'w', encoding='utf-8') as f:
            json.dump(json_data, f, indent=2, ensure_ascii=False)

    def _save_binary(self, encoded_satellites: Dict[str, SatelliteEPO], output_file: Path):
        """保存为二进制格式（bit-stream）"""
        writer = _BitWriter()
        sat_ids = sorted(encoded_satellites.keys())
        writer.write_bits(len(sat_ids), 16)

        for sat_id in sat_ids:
            self._apply_quant_for_sat(sat_id)
            epo = encoded_satellites[sat_id]
            h = epo.header

            # Header
            writer.write_bits(h.prn, 8)
            writer.write_bits(h.system.value, 3)
            writer.write_bits(h.start_week, 13)
            writer.write_bits(h.start_tow, 20)
            writer.write_bits(h.num_epochs, 5)
            writer.write_bits(h.epoch_interval.code, 4)
            writer.write_bits(h.version, 4)
            writer.write_bits(h.reserved, 7)

            # Static
            _write_quant_bin(self, writer, epo.static_params.af0, STATIC_QUANT['af0'], "static.af0", sat_id)
            _write_quant_bin(self, writer, epo.static_params.af1, STATIC_QUANT['af1'], "static.af1", sat_id)
            _write_quant_bin(self, writer, epo.static_params.af2, STATIC_QUANT['af2'], "static.af2", sat_id)
            _write_quant_bin(self, writer, epo.static_params.tgd1, STATIC_QUANT['TGD1'], "static.tgd1", sat_id)
            _write_quant_bin(self, writer, epo.static_params.tgd2, STATIC_QUANT['TGD2'], "static.tgd2", sat_id)
            _write_quant_bin(self, writer, epo.static_params.health, STATIC_QUANT['health'], "static.health", sat_id)
            writer.write_bits(0, 4)

            # Base
            for k in _BASE_ORDER:
                _write_quant_bin(self, writer, getattr(epo.base_orbit, k), BASE_QUANT[k], f"base.{k}", sat_id)

            # Delta
            for d in epo.delta_orbits:
                for k in _DELTA_ORDER:
                    _write_quant_bin(self, writer, getattr(d, f"delta_{k}"), DELTA_QUANT[k], f"delta.{k}", sat_id)

        output_file.write_bytes(writer.to_bytes())

    def _epo_to_bytes(self, sat_id: str, epo: SatelliteEPO) -> bytes:
        """将单颗卫星的 SatelliteEPO 序列化为 bit-stream 字节（不含全局卫星计数头）"""
        self._apply_quant_for_sat(sat_id)
        writer = _BitWriter()
        h = epo.header

        # Header
        writer.write_bits(h.prn, 8)
        writer.write_bits(h.system.value, 3)
        writer.write_bits(h.start_week, 13)
        writer.write_bits(h.start_tow, 20)
        writer.write_bits(h.num_epochs, 5)
        writer.write_bits(h.epoch_interval.code, 4)
        writer.write_bits(h.version, 4)
        writer.write_bits(h.reserved, 7)

        # Static
        _write_quant_bin(self, writer, epo.static_params.af0,    STATIC_QUANT['af0'],    "static.af0",    sat_id)
        _write_quant_bin(self, writer, epo.static_params.af1,    STATIC_QUANT['af1'],    "static.af1",    sat_id)
        _write_quant_bin(self, writer, epo.static_params.af2,    STATIC_QUANT['af2'],    "static.af2",    sat_id)
        _write_quant_bin(self, writer, epo.static_params.tgd1,   STATIC_QUANT['TGD1'],   "static.tgd1",   sat_id)
        _write_quant_bin(self, writer, epo.static_params.tgd2,   STATIC_QUANT['TGD2'],   "static.tgd2",   sat_id)
        _write_quant_bin(self, writer, epo.static_params.health, STATIC_QUANT['health'], "static.health", sat_id)
        writer.write_bits(0, 4)  # reserved padding

        # Base orbit
        for k in _BASE_ORDER:
            _write_quant_bin(self, writer, getattr(epo.base_orbit, k), BASE_QUANT[k], f"base.{k}", sat_id)

        # Delta orbits
        for d in epo.delta_orbits:
            for k in _DELTA_ORDER:
                _write_quant_bin(self, writer, getattr(d, f"delta_{k}"), DELTA_QUANT[k], f"delta.{k}", sat_id)

        return writer.to_bytes()

    def encode_to_satellite_bytes_dict(self, ee_file: str) -> Dict[str, bytes]:
        """
        解析 EE.txt，对每颗卫星差分编码，返回 {sat_id: 二进制bytes} 字典。

        Args:
            ee_file: EE.txt 文件路径

        Returns:
            dict: {卫星ID: 该卫星的 bit-stream 字节}
        """
        parser = FlexibleNavParser()
        nav_data = parser.parse_file(ee_file)

        result: Dict[str, bytes] = {}
        for sat_id, records in nav_data.items():
            try:
                self._apply_quant_for_sat(sat_id)
                epo = self._encode_satellite(sat_id, records)
                result[sat_id] = self._epo_to_bytes(sat_id, epo)
            except Exception as e:
                print(f"警告: {sat_id} 编码失败: {e}")

        return result

    def _compute_statistics(self, encoded_satellites: Dict[str, SatelliteEPO],
                           ee_file: str) -> Dict:
        """计算统计信息"""
        import os

        # 原始文件大小
        original_size = os.path.getsize(ee_file)

        # 压缩后大小
        total_bits = 0
        for sat_id, epo in encoded_satellites.items():
            self._apply_quant_for_sat(sat_id)
            total_bits += epo.total_bits
        compressed_size = total_bits / 8.0

        # 压缩率
        compression_ratio = original_size / compressed_size if compressed_size > 0 else 0

        # 每颗卫星统计
        per_satellite_stats = {}
        for sat_id, epo in encoded_satellites.items():
            self._apply_quant_for_sat(sat_id)
            per_satellite_stats[sat_id] = {
                'num_epochs': epo.header.num_epochs,
                'total_bits': epo.total_bits,
                'total_bytes': epo.total_bytes,
            }

        return {
            'num_satellites': len(encoded_satellites),
            'original_size_bytes': original_size,
            'compressed_size_bytes': compressed_size,
            'compression_ratio': compression_ratio,
            'overflow_count': self.overflow_count,
            'overflow_details': self.overflow_details,
            'bin_overflow_count': self.bin_overflow_count,
            'bin_overflow_details': self.bin_overflow_details,
            'per_satellite': per_satellite_stats,
        }
