#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
RTCM3 星历数据独立解析工具
使用 kst_rtcm 库解析RTCM3二进制文件，提取完整星历数据

支持系统: GPS, GLONASS, BDS, Galileo, QZSS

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
# 路径设置
# ============================================================
_script_dir = Path(__file__).resolve().parent
# kst_rtcm 包在 _script_dir 的上级目录
# 脚本: d:\navease - 副本\kst_rtcm\kst_rtcm\navease\epo_验证\rtcm_eph_parser.py
# kst_rtcm: d:\navease - 副本\kst_rtcm\kst_rtcm\ (往上两级)
_kst_rtcm_path = _script_dir.parent.parent
if str(_kst_rtcm_path) not in sys.path:
    sys.path.insert(0, str(_kst_rtcm_path))


# ============================================================
# 消息类型常量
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
# 星历数据转字典
# ============================================================
def eph_to_dict(eph) -> Dict[str, Any]:
    """GPS/BDS/Galileo/QZSS星历转字典"""
    from kst_rtcm.gnss import sat2id
    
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
    from kst_rtcm.gnss import sat2id
    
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
# RTCM3 解析器（使用 kst_rtcm）
# ============================================================
class RTCM3Parser:
    """RTCM3解析器，使用kst_rtcm库"""
    
    def __init__(self):
        self.rtcm = None
        self._init_rtcm()
    
    def _init_rtcm(self):
        """初始化 kst_rtcm 解码器"""
        try:
            from kst_rtcm.rtcm import rtcm
            self.rtcm = rtcm()
            print("[OK] kst_rtcm RTCM解码器初始化成功")
        except ImportError as e:
            print(f"[错误] 无法导入 kst_rtcm.rtcm: {e}")
            print(f"[错误] 请确保 kst_rtcm 包在路径: {_script_dir}")
            self.rtcm = None
    
    def decode_data(self, data: bytes) -> List[Dict[str, Any]]:
        """解码字节数据，返回星历列表"""
        if self.rtcm is None:
            return []
        
        ephemerides = []
        
        # 逐字节输入
        for byte in data:
            self.rtcm.input_rtcm3(byte)
        
        # 从解码器获取结果
        if hasattr(self.rtcm, 'eph') and self.rtcm.eph:
            eph = self.rtcm.eph
            eph_dict = eph_to_dict(eph)
            eph_dict['system'] = SYSTEM_MAP.get(self.rtcm.msgtype, "Unknown")
            eph_dict['message_type'] = self.rtcm.msgtype
            eph_dict['message_name'] = EPH_MESSAGE_TYPES.get(self.rtcm.msgtype, "未知")
            eph_dict['crc_ok'] = True
            ephemerides.append(eph_dict)
            self.rtcm.eph = None  # 清空
        
        if hasattr(self.rtcm, 'geph') and self.rtcm.geph:
            geph = self.rtcm.geph
            geph_dict = geph_to_dict(geph)
            geph_dict['system'] = "GLONASS"
            geph_dict['message_type'] = 1020
            geph_dict['message_name'] = "GLONASS 星历"
            geph_dict['crc_ok'] = True
            ephemerides.append(geph_dict)
            self.rtcm.geph = None
        
        return ephemerides


