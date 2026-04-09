"""
RTCM 星历解析工具
================
解析 RTCM 二进制文件，输出 .eph (星历) 和 .rtcm3 (标准 RTCM3) 文件

使用方法:
    python rtcm_parser_tool.py input.bin
    python rtcm_parser_tool.py input.bin -o output_dir/
    python rtcm_parser_tool.py input.bin --eph output.eph --rtcm3 output.rtcm3
"""

import os
import sys
import argparse
import json
from datetime import datetime

# 设置正确的 Python 模块路径
# 目录结构: rtcm_parser_pack/rtcm_parser_tool.py
#           rtcm_parser_pack/kst_rtcm/rtcm_checker.py
# 注意事项: rtcm_checker.py 内部使用 "from kst_rtcm.xxx import yyy"
TOOL_DIR = os.path.dirname(os.path.abspath(__file__))                    # rtcm_parser_pack/
PACKAGE_DIR = os.path.join(TOOL_DIR, "kst_rtcm")                          # rtcm_parser_pack/kst_rtcm/
if TOOL_DIR not in sys.path:
    sys.path.insert(0, TOOL_DIR)                                          # 让 "from kst_rtcm.xxx" 能工作

from kst_rtcm.rtcm_checker import RTCM3Parser


def parse_rtcm_file(input_path, eph_file=None, rtcm3_file=None, output_dir=None, debug=False):
    """
    解析 RTCM 二进制文件
    
    Args:
        input_path: 输入的 .bin 文件路径
        eph_file: 星历输出文件路径（可选）
        rtcm3_file: RTCM3 输出文件路径（可选）
        output_dir: 输出目录（可选，默认与输入文件同目录）
        debug: 是否输出调试信息
    
    Returns:
        dict: 解析结果，包含 eph_data 列表和统计信息
    """
    if not os.path.isfile(input_path):
        raise FileNotFoundError(f"文件不存在: {input_path}")
    
    # 确定输入基本信息
    input_dir = os.path.dirname(input_path)
    base_name = os.path.splitext(os.path.basename(input_path))[0]
    
    # 确定输出路径
    if output_dir:
        os.makedirs(output_dir, exist_ok=True)
    else:
        output_dir = input_dir
    
    if eph_file is None:
        eph_file = os.path.join(output_dir, f"{base_name}.eph")
    if rtcm3_file is None:
        rtcm3_file = os.path.join(output_dir, f"{base_name}.rtcm3")
    
    # 创建解析器
    parser = RTCM3Parser()
    parser.debug = debug
    parser.set_eph_file(eph_file)
    parser.set_rtcm3_file(rtcm3_file)
    
    # 解析
    print(f"[INFO] 正在解析: {input_path}")
    parser.parse_file(input_path)
    
    # 收集统计信息
    result = {
        "input_file": input_path,
        "eph_file": eph_file,
        "rtcm3_file": rtcm3_file,
        "eph_data": parser.eph_data,
        "total_count": len(parser.eph_data),
        "file_size": os.path.getsize(input_path),
        "system_counts": {},
        "satellite_list": {}
    }
    
    # 统计各系统
    for eph in parser.eph_data:
        sys_name = eph.get('sys', 'Unknown')
        prn = eph.get('prn', '')
        result["system_counts"][sys_name] = result["system_counts"].get(sys_name, 0) + 1
        if sys_name not in result["satellite_list"]:
            result["satellite_list"][sys_name] = []
        if prn not in result["satellite_list"][sys_name]:
            result["satellite_list"][sys_name].append(prn)
    
    return result


def print_result(result):
    """打印解析结果"""
    print("\n" + "=" * 60)
    print("解析完成!")
    print("=" * 60)
    
    print(f"\n输出文件:")
    print(f"  星历文件: {result['eph_file']}")
    print(f"  RTCM3文件: {result['rtcm3_file']}")
    
    print(f"\n文件信息:")
    print(f"  输入大小: {result['file_size']:,} 字节 ({result['file_size']/1024:.2f} KB)")
    print(f"  星历条数: {result['total_count']} 条")
    
    print(f"\n各系统卫星统计:")
    for sys_name, count in sorted(result['system_counts'].items()):
        sats = result['satellite_list'][sys_name]
        print(f"  {sys_name}: {count} 条 ({len(sats)} 颗卫星)")
        print(f"    卫星号: {', '.join(sorted(sats))}")


def main():
    parser_arg = argparse.ArgumentParser(
        description="RTCM 星历解析工具 - 解析 RTCM 二进制文件，输出 .eph 和 .rtcm3",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python rtcm_parser_tool.py input.bin
  python rtcm_parser_tool.py input.bin -o output_dir/
  python rtcm_parser_tool.py input.bin --eph my.eph --rtcm3 my.rtcm3
  python rtcm_parser_tool.py input.bin --debug
        """
    )
    
    parser_arg.add_argument("input", help="输入的 RTCM 二进制文件路径 (.bin)")
    parser_arg.add_argument("-o", "--output-dir", help="输出目录（默认与输入文件同目录）")
    parser_arg.add_argument("--eph", help="星历输出文件路径")
    parser_arg.add_argument("--rtcm3", help="RTCM3 输出文件路径")
    parser_arg.add_argument("--debug", action="store_true", help="显示调试信息")
    parser_arg.add_argument("--json", help="将解析结果保存为 JSON 文件")
    
    args = parser_arg.parse_args()
    
    try:
        result = parse_rtcm_file(
            args.input,
            eph_file=args.eph,
            rtcm3_file=args.rtcm3,
            output_dir=args.output_dir,
            debug=args.debug
        )
        
        print_result(result)
        
        # 可选：保存 JSON 结果
        if args.json:
            json_output = {
                "input_file": result["input_file"],
                "eph_file": result["eph_file"],
                "rtcm3_file": result["rtcm3_file"],
                "file_size": result["file_size"],
                "total_count": result["total_count"],
                "system_counts": result["system_counts"],
                "satellite_list": result["satellite_list"],
                "eph_data": result["eph_data"]
            }
            with open(args.json, 'w', encoding='utf-8') as f:
                json.dump(json_output, f, ensure_ascii=False, indent=2)
            print(f"\n[INFO] JSON 结果已保存到: {args.json}")
        
        return 0
        
    except FileNotFoundError as e:
        print(f"[ERROR] {e}")
        return 1
    except Exception as e:
        print(f"[ERROR] 解析失败: {e}")
        if args.debug:
            import traceback
            traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
