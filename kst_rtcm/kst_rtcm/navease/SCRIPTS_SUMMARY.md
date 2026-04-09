# Navease 脚本说明与使用汇总

本文档汇总 `navease` 及子目录下所有可执行脚本的用途与用法。运行前请确保已安装依赖（如 `pymysql`、`requests`、`bitstruct` 等），且数据库/API 配置与当前环境一致。

---

## 一、navease/ 根目录

### 1. new_test.py

**用途**：测试单 GNSS 系统及组合系统的 EPH/EPO 数据获取（带位置信息）。支持单系统（GPS/BDS/Galileo/GLONASS/QZSS）、组合系统（BDS+Galileo、GLONASS+QZSS）、组合 EPO+EPH 单次请求、以及新 Key 下分别请求 EPO/EPH。从数据库取密钥并生成凭证，请求 Navease API，校验返回 URL 并打印结果。

**用法**：
```bash
cd navease
python new_test.py
```
- 仅运行「组合 EPO+EPH 单次请求」：
  ```bash
  python new_test.py --only-combo-epo-eph
  ```
- 数据类型在脚本内通过 `DATA_TYPE = "epo"` 或 `"eph"` 切换；测试位置为北京（可改 `TEST_LOCATION`）。

---

### 2. api_tests.py

**用途**：Navease API 用例集合。验证鉴权、参数校验、多位置、组合系统等；TC-001 成功后会下载数据到 `dl/` 或 `range_dl/` 并解析为 .eph/.rtcm3。依赖 `new_test` 的凭证生成与 KSR 解析、以及项目根下的 `rtcm_checker`（kst_rtcm）做 RTCM 解析。

**用法**：
```bash
python api_tests.py              # 运行全部用例
python api_tests.py 001          # 仅 TC-001 正常鉴权
python api_tests.py 005          # 仅 TC-005 配额耗尽（testappkey010）
python api_tests.py 003          # 仅 TC-003 非法 data 参数
python api_tests.py combo        # 组合测试：北京+纽约，下载并对比
python api_tests.py traverse     # 五位置×四系统遍历，下载到 dl/
```

---

### 3. test_single_systems_with_loc.py

**用途**：测试所有单 GNSS 系统的 EPH 数据（不含组合），请求时带 `loc` 字段。使用固定 APPKEY，从数据库取密钥，逐个系统请求并校验 URL。

**用法**：
```bash
python test_single_systems_with_loc.py
```

---

### 4. concurrent_api_test.py

**用途**：API 并发测试，模拟多用户同时请求，验证接口稳定性。

**用法**：
```bash
python concurrent_api_test.py              # 默认 10 并发，每人 1 次
python concurrent_api_test.py 20 3         # 20 并发，每人 3 次，共 60 次
```

---

### 5. test_cdn_range_download.py

**用途**：CDN Range 下载测试。通过 Range 头按 1KB 分片下载，模拟芯片分片加载；可指定 URL 或使用内置测试 URL，下载完成后可调用 RTCM 解析。

**用法**：
```bash
python test_cdn_range_download.py
```
（脚本内可配置 URL、保存路径等。）

---

### 6. compare_eph_with_rinex.py

**用途**：用 BRDC00WRD 标准星历与 Navease 获取的星历（.eph）对比。支持 GPS/BDS/Galileo/QZSS，按 (prn, toes)/(prn, iode) 匹配后逐字段比较。可将标准 RINEX 转为 .eph 格式便于统一查看。

**用法**：
```bash
python compare_eph_with_rinex.py                    # 对 dl/ 下全部 .eph 与标准星历对比
python compare_eph_with_rinex.py 你的.eph 文件     # 仅对比指定文件
python compare_eph_with_rinex.py --strict          # 容差为 0，仅完全相等判为一致
python compare_eph_with_rinex.py --show-diff       # 打印各字段最大绝对差
python compare_eph_with_rinex.py --detail          # 输出每个文件的行号明细
python compare_eph_with_rinex.py --export-rinex [路径]   # 将标准 RINEX 转为 .eph
python compare_eph_with_rinex.py --rinex <路径>    # 指定标准星历 RINEX 文件
python compare_eph_with_rinex.py --output <路径>  # 将对比结果写入文件
python compare_eph_with_rinex.py --dir <目录>     # 对目录下全部 .eph 与同目录标准星历对比，结果写入 compare_result.txt
```

---

### 6b. run_extreme_location_compare.py

**用途**：极端位置测试结果一键处理：解析指定文件夹内所有 .bin → .eph，再与同目录标准星历（.rnx/.rnxn）对比，结果写入该目录下 `compare_result.txt`。若目录中已有 .eph 可加 `--no-parse` 仅做对比。

**用法**：
```bash
python run_extreme_location_compare.py "dl/3.13极端位置测试"   # 默认目录
python run_extreme_location_compare.py "path/to/your_folder"
python run_extreme_location_compare.py "path/to/folder" --no-parse   # 跳过 .bin 解析，仅对比已有 .eph
```

