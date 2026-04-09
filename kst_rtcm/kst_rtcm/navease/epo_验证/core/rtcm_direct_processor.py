# -*- coding: utf-8 -*-
"""
RTCM直接处理器 - 处理RTCM文件并输出与NtripProcessorEPO兼容的格式
"""
import os
import sys
import struct
from datetime import datetime
from pathlib import Path
from collections import defaultdict
from utils.logger import get_processing_logger, get_error_logger

class RTCMDirectProcessor:
    """RTCM直接处理器"""
    
    def __init__(self, supported_systems, rtcm_config):
        self.supported_systems = supported_systems
        self.rtcm_config = rtcm_config
        self.logger = get_processing_logger()
        self.error_logger = get_error_logger()
        
        # 时间间隔控制（与NtripProcessorEPO保持一致）
        self.interval = rtcm_config.get('interval', 14400)  # 4小时
        self.max_eph = rtcm_config.get('max_eph', 42)       # 最大星历数量
        
        # 系统映射（与NtripProcessorEPO保持一致）
        self.system_mapping = rtcm_config.get('system_mapping', {
            'GPS': 2,
            'BDS': 1,
            'GLONASS': 3,
            'GALILEO': 4
        })
        
        # 反向映射
        self.system_id_to_name = {v: k for k, v in self.system_mapping.items()}
        
        # PRN过滤规则配置
        # 格式: {'系统名': {'exclude': [(start, end), ...], 'include': [(start, end), ...]}}
        # exclude: 排除的PRN范围（闭区间）
        # include: 包含的PRN范围（如果指定，则只包含这些范围）
        self.prn_filters = rtcm_config.get('prn_filters', {})

    
    def process_rtcm_file(self, file_path):
        """处理RTCM文件，输出与NtripProcessorEPO兼容的格式"""
        try:
            self.logger.info(f"开始处理RTCM文件: {file_path}")
            
            # 1. 读取RTCM文件
            with open(file_path, 'rb') as f:
                rtcm_data = f.read()
            
            self.logger.info(f"RTCM文件大小: {len(rtcm_data)} 字节")
            
            # 2. 解析RTCM消息
            messages = self._parse_rtcm_data(rtcm_data)
            if not messages:
                raise Exception("未解析到有效的RTCM消息")
            
            self.logger.info(f"解析到 {len(messages)} 条RTCM消息")
            
            # 3. 过滤和分组消息
            filtered_messages = self._filter_and_group_messages(messages)
            if not filtered_messages:
                raise Exception("过滤后无有效消息")
            
            # 4. 应用时间间隔过滤（与NtripProcessorEPO一致）
            time_filtered_messages = self._apply_time_filtering(filtered_messages)
            
            # 5. 转换为NtripProcessorEPO兼容格式
            processed_data = self._convert_to_epo_format(time_filtered_messages, rtcm_data)
            
            self.logger.info("RTCM文件处理完成")
            return processed_data
            
        except Exception as e:
            self.error_logger.error(f"处理RTCM文件失败: {e}")
            raise
    
    def _parse_rtcm_data(self, rtcm_data):
        """解析RTCM数据"""
        try:
            # 使用现有的RTCM处理器
            from .rtcm_processor import RTCMProcessor
            rtcm_processor = RTCMProcessor()
            messages = rtcm_processor.process_data(rtcm_data)
            
            return messages
            
        except Exception as e:
            self.error_logger.error(f"解析RTCM数据失败: {e}")
            return []
    
    def _is_prn_allowed(self, system_type, prn):
        """
        检查PRN是否允许通过过滤
        
        Args:
            system_type: 系统类型（如 'BDS', 'GPS'）
            prn: 卫星PRN编号
            
        Returns:
            bool: True表示允许，False表示被过滤
        """
        # 如果没有配置过滤规则，则允许所有PRN
        if system_type not in self.prn_filters:
            return True
        
        filter_config = self.prn_filters[system_type]
        
        # 如果指定了include范围，则只允许范围内的PRN
        if 'include' in filter_config and filter_config['include']:
            for start, end in filter_config['include']:
                if start <= prn <= end:
                    # 在include范围内，继续检查exclude
                    break
            else:
                # 不在任何include范围内，拒绝
                return False
        
        # 检查exclude范围
        if 'exclude' in filter_config and filter_config['exclude']:
            for start, end in filter_config['exclude']:
                if start <= prn <= end:
                    # 在exclude范围内，拒绝
                    return False
        
        return True
    
    def _filter_and_group_messages(self, messages):
        """过滤和分组RTCM消息"""
        filtered = defaultdict(lambda: defaultdict(list))
        prn_filtered_count = defaultdict(int)  # 统计被过滤的PRN数量
        
        for msg in messages:
            try:
                system_type = msg.get_system_type()
                
                # 过滤支持的系统
                if not self.supported_systems.get(system_type, False):
                    continue
                
                # 只处理星历消息
                if not msg.is_ephemeris_message():
                    continue
                
                sat_id = msg.get_satellite_id()
                if sat_id is None:
                    continue
                
                # PRN过滤
                if not self._is_prn_allowed(system_type, sat_id):
                    prn_filtered_count[system_type] += 1
                    self.logger.debug(f"过滤 {system_type} PRN {sat_id} (PRN过滤规则)")
                    continue
                
                # 提取时间信息（如果可用）
                msg_time = getattr(msg, 'timestamp', datetime.now().timestamp())
                
                filtered[system_type][sat_id].append({
                    'message': msg,
                    'time': msg_time,
                    'raw_data': getattr(msg, 'raw_data', b'')
                })
                
            except Exception as e:
                self.logger.warning(f"处理消息时出错: {e}")
                continue
        
        # 输出过滤统计信息
        self.logger.info(f"过滤后的系统: {list(filtered.keys())}")
        for system, satellites in filtered.items():
            self.logger.info(f"  {system}: {len(satellites)} 颗卫星")
            if prn_filtered_count.get(system, 0) > 0:
                self.logger.info(f"  {system}: {prn_filtered_count[system]} 颗卫星被PRN过滤规则过滤")
        
        return filtered
    
    def _apply_time_filtering(self, filtered_messages):
        """应用时间间隔过滤（模拟NtripProcessorEPO的逻辑）"""
        time_filtered = defaultdict(lambda: defaultdict(list))
        
        for system, satellites in filtered_messages.items():
            for sat_id, messages in satellites.items():
                # 按时间排序
                sorted_messages = sorted(messages, key=lambda x: x['time'])
                
                last_time = None
                filtered_count = 0
                
                for msg_info in sorted_messages:
                    current_time = msg_info['time']
                    
                    # 第一条消息或时间间隔足够大
                    if last_time is None or (current_time - last_time) >= self.interval:
                        time_filtered[system][sat_id].append(msg_info)
                        last_time = current_time
                        filtered_count += 1
                        
                        # 限制每颗卫星的消息数量
                        if filtered_count >= self.max_eph:
                            break
                    else:
                        self.logger.debug(f"卫星 {system}-{sat_id}: {current_time - last_time} 秒，跳过")
                
                if filtered_count > 0:
                    self.logger.debug(f"卫星 {system}-{sat_id}: {filtered_count}/{len(messages)} 条消息通过时间过滤")
        
        return time_filtered
    
    def _convert_to_epo_format(self, filtered_messages, original_data):
        """转换为与NtripProcessorEPO兼容的格式"""
        processed_data = {
            'timestamp': datetime.now(),
            'data_source': 'RTCM',
            'original_data': original_data,
            'systems': {},
            'satellite_files': {},
            'index_data': []
        }
        
        for system, satellites in filtered_messages.items():
            system_id = self.system_mapping.get(system, 0)
            
            processed_data['systems'][system] = {
                'system': system,
                'system_id': system_id,
                'satellite_count': len(satellites),
                'satellites': {}
            }
            
            for sat_id, messages in satellites.items():
                # 合并该卫星的所有RTCM消息数据
                combined_data = b''
                for msg_info in messages:
                    if msg_info['raw_data']:
                        combined_data += msg_info['raw_data']
                
                processed_data['systems'][system]['satellites'][sat_id] = {
                    'sat_id': sat_id,
                    'message_count': len(messages),
                    'data_size': len(combined_data),
                    'raw_data': combined_data
                }
                
                # 生成文件名（与NtripProcessorEPO格式一致）
                filename = f"Y{system_id}_S{sat_id}.bin"
                processed_data['satellite_files'][filename] = combined_data
                
                # 添加到索引数据
                processed_data['index_data'].append({
                    'sys': system_id,
                    'prn': sat_id,
                    'filename': filename,
                    'size': len(combined_data)
                })
        
        self.logger.info(f"转换完成: {len(processed_data['satellite_files'])} 个卫星文件")
        return processed_data
    
    def get_statistics(self, processed_data):
        """获取处理统计信息"""
        stats = {
            'total_systems': len(processed_data['systems']),
            'total_satellites': len(processed_data['satellite_files']),
            'total_data_size': len(processed_data['original_data']),
            'systems': {}
        }
        
        for system, system_data in processed_data['systems'].items():
            stats['systems'][system] = {
                'satellite_count': system_data['satellite_count'],
                'total_messages': sum(sat['message_count'] for sat in system_data['satellites'].values()),
                'total_size': sum(sat['data_size'] for sat in system_data['satellites'].values())
            }
        
        return stats
