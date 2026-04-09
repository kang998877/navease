RTCM 星历解析工具
================

将整个 rtcm_parser_pack 文件夹拷贝到目标机器即可使用。

## 文件结构

```
rtcm_parser_pack/
├── kst_rtcm/               # 核心解析库
│   ├── __init__.py
│   ├── rtcm_checker.py
│   ├── rtcm.py
│   ├── rtcm3.py
│   ├── rtcm3e.py
│   ├── gnss.py
│   └── cssrlib.py
├── rtcm_parser_tool.py      # 解析工具
└── requirements.txt        # 依赖清单
```

## 安装依赖

```bash
pip install -r requirements.txt
```

## 使用方法

```bash
cd rtcm_parser_pack

# 基本用法
python rtcm_parser_tool.py input.bin

# 指定输出目录
python rtcm_parser_tool.py input.bin -o output_dir/

# 指定输出文件名
python rtcm_parser_tool.py input.bin --eph my.eph --rtcm3 my.rtcm3

# 显示调试信息
python rtcm_parser_tool.py input.bin --debug

# 导出 JSON 结果
python rtcm_parser_tool.py input.bin --json result.json
```

## 输出文件

| 文件类型 | 说明 |
|---------|------|
| `.eph` | JSONL 格式星历参数（每行一条） |
| `.rtcm3` | 标准 RTCM3 二进制消息 |
| `.json` | 完整解析结果（含统计信息，可选） |
