#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
RTCM3 星历数据独立解析工具

使用方法:
    python rtcm_eph_parser.py "D:\data\eph.bin"
    python rtcm_eph_parser.py -i "D:\data\eph.bin" --system GPS
"""

import os
import sys
import json
from pathlib import Path
from typing import List, Dict, Any, Optional
from datetime import datetime

# ============================================================
# 自动设置包路径
# ============================================================
_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR / "libs") not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR / "libs"))

from libs.rtcm import rtcm, RTCM3_PREAMBULE
from libs.gnss import sat2id, sat2prn

# ============================================================
# 星历消息类型常量
# ============================================================
EPH_MESSAGE_TYPES = {
    1019: "GPS 星历",
    1020: "GLONASS 星历",
    1042: "BDS 星历",
    1043: "SBAS 星历",
    1044: "QZSS 星历",
    1045: "Galileo 星历 (F/NAV)",
    1046: "Galileo 星历 (I/NAV)",
}

SYSTEM_MAP = {
    1019: "GPS",
    1020: "GLONASS",
    1042: "BDS",
    1043: "SBAS",
    1044: "QZSS",
    1045: "GALILEO",
    1046: "GALILEO",
}


# ============================================================
# 星历数据转换函数
# ============================================================
def eph_to_dict(eph) -> Dict[str, Any]:
    """GPS/BDS/Galileo/QZSS星历转字典"""
    result = {
        'satellite': sat2id(eph.sat) if hasattr(eph, 'sat') else None,
        'sat': getattr(eph, 'sat', None),
        'week': getattr(eph, 'week', None),
        'toe': getattr(eph, 'toe', None),
        'toc': getattr(eph, 'toc', None),
        'iode': getattr(eph, 'iode', None),
        'iodc': getattr(eph, 'iodc', None),
        'svh': getattr(eph, 'svh', None),
        'sva': getattr(eph, 'sva', None),
        'code': getattr(eph, 'code', None),
        'flag': getattr(eph, 'flag', None),
        'A': getattr(eph, 'A', None),
        'e': getattr(eph, 'e', None),
        'i0': getattr(eph, 'i0', None),
        'omega0': getattr(eph, 'OMG0', None),
        'OMG0': getattr(eph, 'OMG0', None),
        'omg': getattr(eph, 'omg', None),
        'M0': getattr(eph, 'M0', None),
        'delta_n': getattr(eph, 'dn', None),
        'OMG_dot': getattr(eph, 'OMGd', None),
        'i_dot': getattr(eph, 'idot', None),
        'crc': getattr(eph, 'crc', None),
        'crs': getattr(eph, 'crs', None),
        'cuc': getattr(eph, 'cuc', None),
        'cus': getattr(eph, 'cus', None),
        'cic': getattr(eph, 'cic', None),
        'cis': getattr(eph, 'cis', None),
        'tgd': getattr(eph, 'tgd', None),
        'tgd2': getattr(eph, 'tgd2', None),
        'f0': getattr(eph, 'f0', None),
        'f1': getattr(eph, 'f1', None),
        'f2': getattr(eph, 'f2', None),
    }
    
    # Galileo 特有字段
    if hasattr(eph, 'week_ajust'):
        result['week_ajust'] = eph.week_ajust
    if hasattr(eph, 'tocs'):
        result['tocs'] = eph.tocs
    if hasattr(eph, 'toes'):
        result['toes'] = eph.toes
    if hasattr(eph, 'af0'):
        result['af0'] = eph.af0
        result['af1'] = eph.af1
        result['af2'] = eph.af2
    
    # BDS 特有字段
    if hasattr(eph, 'aode'):
        result['aode'] = eph.aode
    if hasattr(eph, 'aodc'):
        result['aodc'] = eph.aodc
    
    return result


def geph_to_dict(geph) -> Dict[str, Any]:
    """GLONASS星历转字典"""
    pos = getattr(geph, 'pos', [0, 0, 0])
    vel = getattr(geph, 'vel', [0, 0, 0])
    acc = getattr(geph, 'acc', [0, 0, 0])
    
    return {
        'satellite': sat2id(geph.sat) if hasattr(geph, 'sat') else None,
        'sat': getattr(geph, 'sat', None),
        'frq': getattr(geph, 'frq', None),
        'svh': getattr(geph, 'svh', None),
        'sva': getattr(geph, 'sva', None),
        'iode': getattr(geph, 'iode', None),
        'age': getattr(geph, 'age', None),
        'toe': getattr(geph, 'toe', None),
        'pos_x': pos[0] if len(pos) > 0 else None,
        'pos_y': pos[1] if len(pos) > 1 else None,
        'pos_z': pos[2] if len(pos) > 2 else None,
        'vel_x': vel[0] if len(vel) > 0 else None,
        'vel_y': vel[1] if len(vel) > 1 else None,
        'vel_z': vel[2] if len(vel) > 2 else None,
        'acc_x': acc[0] if len(acc) > 0 else None,
        'acc_y': acc[1] if len(acc) > 1 else None,
        'acc_z': acc[2] if len(acc) > 2 else None,
        'taun': getattr(geph, 'taun', None),
        'gamn': getattr(geph, 'gamn', None),
    }


# ============================================================
# RTCM3 解析器
# ============================================================
class RTCEParser:
    """RTCM3星历解析器"""

    def __init__(self, ignore_crc=True):
        self.rtcm = rtcm()
        self.ignore_crc = ignore_crc

    def parse_data(self, data: bytes) -> List[Dict[str, Any]]:
        """解析字节数据，返回星历列表"""
        sat_data: Dict[int, Dict] = {}
        offset = 0
        
        while offset < len(data):
            # 检查前导码
            if data[offset] == RTCM3_PREAMBULE and offset + 3 < len(data):
                msg_len = ((data[offset + 1] << 8) | data[offset + 2]) & 0x3FF
                total_len = 1 + 2 + msg_len + 3
                
                if offset + total_len <= len(data):
                    # 提取消息数据（跳过前导码）
                    msg = data[offset + 1:offset + 1 + msg_len]
                    
                    try:
                        # 解码消息
                        i, obs, eph, geph, seph = self.rtcm.decode(bytes(msg))
                        self.rtcm.eph = eph
                        self.rtcm.geph = geph
                        self.rtcm.seph = seph
                        
                        # 处理 GPS/BDS/GAL/QZS 星历
                        if eph:
                            msg_type = self.rtcm.msgtype
                            if msg_type in EPH_MESSAGE_TYPES:
                                eph_dict = eph_to_dict(eph)
                                eph_dict['system'] = SYSTEM_MAP.get(msg_type, "Unknown")
                                eph_dict['message_type'] = msg_type
                                eph_dict['message_name'] = EPH_MESSAGE_TYPES.get(msg_type, "未知")
                                eph_dict['crc_ok'] = not self.ignore_crc
                                
                                sat_id = eph.sat
                                if sat_id not in sat_data:
                                    sat_data[sat_id] = eph_dict
                        
                        # 处理 GLONASS 星历
                        if geph:
                            geph_dict = geph_to_dict(geph)
                            geph_dict['system'] = "GLONASS"
                            geph_dict['message_type'] = 1020
                            geph_dict['message_name'] = "GLONASS 星历"
                            geph_dict['crc_ok'] = not self.ignore_crc
                            
                            sat_id = geph.sat
                            if sat_id not in sat_data:
                                sat_data[sat_id] = geph_dict
                        
                    except Exception as e:
                        pass
                    
                    offset += total_len
                else:
                    offset += 1
            else:
                offset += 1
        
        return list(sat_data.values())

    def parse_file(self, file_path: str) -> Dict[str, Any]:
        """解析RTCM文件"""
        path = Path(file_path)
        if not path.exists():
            return {'success': False, 'error': f'文件不存在: {file_path}'}
        
        data = path.read_bytes()
        
        # 解析
        ephemerides = self.parse_data(data)
        
        # 统计
        stats = {
            'total_messages': len(data),
            'ephemeris_messages': len(ephemerides),
            'system_statistics': {},
        }
        
        for eph in ephemerides:
            sys_name = eph['system']
            if sys_name not in stats['system_statistics']:
                stats['system_statistics'][sys_name] = {
                    'satellites': [],
                    'count': 0
                }
            stats['system_statistics'][sys_name]['satellites'].append(eph['satellite'])
            stats['system_statistics'][sys_name]['count'] += 1
        
        for sys_name in stats['system_statistics']:
            stats['system_statistics'][sys_name]['satellite_count'] = len(
                set(stats['system_statistics'][sys_name]['satellites'])
            )
        
        return {
            'success': True,
            'file_path': str(path),
            'file_name': path.name,
            'file_size': len(data),
            'statistics': stats,
            'ephemerides': ephemerides,
        }


# ============================================================
# 主函数
# ============================================================
def main():
    import argparse
    
    parser_obj = argparse.ArgumentParser(
        description='RTCM3 星历数据独立解析工具',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
支持的消息类型:
  1019 - GPS 星历
  1020 - GLONASS 星历
  1042 - BDS 星历
  1044 - QZSS 星历
  1045 - Galileo 星历 (F/NAV)
  1046 - Galileo 星历 (I/NAV)

示例:
  python rtcm_eph_parser.py "D:\\data\\eph.bin"
  python rtcm_eph_parser.py -i "D:\\data\\eph.bin" --system GPS
        """
    )
    
    parser_obj.add_argument('input', nargs='?', help='输入RTCM文件路径')
    parser_obj.add_argument('-i', '--input', dest='input_file', help='输入RTCM文件路径')
    parser_obj.add_argument('--system', help='按系统筛选: GPS/BDS/GLONASS/GALILEO/QZSS')
    parser_obj.add_argument('--no-save', action='store_true', help='不保存结果文件')
    
    args = parser_obj.parse_args()
    
    input_path = args.input or args.input_file
    
    if not input_path:
        print("=" * 60)
        print("RTCM3 星历数据独立解析工具")
        print("=" * 60)
        print()
        print("使用方法:")
        print("  python rtcm_eph_parser.py <文件路径>")
        print("  python rtcm_eph_parser.py -i <文件路径>")
        print()
        print("支持系统: GPS, GLONASS, BDS, Galileo, QZSS")
        exit(1)
    
    input_path = Path(input_path)
    if not input_path.exists():
        print(f"\n[错误] 文件不存在: {input_path}")
        exit(1)
    
    # 解析文件
    print("=" * 60)
    print("RTCM3 星历数据独立解析工具")
    print("=" * 60)
    
    parser_obj_ = RTCEParser()
    result = parser_obj_.parse_file(str(input_path))
    
    if not result['success']:
        print(f"\n[错误] {result['error']}")
        exit(1)
    
    # 显示统计
    print()
    print("-" * 60)
    print("解析结果统计")
    print("-" * 60)
    print(f"  文件大小:    {result['file_size'] / 1024:.2f} KB")
    print(f"  星历消息:    {result['statistics']['ephemeris_messages']}")
    print()
    print("  各系统统计:")
    for sys_name, stats in result['statistics']['system_statistics'].items():
        print(f"    {sys_name:10} : {stats.get('satellite_count', 0):2} 颗卫星")
    print("-" * 60)
    
    ephemerides = result['ephemerides']
    
    # 按系统筛选
    if args.system:
        sys_filter = args.system.upper()
        ephemerides = [e for e in ephemerides if e['system'] == sys_filter]
        if ephemerides:
            print(f"\n[筛选] {sys_filter} 系统: {len(ephemerides)} 条星历")
    
    # 显示星历列表
    if ephemerides:
        print()
        print("=" * 60)
        print("星历列表")
        print("=" * 60)
        
        for i, eph in enumerate(ephemerides, 1):
            print(f"  {i:3}. [{eph['system']:8}] {eph['satellite']:6} "
                  f"({eph.get('message_name', '未知')})")
        
        print("=" * 60)
        print(f"共 {len(ephemerides)} 条星历")
    else:
        print("\n没有找到星历消息")
    
    # 保存结果
    if not args.no_save:
        _save_results(result, str(input_path))
    
    print("\n解析完成!")