**要求**：文件夹内需有标准星历（至少一个 .rnx 或 .rnxn）；测试结果为 .bin 或已解析的 .eph。

---

### 7. clear_dl_dirs.py

**用途**：一键清除 `dl` 和 `range_dl` 目录下的所有文件。

**用法**：
```bash
python clear_dl_dirs.py        # 会提示确认
python clear_dl_dirs.py -y     # 跳过确认直接清除
```

---

## 二、navease/epo/

### 8. parse_bundle_29_result.py

**用途**：解析 `bundle (29).bin`，逐条输出 RTCM 消息详情（含 EPO 4047）。按 0xD3 前导、长度、CRC 解析帧，对 4047 输出扩展 ID 与载荷预览；结果写入同目录 `bundle (29)_parsed_result.txt`。

**用法**：
```bash
cd navease/epo
python parse_bundle_29_result.py
```
（输入路径在脚本内写死为同目录 `bundle (29).bin`。）

---

### 9. parse_epo_custom.py

**用途**：按自定义 EPO 编码方案（Block Header 64bit → Static 156bit → BaseOrbit 417bit → DeltaOrbit×历元）解析 .bin。支持多系统（G/R/C/E/J），可解析 bundle (29)/(30)/(31).bin 等并输出 JSON。

**用法**：
```bash
cd navease/epo
python parse_epo_custom.py
```
（输入文件列表在脚本内配置。）

---

## 三、navease/user__test/

### 10. generate_app_credential.py

**用途**：生成 APP 模式（auth_method=0x02）的 credential。从数据库根据 app_key 取 app_secret，按协议生成 body+MAC 并做 Base64 URL-safe 编码。

**用法**：
```bash
cd navease/user__test
python generate_app_credential.py --app-key AKxxx --device-id device_12345
python generate_app_credential.py --app-key AKxxx --device-id device_12345 --nonce 1234567890
python generate_app_credential.py --app-key AKxxx --device-id device_12345 --use-32byte-device-id
python generate_app_credential.py --app-key AKxxx --device-id device_12345 --local-db
```

---

### 11. test_complete_app_creation.py

**用途**：测试完整创建 App 接口（一次性创建 Customer + 套餐 Tier + App + DeviceKey）。POST `/auth/admin/v1/apps`，配置与 new_test 一致（同一 RDS、同一 API 域名）。脚本内可修改 CUSTOMER/TIER/APP 配置。

**用法**：
```bash
cd navease/user__test
python test_complete_app_creation.py
```

---

### 12. test_flexible_app_creation.py

**用途**：灵活创建 App：支持使用已存在的 customerId/tierId、或全新创建 customer/tier、或混合模式。当前默认只运行模式 1（使用已存在的 my_customer_001 / MY_TIER_001）。

**用法**：
```bash
cd navease/user__test
python test_flexible_app_creation.py
```

---

### 13. test_update_tier.py

**用途**：测试修改套餐配置接口。GET 套餐详情、列出所有套餐、PUT 修改每日限额等（如 dailyLimitEpo、dailyLimitEph）。需配置 BASE_URL 和 TIER_ID。

**用法**：
```bash
cd navease/user__test
python test_update_tier.py
```
（脚本内 BASE_URL、TIER_ID 需按实际环境修改。）

---

## 四、navease/epo_验证/

### 14. xh_epo_engine_test.py

**用途**：EE → KSRTCM → EE 完整流程测试。输入为 EE 文件时先编码为 KSRTCM 再解码为 EE；输入为 .bin（KSRTCM/混合 RTCM）时仅执行解码为 EE。量化与 nav18_constants 从 config 读取。

**用法**：
```bash
cd navease/epo_验证
python xh_epo_engine_test.py -i path/to/EE.txt
python xh_epo_engine_test.py -i path/to/ksrtcm.bin
python xh_epo_engine_test.py -i path/to/EE.txt -o ./output
python xh_epo_engine_test.py -i path/to/file --quant-config xxx.json --cfg xxx.json
```

---

### 15. run_bundle36_to_xh_epo_output.py

**用途**：解析「组合 EPO+EPH」的 bundle (36).bin，仅做 EPO 部分：调用 xh_epo_engine_test 的解码步骤，将 4047 帧解码为 EE_decoded_*.txt，输出到指定目录（默认在 epo_验证 内）。

**用法**：
```bash
cd navease/epo_验证
python run_bundle36_to_xh_epo_output.py
python run_bundle36_to_xh_epo_output.py -i "path/to/bundle (36).bin"
python run_bundle36_to_xh_epo_output.py -i "data/bundle (36).bin" -o "data/xh_epo_test_output"
```
- 默认输入：`epo_验证/data/bundle (36).bin`  
- 默认输出：`epo_验证/data/xh_epo_test_output`