# ============================================================
# RTCM 文件解析器
# ============================================================
class RTCMFileParser:
    """RTCM文件解析器"""
    
    def __init__(self):
        self.parser = RTCM3Parser()
        self.statistics = {
            'total_messages': 0,
            'ephemeris_messages': 0,
            'system_statistics': {},
        }
        self.all_ephemerides: List[Dict[str, Any]] = []
    
    def parse_file(self, file_path: str) -> Dict[str, Any]:
        """解析RTCM文件"""
        path = Path(file_path)
        if not path.exists():
            return {'success': False, 'error': f'文件不存在: {file_path}'}
        
        print(f"\n正在读取文件: {file_path}")
        
        try:
            data = path.read_bytes()
        except Exception as e:
            return {'success': False, 'error': f'读取文件失败: {e}'}
        
        print(f"文件大小: {len(data) / 1024:.2f} KB")
        
        if self.parser.rtcm is None:
            return {'success': False, 'error': 'RTCM解码器未初始化'}
        
        # 解析
        print("正在解析消息...")
        self._parse_data(data)
        
        return {
            'success': True,
            'file_path': str(path),
            'file_name': path.name,
            'file_size': len(data),
            'statistics': self.statistics,
            'ephemerides': self.all_ephemerides,
        }
    
    def _parse_data(self, data: bytes):
        """解析二进制数据"""
        if self.parser.rtcm is None:
            return
        
        # 状态变量
        sat_data: Dict[int, Dict] = {}  # 按卫星sat编号存储
        last_msg_type = None
        
        # 逐字节输入
        for byte in data:
            result = self.parser.rtcm.input_rtcm3(byte)
            self.statistics['total_messages'] += 1
            
            # result > 0 表示有消息解码
            if result > 0:
                msg_type = self.parser.rtcm.msgtype
                
                if msg_type in EPH_MESSAGE_TYPES:
                    self.statistics['ephemeris_messages'] += 1
                    
                    # 获取星历
                    if hasattr(self.parser.rtcm, 'eph') and self.parser.rtcm.eph:
                        eph = self.parser.rtcm.eph
                        eph_dict = eph_to_dict(eph)
                        eph_dict['system'] = SYSTEM_MAP.get(msg_type, "Unknown")
                        eph_dict['message_type'] = msg_type
                        eph_dict['message_name'] = EPH_MESSAGE_TYPES.get(msg_type, "未知")
                        eph_dict['crc_ok'] = True
                        
                        # 按卫星sat编号去重，保留最新的
                        sat_id = eph.sat
                        sat_data[sat_id] = eph_dict
                        
                        self.parser.rtcm.eph = None
                    
                    elif hasattr(self.parser.rtcm, 'geph') and self.parser.rtcm.geph:
                        geph = self.parser.rtcm.geph
                        geph_dict = geph_to_dict(geph)
                        geph_dict['system'] = "GLONASS"
                        geph_dict['message_type'] = 1020
                        geph_dict['message_name'] = "GLONASS 星历"
                        geph_dict['crc_ok'] = True
                        
                        sat_id = geph.sat
                        sat_data[sat_id] = geph_dict
                        
                        self.parser.rtcm.geph = None
        
        # 更新系统统计
        self._update_statistics(sat_data)
        
        # 保存去重后的星历
        self.all_ephemerides = list(sat_data.values())
    
    def _update_statistics(self, sat_data: Dict[int, Dict]):
        """更新统计信息"""
        for sat_id, eph_dict in sat_data.items():
            sys_name = eph_dict['system']
            if sys_name not in self.statistics['system_statistics']:
                self.statistics['system_statistics'][sys_name] = {
                    'satellites': set(),
                    'count': 0
                }
            self.statistics['system_statistics'][sys_name]['satellites'].add(
                eph_dict['satellite']
            )
            self.statistics['system_statistics'][sys_name]['count'] += 1
        
        # 转换集合为列表
        for sys_name in self.statistics['system_statistics']:
            stats = self.statistics['system_statistics'][sys_name]
            stats['satellite_count'] = len(stats['satellites'])
            stats['message_count'] = stats['count']
            stats['satellites'] = list(stats['satellites'])


# ============================================================
# 结果保存
# ============================================================
def save_results(result: Dict[str, Any], input_path: str):
    """保存结果到输入文件同路径"""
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
        f.write("统计信息\n")
        f.write("-" * 70 + "\n")
        f.write(f"总消息数:    {result['statistics']['total_messages']}\n")
        f.write(f"星历消息数:  {result['statistics']['ephemeris_messages']}\n")
        f.write("\n")
        f.write("各系统统计:\n")
        for sys_name, stats in result['statistics']['system_statistics'].items():
            f.write(f"  {sys_name:10} : {stats['satellite_count']:2} 颗卫星, "
                    f"{stats['message_count']:3} 条消息\n")
        
        f.write("\n")
        f.write("-" * 70 + "\n")
        f.write("星历详情\n")
        f.write("-" * 70 + "\n")
        
        for eph in result['ephemerides']:
            f.write(f"\n[{eph['system']}] {eph['satellite']} (类型 {eph['message_type']} - {eph['message_name']})\n")
            f.write(f"  CRC: {'OK' if eph.get('crc_ok', True) else 'ERROR'}\n")
            
            if eph['system'] == 'GLONASS':
                f.write(f"  频率号: {eph.get('frq', 'N/A')}\n")
                f.write(f"  位置: X={eph.get('pos_x', 0):.4f}, Y={eph.get('pos_y', 0):.4f}, Z={eph.get('pos_z', 0):.4f} km\n")
                f.write(f"  速度: Vx={eph.get('vel_x', 0):.6f}, Vy={eph.get('vel_y', 0):.6f}, Vz={eph.get('vel_z', 0):.6f} km/s\n")
            else:
                f.write(f"  半长轴 A: {eph.get('A', 0):.10f} km\n")
                f.write(f"  偏心率 e: {eph.get('e', 0):.15f}\n")
                f.write(f"  轨道倾角 i0: {eph.get('i0', 0):.10f} rad\n")
                f.write(f"  升交点赤经 omega0: {eph.get('omega0', 0):.10f} rad\n")
                f.write(f"  近地点角距 omega: {eph.get('omg', 0):.10f} rad\n")
                f.write(f"  平近点角 M0: {eph.get('M0', 0):.10f} rad\n")
                f.write(f"  toe: {eph.get('toe', eph.get('toes', 'N/A'))}\n")
                if 'toc' in eph:
                    f.write(f"  toc: {eph.get('toc')}\n")
                if 'af0' in eph:
                    f.write(f"  时钟参数: af0={eph.get('af0'):.12e}, af1={eph.get('af1'):.12e}, af2={eph.get('af2'):.12e}\n")
            
            f.write("\n")
        
        f.write("=" * 70 + "\n")
    
    print(f"[保存] 文本报告: {txt_path}")