def _save_results(result, input_path: str):
    """保存结果"""
    path = Path(input_path)
    base_name = path.stem
    
    # JSON输出
    json_path = path.parent / f"{base_name}_ephemeris.json"
    with open(json_path, 'w', encoding='utf-8') as f:
        json.dump(result, f, indent=2, ensure_ascii=False, default=str)
    print(f"[保存] JSON结果: {json_path}")
    
    # 文本报告
    txt_path = path.parent / f"{base_name}_ephemeris_report.txt"
    with open(txt_path, 'w', encoding='utf-8') as f:
        f.write("=" * 70 + "\n")
        f.write("RTCM3 星历解析报告\n")
        f.write("=" * 70 + "\n")
        f.write(f"文件: {result['file_path']}\n")
        f.write(f"大小: {result['file_size'] / 1024:.2f} KB\n")
        f.write(f"解析时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.write("\n")
        
        f.write("-" * 70 + "\n")
        f.write("星历详情\n")
        f.write("-" * 70 + "\n")
        
        for eph in result['ephemerides']:
            f.write(f"\n[{eph['system']}] {eph['satellite']}\n")
            if eph['system'] == 'GLONASS':
                f.write(f"  频率号: {eph.get('frq', 'N/A')}\n")
            else:
                f.write(f"  半长轴 A: {eph.get('A', 0):.6f} km\n")
                f.write(f"  偏心率 e: {eph.get('e', 0):.15f}\n")
        
        f.write("=" * 70 + "\n")
    
    print(f"[保存] 文本报告: {txt_path}")


if __name__ == "__main__":
    main()