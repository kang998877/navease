# xh_epo 模块介绍

## 概述

`xh_epo` 是一个 GNSS 星历差分编解码模块，用于将广播星历数据（EE.txt 格式）进行差分编码和量化压缩，生成紧凑的二进制格式，并支持解码还原。该模块采用 17 参数模型（Nav18），支持 GPS、北斗、Galileo、GLONASS、QZSS 等多系统卫星。

## 目录结构

```
xh_epo/
├── __init__.py                    # 模块入口
├── cnav_param_names.py            # CNAV 参数定义与常量
├── ee_xh_cnav_parser.py           # EE.txt 文件解析器
├── epo_data_structures.py         # 数据结构定义
├── epo_quantization.py            # 量化/反量化函数
├── epo_encoder.py                 # 差分编码器
├── epo_decoder.py                 # 差分解码器
├── nav18_constants_provider.py    # Nav18 常量提供器
├── nav18_ephemeris_normalizer.py  # 星历参数规范化
├── nav18_position_calculator.py   # 位置/速度计算器
├── compare_ee_files.py            # EE 文件比较工具
├── eph_data_check.py              # 星历数据校验工具
├── generate_epo_comparison.py     # 编解码比较报告生成
├── test_epo_encoder.py            # 编码器测试
├── test_epo_decoder.py            # 解码器测试
└── test_full_encode_decode.py     # 完整编解码测试
```

## 核心模块说明

### 1. cnav_param_names.py - CNAV 参数定义

定义了 17 个轨道参数的索引映射、量化参数和 GNSS 常量。

**主要导出：**

| 名称 | 说明 |
|------|------|
| `CNAV_PARAM_NAMES` | 参数名称元组 (X[0]~X[16]) |
| `BASE_QUANT` | 基准轨道量化参数表 |
| `DELTA_QUANT` | 差分轨道量化参数表 |
| `STATIC_QUANT` | 静态参数量化参数表 |
| `Nav18Cnav` | 17 参数结构体 |
| `GNSSSystem` | GNSS 系统枚举 |
| `EpochInterval` | 历元间隔枚举 |
| `GME`, `WEARTH` | GNSS 常量 |

**17 参数对照表：**

| 索引 | 参数名 | 中文描述 | 单位 |
|------|--------|----------|------|
| X[0] | a_delta | Δa (半长轴偏差) | m |
| X[1] | a_dot | ȧ (半长轴变化率) | m/s |
| X[2] | e | 偏心率 | - |
| X[3] | i0 | i₀ (轨道倾角) | rad |
| X[4] | Omega0 | Ω₀ (升交点赤经) | rad |
| X[5] | omega | ω (近地点幅角) | rad |
| X[6] | M0 | M₀ (平近点角) | rad |
| X[7] | Delta_n | Δn (平均角速度修正) | rad/s |
| X[8] | Delta_n_dot | Δṅ (平均角速度修正变化率) | rad/s² |
| X[9] | Omegadot | Ω̇ (升交点赤经变化率) | rad/s |
| X[10] | IDOT | i̇ (轨道倾角变化率) | rad/s |
| X[11] | Cuc | 纬度幅角余弦调和 | rad |
| X[12] | Cus | 纬度幅角正弦调和 | rad |
| X[13] | Cic | 轨道倾角余弦调和 | rad |
| X[14] | Cis | 轨道倾角正弦调和 | rad |
| X[15] | Crc | 轨道半径余弦调和 | m |
| X[16] | Crs | 轨道半径正弦调和 | m |

### 2. ee_xh_cnav_parser.py - EE.txt 解析器

解析 EE.txt 格式的星历文件，提取 17 参数和钟差参数。

**主要类：**

- `nav_record`: 星历记录数据结构
- `FlexibleNavParser`: 灵活的星历解析器

**使用示例：**

```python
from xh_epo.ee_xh_cnav_parser import FlexibleNavParser

parser = FlexibleNavParser()
nav_data = parser.parse_file("ee.txt")
# nav_data: Dict[sat_id, List[nav_record]]
```

### 3. epo_data_structures.py - 数据结构定义

定义差分编码所需的核心数据结构。

**主要数据结构：**

| 结构 | 说明 | 位宽 |
|------|------|------|
| `BlockHeader` | 数据块头部 | 64 bit |
| `StaticParameters` | 静态参数 (钟差/TGD/健康状态) | 可配置 |
| `BaseOrbit` | 基准轨道 (I-frame) | 可配置 |
| `DeltaOrbit` | 差分轨道 (P-frame) | 可配置 |
| `SatelliteEPO` | 单颗卫星完整 EPO 数据 | - |
| `EPOConfig` | 编码配置 | - |

**BlockHeader 结构 (64 bit)：**

| 字段 | 位宽 | 说明 |
|------|------|------|
| prn | 8 | 卫星编号 (1-255) |
| system | 3 | 系统标识 |
| start_week | 13 | GPS 周 |
| start_tow | 20 | 周内秒 |
| num_epochs | 5 | 历元数量 |
| epoch_interval | 4 | 历元间隔编码 |
| version | 4 | 协议版本 |
| reserved | 7 | 预留 |

### 4. epo_quantization.py - 量化函数

实现浮点数与量化整数之间的转换。

**主要函数：**

```python
def quantize(value: float, params: QuantizationParams, 
             strategy: OverflowStrategy) -> Tuple[int, bool]:
    """将浮点数量化为整数"""

def dequantize(quantized: int, params: QuantizationParams) -> float:
    """将量化整数反量化为浮点数"""
```