# ============================================================
# 主函数
# ============================================================
def main():
    import argparse
    
    parser = argparse.ArgumentParser(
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
    
    parser.add_argument('input', nargs='?', help='输入RTCM文件路径')
    parser.add_argument('-i', '--input', dest='input_file', help='输入RTCM文件路径')
    parser.add_argument('--system', help='按系统筛选: GPS/BDS/GLONASS/GALILEO/QZSS')
    parser.add_argument('--no-save', action='store_true', help='不保存结果文件')
    
    args = parser.parse_args()
    
    # 获取输入文件路径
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
        print("选项:")
        print("  --system <系统>   按系统筛选 (GPS/BDS/GLONASS/GALILEO/QZSS)")
        print("  --no-save         不保存结果文件")
        print()
        print("支持系统: GPS, GLONASS, BDS, Galileo, QZSS")
        print()
        print("示例:")
        print('  python rtcm_eph_parser.py "D:\\data\\eph.bin"')
        exit(1)
    
    input_path = Path(input_path)
    if not input_path.exists():
        print(f"\n[错误] 文件不存在: {input_path}")
        exit(1)
    
    # 解析文件
    print("=" * 60)
    print("RTCM3 星历数据独立解析工具")
    print("=" * 60)
    
    parser_obj = RTCMFileParser()
    result = parser_obj.parse_file(str(input_path))
    
    if not result['success']:
        print(f"\n[错误] {result['error']}")
        exit(1)
    
    # 显示统计
    print()
    print("-" * 60)
    print("解析结果统计")
    print("-" * 60)
    print(f"  总消息数:    {result['statistics']['total_messages']}")
    print(f"  星历消息:    {result['statistics']['ephemeris_messages']}")
    print()
    print("  各系统统计:")
    for sys_name, stats in result['statistics']['system_statistics'].items():
        print(f"    {sys_name:10} : {stats['satellite_count']:2} 颗卫星, "
              f"{stats['message_count']:3} 条消息")
    print("-" * 60)
    
    ephemerides = result['ephemerides']
    
    # 按系统筛选
    if args.system:
        sys_filter = args.system.upper()
        ephemerides = [e for e in ephemerides if e['system'] == sys_filter]
        if ephemerides:
            print(f"\n[筛选] {sys_filter} 系统: {len(ephemerides)} 条星历")
        else:
            print(f"\n[筛选] 没有找到 {sys_filter} 系统的星历")
    
    # 显示星历列表
    if ephemerides:
        print("=" * 60)
        print("星历列表")
        print("=" * 60)
        
        for i, eph in enumerate(ephemerides, 1):
            crc_str = "OK" if eph.get('crc_ok', True) else "ERR"
            print(f"  {i:3}. [{eph['system']:8}] {eph['satellite']:6} "
                  f"类型={eph['message_type']:4} ({eph['message_name']:20}) "
                  f"CRC={crc_str}")
        
        print("=" * 60)
        print(f"共 {len(ephemerides)} 条星历")
        
        # 详细参数
        print()
        print("详细参数预览:")
        print("-" * 60)
        for eph in ephemerides[:5]:
            print(f"\n[{eph['system']}] {eph['satellite']}:")
            if eph['system'] == 'GLONASS':
                print(f"  频率号={eph.get('frq', 'N/A')}")
                print(f"  位置=({eph.get('pos_x', 0):.4f}, {eph.get('pos_y', 0):.4f}, {eph.get('pos_z', 0):.4f}) km")
            else:
                print(f"  A={eph.get('A', 0):.6f} km, e={eph.get('e', 0):.10f}")
                print(f"  i0={eph.get('i0', 0):.10f} rad")
        if len(ephemerides) > 5:
            print(f"\n  ... 还有 {len(ephemerides) - 5} 条星历")
        print("-" * 60)
    else:
        print("\n没有找到星历消息")
    
    # 保存结果
    if not args.no_save:
        print()
        save_results(result, str(input_path))
    
    print("\n解析完成!")


if __name__ == "__main__":
    main()
