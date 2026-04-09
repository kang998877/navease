#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
RTCM处理器
集成RTCM数据解析和处理功能
"""

import os
import sys
import struct
from pathlib import Path

# 添加 kst_rtcm 包目录
# 文件: d:\navease - 副本\kst_rtcm\kst_rtcm\navease\epo_验证\core\rtcm_processor.py
# kst_rtcm 包在: d:\navease - 副本\kst_rtcm\kst_rtcm\  (往上2级)
# 导入语句 from kst_rtcm.rtcm import rtcm 需要 parent.parent 在路径中
_kst_rtcm_path = Path(__file__).resolve().parent.parent
if str(_kst_rtcm_path) not in sys.path:
    sys.path.insert(0, str(_kst_rtcm_path))
import time
from pathlib import Path
from typing import List, Tuple, Optional, Dict, Any
try:
    from utils.logger import get_processing_logger, get_error_logger
except ImportError:
    # 独立运行时使用简单日志
    import logging
    def get_processing_logger():
        return logging.getLogger('processing')
    def get_error_logger():
        return logging.getLogger('error')

class RTCM3Message:
    """RTCM3消息类"""
    
    def __init__(self):
        self.preamble = 0xD3
        self.length = 0
        self.data = b''
        self.crc = 0
        self.valid = False
        self.message_type = None
        self.satellite_id = None
        self.timestamp = time.time()
    
    def parse(self, raw_data: bytes) -> bool:
        """解析RTCM3消息"""
        if len(raw_data) < 6:  # 最小长度检查
            return False
        
        # 检查前导码
        if raw_data[0] != self.preamble:
            return False
        
        # 解析长度
        self.length = ((raw_data[1] & 0x03) << 8) | raw_data[2]
        
        # 检查总长度
        total_length = self.length + 6  # 前导码(1) + 长度(2) + 数据 + CRC(3)
        if len(raw_data) < total_length:
            return False
        
        # 提取数据
        self.data = raw_data[3:3+self.length]
        
        # 提取CRC
        self.crc = struct.unpack('>I', b'\x00' + raw_data[3+self.length:3+self.length+3])[0]
        
        # 验证CRC (简化版本)
        self.valid = True
        
        # 解析消息类型和卫星ID
        self._parse_message_info()
        
        return True
    
    def _parse_message_info(self):
        """解析消息信息"""
        if not self.valid or len(self.data) < 2:
            return
        
        # RTCM3消息类型在数据的前12位
        self.message_type = struct.unpack('>H', self.data[:2])[0] >> 4
        
        # 卫星ID在消息的第13-18位
        self.satellite_id = (struct.unpack('>H', self.data[:2])[0] >> 2) & 0x3F
    
    def get_message_type(self) -> Optional[int]:
        """获取消息类型"""
        return self.message_type
    
    def get_satellite_id(self) -> Optional[int]:
        """获取卫星ID"""
        return self.satellite_id
    
    def is_ephemeris_message(self) -> bool:
        """检查是否为星历/星历相关消息（含各系统星历与电离层/对流层改正）。"""
        if self.message_type is None:
            return False
        # 星历/改正类型：GPS 1019 | GLONASS 1020 | 北斗 1042-1043 | QZSS 1044-1047 | 伽利略 1048-1049
        eph_types = [
            1019,           # GPS 星历
            1020,           # GLONASS 星历
            1042, 1043,     # 北斗 星历/电离层对流层
            1044, 1045, 1046, 1047,  # QZSS 星历/扩展/电离层/对流层
            1048, 1049,     # 伽利略 星历/电离层对流层
        ]
        return self.message_type in eph_types
    
    def get_system_type(self) -> str:
        """获取系统类型（与 config SUPPORTED_SYSTEMS 键名一致）。"""
        if self.message_type is None:
            return "Unknown"
        if self.message_type == 1019:
            return "GPS"
        if self.message_type == 1020:
            return "GLONASS"
        if self.message_type in (1042, 1043):
            return "BDS"
        if self.message_type in (1044, 1045, 1046, 1047):
            return "QZSS"
        if self.message_type in (1048, 1049):
            return "GALILEO"
        return "Other"
    
    def to_dict(self) -> Dict[str, Any]:
        """转换为字典格式"""
        return {
            'message_type': self.message_type,
            'satellite_id': self.satellite_id,
            'system_type': self.get_system_type(),
            'length': self.length,
            'valid': self.valid,
            'timestamp': self.timestamp,
            'is_ephemeris': self.is_ephemeris_message()
        }

class RTCM3Parser:
    """RTCM3解析器"""
    
    def __init__(self):
        self.messages = []
        self.buffer = b''
        self.logger = get_processing_logger()
        self.error_logger = get_error_logger()
        
        # 导入kst_rtcm的rtcm类
        try:
            from kst_rtcm.rtcm import rtcm
            self.rtcm_decoder = rtcm()
        except ImportError as e:
            self.error_logger.error(f"无法导入kst_rtcm.rtcm: {e}")
            self.rtcm_decoder = None
    
    def add_data(self, data: bytes) -> List[RTCM3Message]:
        """添加数据并解析消息（使用kst_rtcm的input_rtcm3）"""
        if self.rtcm_decoder is None:
            self.error_logger.error("RTCM解码器未初始化")
            return []
        
        messages = []
        
        # 遍历数据数组，逐个字节调用input_rtcm3
        for byte in data:
            try:
                # 调用input_rtcm3处理单个字节
                result = self.rtcm_decoder.input_rtcm3(byte)
                
                # 如果返回非0值，说明有消息解码成功
                if result > 0:
                    # 从decode_result中获取解码结果
                    decode_result = getattr(self.rtcm_decoder, 'decode_result', None)
                    
                    if decode_result:
                        # 创建RTCM3Message对象
                        message = self._create_message_from_decode_result(decode_result)
                        if message:
                            messages.append(message)
                            self.messages.append(message)
                            self.logger.debug(
                                f"解析RTCM消息: 类型={message.get_message_type()}, "
                                f"卫星={message.get_satellite_id()}, "
                                f"系统={message.get_system_type()}"
                            )
                            
            except Exception as e:
                self.error_logger.error(f"处理字节时出错: {e}")
                continue
        
        return messages
    
    def _create_message_from_decode_result(self, decode_result: dict) -> Optional[RTCM3Message]:
        """从decode_result创建RTCM3Message对象"""
        try:
            message = RTCM3Message()
            
            # 获取原始消息
            raw_msg = decode_result.get('raw_msg', b'')
            if not raw_msg:
                return None
            
            # 保存原始消息数据（供rtcm_direct_processor使用）
            message.raw_data = raw_msg
            
            # 解析消息（用于获取基本结构信息）
            if not message.parse(raw_msg):
                return None
            
            # 使用decode_result中的msgtype（更准确）
            msgtype = decode_result.get('msgtype')
            if msgtype:
                message.message_type = msgtype
            
            # 设置额外的解码结果信息
            message.msgtype = decode_result.get('msgtype')
            message.subtype = decode_result.get('subtype')
            message.obs = decode_result.get('obs')
            message.eph = decode_result.get('eph')
            message.geph = decode_result.get('geph')
            message.seph = decode_result.get('seph')
            
            # 如果有星历数据，更新卫星ID和时间戳
            eph = decode_result.get('eph')
            geph = decode_result.get('geph')
            seph = decode_result.get('seph')
            
            # 设置基于TOE的时间戳
            timestamp_set = False
            
            if eph and hasattr(eph, 'sat'):
                # 从星历数据中提取卫星ID
                try:
                    from kst_rtcm.gnss import sat2prn
                    sys, prn = sat2prn(eph.sat)
                    message.satellite_id = prn
                except:
                    pass
                
                # 从eph的toe提取时间戳
                if hasattr(eph, 'toe') and eph.toe is not None:
                    try:
                        # gtime_t 转换为 Unix 时间戳
                        # toe.time 是整数部分，toe.sec 是小数部分
                        message.timestamp = eph.toe.time + eph.toe.sec
                        timestamp_set = True
                    except:
                        pass
            
            elif geph and hasattr(geph, 'sat'):
                try:
                    from kst_rtcm.gnss import sat2prn
                    sys, prn = sat2prn(geph.sat)
                    message.satellite_id = prn
                except:
                    pass
                
                # 从geph的toe提取时间戳
                if hasattr(geph, 'toe') and geph.toe is not None:
                    try:
                        message.timestamp = geph.toe.time + geph.toe.sec
                        timestamp_set = True
                    except:
                        pass
            
            elif seph and hasattr(seph, 'sat'):
                try:
                    from kst_rtcm.gnss import sat2prn
                    sys, prn = sat2prn(seph.sat)
                    message.satellite_id = prn
                except:
                    pass
                
                # 从seph的t0提取时间戳
                if hasattr(seph, 't0') and seph.t0 is not None:
                    try:
                        message.timestamp = seph.t0.time + seph.t0.sec
                        timestamp_set = True
                    except:
                        pass
            
            # 如果没有设置时间戳，尝试从week+toes计算
            if not timestamp_set:
                if eph and hasattr(eph, 'week') and hasattr(eph, 'toes'):
                    try:
                        from kst_rtcm.gnss import gpst2time
                        toe_time = gpst2time(eph.week, eph.toes)
                        message.timestamp = toe_time.time + toe_time.sec
                        timestamp_set = True
                    except:
                        pass
                elif geph and hasattr(geph, 'week') and hasattr(geph, 'toes'):
                    try:
                        from kst_rtcm.gnss import gpst2time
                        toe_time = gpst2time(geph.week, geph.toes)
                        message.timestamp = toe_time.time + toe_time.sec
                        timestamp_set = True
                    except:
                        pass
            
            # 如果仍然没有设置时间戳，保持默认值（当前时间）
            # message.timestamp 已经在 __init__ 中设置为 time.time()
            
            return message
            
        except Exception as e:
            self.error_logger.error(f"创建消息对象失败: {e}")
            return None
    
    def get_ephemeris_messages(self) -> List[RTCM3Message]:
        """获取星历消息"""
        return [msg for msg in self.messages if msg.is_ephemeris_message()]
    
    def get_messages_by_system(self, system: str) -> List[RTCM3Message]:
        """按系统类型获取消息"""
        return [msg for msg in self.messages if msg.get_system_type() == system]
    
    def get_messages_by_type(self, message_type: int) -> List[RTCM3Message]:
        """按消息类型获取消息"""
        return [msg for msg in self.messages if msg.get_message_type() == message_type]
    
    def clear_messages(self):
        """清空消息列表"""
        self.messages.clear()
    
    def get_statistics(self) -> Dict[str, Any]:
        """获取解析统计信息"""
        total_messages = len(self.messages)
        ephemeris_messages = len(self.get_ephemeris_messages())
        
        system_stats = {}
        for msg in self.messages:
            system = msg.get_system_type()
            system_stats[system] = system_stats.get(system, 0) + 1
        
        # 从rtcm_decoder获取缓冲区大小
        buffer_size = 0
        if self.rtcm_decoder:
            buffer_size = getattr(self.rtcm_decoder, 'nbyte', 0)
        
        return {
            'total_messages': total_messages,
            'ephemeris_messages': ephemeris_messages,
            'system_statistics': system_stats,
            'buffer_size': buffer_size
        }

class RTCMProcessor:
    """RTCM处理器"""
    
    def __init__(self):
        self.parser = RTCM3Parser()
        self.logger = get_processing_logger()
        self.error_logger = get_error_logger()
    
    def process_file(self, file_path: str) -> Dict[str, Any]:
        """处理RTCM文件"""
        try:
            self.logger.info(f"开始处理RTCM文件: {file_path}")
            
            with open(file_path, 'rb') as f:
                data = f.read()
            
            # 解析RTCM数据
            messages = self.parser.add_data(data)
            
            # 获取统计信息
            stats = self.parser.get_statistics()
            
            self.logger.info(f"RTCM文件处理完成: {len(messages)} 个消息")
            self.logger.info(f"统计信息: {stats}")
            
            return {
                'file_path': file_path,
                'messages': messages,
                'statistics': stats,
                'success': True
            }
            
        except Exception as e:
            self.error_logger.error(f"处理RTCM文件失败: {e}")
            return {
                'file_path': file_path,
                'messages': [],
                'statistics': {},
                'success': False,
                'error': str(e)
            }
    
    def process_data(self, data: bytes) -> List[RTCM3Message]:
        """处理RTCM数据"""
        try:
            messages = self.parser.add_data(data)
            self.logger.debug(f"处理RTCM数据: {len(messages)} 个消息")
            return messages
        except Exception as e:
            self.error_logger.error(f"处理RTCM数据失败: {e}")
            return []
    
    def get_ephemeris_data(self) -> List[Dict[str, Any]]:
        """获取星历数据"""
        ephemeris_messages = self.parser.get_ephemeris_messages()
        return [msg.to_dict() for msg in ephemeris_messages]
    
    def export_messages(self, output_path: str, format: str = 'json') -> bool:
        """导出消息数据"""
        try:
            import json
            
            if format == 'json':
                data = {
                    'messages': [msg.to_dict() for msg in self.parser.messages],
                    'statistics': self.parser.get_statistics()
                }
                
                with open(output_path, 'w', encoding='utf-8') as f:
                    json.dump(data, f, indent=2, ensure_ascii=False)
                
                self.logger.info(f"消息数据已导出: {output_path}")
                return True
            else:
                self.error_logger.error(f"不支持的导出格式: {format}")
                return False
                
        except Exception as e:
            self.error_logger.error(f"导出消息数据失败: {e}")
            return False

def create_rtcm_processor():
    """创建RTCM处理器实例"""
    return RTCMProcessor()

def test_rtcm_processor():
    """测试RTCM处理器"""
    print("RTCM处理器测试")
    print("=" * 30)
    
    processor = create_rtcm_processor()
    
    # 测试数据
    test_data = b'\xd3\x00\x13\x3e\xd7\xd3\x02\x02\x98\x0e\xde\xef\x34\xb4\xbd\x62\xac\x09\x41\x98\xf7\xff\xbe\xa3\x10\xb6'
    
    # 处理数据
    messages = processor.process_data(test_data)
    
    print(f"解析结果: {len(messages)} 个消息")
    for i, msg in enumerate(messages):
        print(f"  消息 {i+1}: 类型={msg.get_message_type()}, 卫星={msg.get_satellite_id()}, 系统={msg.get_system_type()}")
    
    # 获取统计信息
    stats = processor.parser.get_statistics()
    print(f"统计信息: {stats}")
    
    return processor

if __name__ == "__main__":
    import argparse
    
    parser = argparse.ArgumentParser(description='RTCM3星历数据解析器')
    parser.add_argument('-i', '--input', type=str, help='输入文件路径')
    parser.add_argument('-o', '--output', type=str, default=None, help='输出文件路径(JSON格式，可选)')
    parser.add_argument('--eph-only', action='store_true', help='仅显示星历消息')
    parser.add_argument('--system', type=str, default=None, help='按系统筛选: GPS/BDS/GLONASS/GALILEO')
    
    args = parser.parse_args()
    
    if not args.input:
        print("请输入要解析的文件路径:")
        print("  用法: python rtcm_processor.py -i <文件路径>")
        print("  示例: python rtcm_processor.py -i D:\\data\\eph.bin")
        print("  选项:")
        print("    -o, --output <路径>   导出JSON结果到文件")
        print("    --eph-only           仅显示星历消息")
        print("    --system <系统>      按系统筛选 (GPS/BDS/GLONASS/GALILEO)")
        exit(1)
    
    input_path = Path(args.input)
    if not input_path.exists():
        print(f"错误: 文件不存在 - {args.input}")
        exit(1)
    
    print("=" * 60)
    print("RTCM3星历数据解析器")
    print("=" * 60)
    print(f"输入文件: {args.input}")
    
    processor = RTCMProcessor()
    result = processor.process_file(str(input_path))
    
    if not result['success']:
        print(f"\n解析失败: {result.get('error', '未知错误')}")
        exit(1)
    
    print("-" * 60)
    print(f"总消息数:    {result['statistics']['total_messages']}")
    print(f"星历消息数:  {result['statistics']['ephemeris_messages']}")
    print(f"缓冲区大小:  {result['statistics']['buffer_size']}")
    print("-" * 60)
    print("各系统消息统计:")
    for sys_name, count in result['statistics']['system_statistics'].items():
        print(f"  {sys_name:12} : {count:4} 条")
    print("=" * 60)
    
    messages = result['messages']
    
    # 按系统筛选
    if args.system:
        sys_upper = args.system.upper()
        messages = [m for m in messages if m.get_system_type().upper() == sys_upper]
        if messages:
            print(f"\n筛选 [{args.system.upper()}] 系统消息: {len(messages)} 条")
        else:
            print(f"\n没有找到 [{args.system.upper()}] 系统的消息")
    
    # 筛选星历消息
    if args.eph_only:
        messages = processor.parser.get_ephemeris_messages()
        print(f"\n星历消息列表: {len(messages)} 条")
    
    # 显示消息详情
    if messages:
        print("\n消息列表:")
        print("-" * 60)
        for i, msg in enumerate(messages, 1):
            eph_info = ""
            if msg.eph:
                eph_info = " [Eph星历]"
            elif msg.geph:
                eph_info = " [Geph星历]"
            elif msg.seph:
                eph_info = " [Seph星历]"
            
            print(f"  {i:3}. [{msg.get_system_type():8}] 类型={msg.get_message_type():4}, "
                  f"卫星={str(msg.satellite_id):3}{eph_info}")
        print("-" * 60)
    
    # 导出JSON
    if args.output:
        if processor.export_messages(args.output, format='json'):
            print(f"\n结果已导出: {args.output}")
    
    print("\n解析完成!")