---

### 16. parse_bundle_epo_eph.py

**用途**：兼容解析同一条 bundle（EPO+EPH）。EPO：4047 KSRTCM → EE_decoded_*.txt，并自动转为 *_as_eph.eph；EPH：1019/1020/1042/1044 等 → rtcm_checker 解析 → .eph / .rtcm3。结果分别输出到 `<out_dir>/epo/` 与 `<out_dir>/eph/`。

**用法**：
```bash
cd navease/epo_验证
python parse_bundle_epo_eph.py
python parse_bundle_epo_eph.py -i "data/bundle (36).bin" -o "data/xh_epo_test_output"
```
- 默认输入：`epo_验证/data/bundle (36).bin`  
- 默认输出根目录：`epo_验证/data/xh_epo_test_output`（其下 epo/、eph/）

---

### 17. ee_decoded_to_eph.py

**用途**：将 EPO 解码结果（EE_decoded_*.txt，RINEX 3.04 星历）转为与 RTCM 解析相同的 .eph 格式（JSONL），便于与 EPH 的 .eph 使用同一套对比/查看逻辑。依赖 kst_rtcm 读 RINEX。

**用法**：
```bash
cd navease/epo_验证
python ee_decoded_to_eph.py -i "data/xh_epo_test_output/epo/EE_decoded_xxx.txt" -o "同目录/EE_decoded_as_eph.eph"
python ee_decoded_to_eph.py -i "epo/EE_decoded_xxx.txt"
```
- 不指定 `-o` 时，输出为同目录下 `*_as_eph.eph`。

---

### 18. test_beijing_gps_eph_epo.py

**用途**：测试北京位置的 GPS 系统，包括 EPH 和 EPO 两种数据类型。连接数据库与 Redis，生成凭证并请求 API，验证 EPH/EPO 下载与解析流程。

**用法**：
```bash
cd navease/epo_验证
python test_beijing_gps_eph_epo.py
```

---

### 19. core/ksrtcm_decoder.py（命令行入口）

**用途**：从 4047 KSRTCM 二进制文件解码为 EE.txt（RINEX 3.04）。可单独作为命令行工具使用。

**用法**：
```bash
cd navease/epo_验证
python -m core.ksrtcm_decoder -i path/to/epo_4047_xxx.bin -o decoded_EE.txt
python -m core.ksrtcm_decoder -i path/to/file.bin --quant-config xxx --cfg xxx.json --allow-crc-errors
```

---

## 五、navease/epo_验证/xh_epo/（子模块与测试）

以下为 xh_epo 子模块内带 `__main__` 的脚本，多用于编码/解码/对比测试，按需运行：

| 脚本 | 用途 | 用法示例 |
|------|------|----------|
| test_full_encode_decode.py | EE→bin→EE 完整编解码测试，并对比位置误差 | `python test_full_encode_decode.py -i EE.txt -o ./out` |
| eph_data_check.py | 对比 eph dump 与广播星历 (MN.rnx) | 见脚本内 argparse |
| compare_ee_files.py | 对比两个 EE 文件 | 见脚本内 __main__ |
| generate_epo_comparison.py | 生成 EPO 对比结果 | 见脚本内 __main__ |
| test_epo_decoder.py | EPO 解码器单测 | `python test_epo_decoder.py` |
| test_epo_encoder.py | EPO 编码器单测 | `python test_epo_encoder.py` |

---

## 六、依赖与配置概要

- **数据库**：多数脚本使用与 `new_test.py` 一致的 RDS 配置（见各脚本内 `DB_CONFIG`），用于读取 app_secret、auth_key 等。
- **API**：`API_BASE_URL = "http://api.navease.kisilicon.com/v1/credential"`（或脚本内等价配置）。
- **Python 包**：`pymysql`、`requests`、`hmac`、`hashlib`、`base64`、`struct` 等；EPO 解码链需要 `bitstruct`；对比/解析 RINEX 与 RTCM 需要项目根下的 **kst_rtcm** 及 **rtcm_checker**。
- **编码**：Windows 下若终端为 GBK，脚本中已避免使用 emoji，改用 `[OK]`/`[FAIL]` 等 ASCII 输出。

---

## 七、输出目录约定

| 目录/路径 | 含义 |
|-----------|------|
| navease/dl/ | API 测试正常下载的 .bin，解析后的 .eph、.rtcm3 |
| navease/range_dl/ | Range 分片下载的 .bin 及解析结果 |
| epo_验证/data/xh_epo_test_output/epo/ | EPO 解码 EE_decoded_*.txt、*_as_eph.eph |
| epo_验证/data/xh_epo_test_output/eph/ | EPH 解析得到的 .eph、.rtcm3 或统计 JSON |

以上为当前仓库内主要可执行脚本的用途与用法汇总；若脚本有新增或参数变更，请以脚本内 `--help` 或注释为准。