**溢出处理策略：**

- `SATURATE`: 饱和处理
- `INSERT_IFRAME`: 插入新 I-frame
- `REPORT_ERROR`: 报错记录

### 5. epo_encoder.py - 差分编码器

将 EE.txt 编码为差分格式（JSON + 二进制）。

**编码流程：**

1. 解析 EE.txt 文件
2. 编码 Block Header
3. 编码 Static Parameters
4. 编码 Base Orbit (第一个历元)
5. 编码 Delta Orbits (后续历元)
6. 输出 JSON 和二进制文件

**关键差分公式：**

```
ΔM0' = M0(n) - [M0(n-1) + (n0 + Δn(n-1))×Δt + 0.25×Δn_dot(n-1)×Δt²]
ΔΩ0' = Ωbar(n) - [Ωbar(n-1) + (Ωdot(n-1) + dOMGref - ωe)×Δt]
```

**使用示例：**

```python
from xh_epo.epo_encoder import DifferentialEncoder
from xh_epo.epo_data_structures import EPOConfig

config = EPOConfig(quant_config_json="quant_cfg.json")
encoder = DifferentialEncoder(config)
stats = encoder.encode_from_file("ee.txt", "output_dir")
```

### 6. epo_decoder.py - 差分解码器

从二进制/JSON 文件解码为 EE.txt。

**解码流程：**

1. 读取二进制文件
2. 解码 Block Header
3. 解码 Static Parameters
4. 解码 Base Orbit
5. 解码并累积 Delta Orbits
6. 输出 EE.txt 文件

**使用示例：**

```python
from xh_epo.epo_decoder import BinaryDecoder

decoder = BinaryDecoder(quant_config_json="quant_cfg.json")
decoder.decode_from_binary("epo_compressed.bin", "ee_decoded.txt")
```

### 7. nav18_constants_provider.py - 常量提供器

统一管理各系统的 Aref（半长轴参考值）和 dOMGref（升交点赤经变化率参考值）。

**主要功能：**

- 按卫星系统提供不同的常量
- 支持 BDS MEO/IGSO/GEO 细分
- 支持按卫星覆盖配置

**默认值：**

| 系统 | Aref (m) |
|------|----------|
| G (GPS) | 26,559,710 |
| C (BDS) | 42,164,200 |
| E (Galileo) | 29,599,800 |
| R (GLONASS) | 25,508,000 |
| J (QZSS) | 42,164,200 |

### 8. nav18_ephemeris_normalizer.py - 参数规范化

解决供应商数据中偶发的 e<0 问题，避免差分统计出现假长尾。

**规范化规则（当 e<0 时）：**

```
e := -e
omega := omega + π
M0 := M0 - π
```

### 9. nav18_position_calculator.py - 位置计算器

基于 17 参数计算卫星位置、速度和钟差。

**计算流程：**

1. 计算半长轴和平均角速度
2. 计算平近点角
3. 解开普勒方程
4. 计算真近点角
5. 计算摄动改正
6. 计算 ECEF 坐标

**使用示例：**

```python
from xh_epo.nav18_position_calculator import Nav18PositionCalculator

calc = Nav18PositionCalculator(constants_provider=provider)
pos = calc.calc("G01", record, t)
# pos.position: [X, Y, Z] (m)
# pos.velocity: [Vx, Vy, Vz] (m/s)
# pos.clock_bias: (ns)
```

## 工具脚本

### compare_ee_files.py

比较原始 EE.txt 和解码后的 EE.txt，计算参数误差统计。

### eph_data_check.py

对比 eph dump 文件与广播星历（RINEX3 MN.rnx）的内容一致性。

### generate_epo_comparison.py

生成 EPO 编码/解码的比较报告，计算位置误差并生成图形化报告。

### test_full_encode_decode.py

完整的编码-解码测试流程：

1. 读取 EE.txt
2. 编码 + 量化 → 二进制文件
3. 解码 + 反量化 → 新的 EE.txt
4. 比较位置误差

## 配置文件

### quant_cfg.json

量化配置文件，按系统区分 DELTA_QUANT 和 STATIC_QUANT：

```json
{
  "G": {
    "DELTA_QUANT": {"M0": {"bits": 24, "lsb": 1e-6}},
    "STATIC_QUANT": {"af0": {"bits": 25, "lsb": 4.656e-10}}
  },
  "C": { ... },
  "E": { ... },
  "R": { ... },
  "J": { ... }
}
```

## 压缩效果

典型压缩比约为 **10:1**，具体取决于：
- 历元数量
- 历元间隔
- 参数变化范围

## 误差分析

量化误差主要来源：
1. 参数量化截断
2. 差分累积误差
3. 角度包裹处理

典型位置误差：
- TOE 时刻：< 0.1 m
- TOE ± 4 小时：< 0.5 m

## 依赖关系

```
cnav_param_names.py (基础常量)
    ↓
nav18_constants_provider.py (常量提供器)
    ↓
epo_data_structures.py (数据结构)
    ↓
epo_quantization.py (量化函数)
    ↓
ee_xh_cnav_parser.py (解析器)
    ↓
nav18_ephemeris_normalizer.py (规范化)
    ↓
epo_encoder.py / epo_decoder.py (编解码器)
    ↓
nav18_position_calculator.py (位置计算)
```

## 参考文档

- GPS ICD IS-200H (CNAV 消息格式)
- 北斗 ICD B3I
- RINEX 3.04 格式规范
