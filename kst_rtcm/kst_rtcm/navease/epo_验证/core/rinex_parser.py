# -*- coding: utf-8 -*-
"""
RINEX文件解析器
"""
import os
import re
from datetime import datetime, timedelta
from pathlib import Path
from utils.logger import get_processing_logger, get_error_logger

class RinexParser:
    """RINEX文件解析器"""
    
    def __init__(self, supported_systems):
        self.supported_systems = supported_systems
        self.logger = get_processing_logger()
        self.error_logger = get_error_logger()
        
        # 系统映射
        self.system_map = {
            'G': 'GPS',
            'R': 'GLONASS', 
            'E': 'GALILEO',
            'C': 'BDS',
            'J': 'QZSS',
            'I': 'IRNSS',
            'S': 'SBAS'
        }
    
    def parse_file(self, file_path):
        """解析RINEX文件"""
        try:
            self.logger.info(f"开始解析RINEX文件: {file_path}")
            
            if not os.path.exists(file_path):
                raise FileNotFoundError(f"文件不存在: {file_path}")
            
            # 检测文件类型
            file_type = self._detect_file_type(file_path)
            self.logger.info(f"检测到文件类型: {file_type}")
            
            if file_type == 'navigation':
                return self._parse_navigation_file(file_path)
            elif file_type == 'observation':
                return self._parse_observation_file(file_path)
            else:
                raise ValueError(f"不支持的文件类型: {file_type}")
                
        except Exception as e:
            self.error_logger.error(f"解析RINEX文件失败: {e}")
            raise
    
    def _detect_file_type(self, file_path):
        """检测文件类型"""
        try:
            with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                first_line = f.readline().strip()
                
            # 检查文件头标识
            if 'RINEX VERSION / TYPE' in first_line:
                if 'N' in first_line:
                    return 'navigation'
                elif 'O' in first_line:
                    return 'observation'
            
            # 根据文件扩展名判断
            ext = Path(file_path).suffix.lower()
            if ext in ['.n', '.nav']:
                return 'navigation'
            elif ext in ['.o', '.obs']:
                return 'observation'
            
            return 'unknown'
            
        except Exception as e:
            self.logger.warning(f"检测文件类型失败: {e}")
            return 'unknown'
    
    def _parse_navigation_file(self, file_path):
        """解析导航文件（星历数据）"""
        try:
            navigation_data = {
                'header': {},
                'satellites': {},
                'systems': set()
            }
            
            with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                lines = f.readlines()
            
            # 解析文件头
            header_end = self._parse_header(lines, navigation_data)
            
            # 解析卫星数据
            self._parse_satellite_data(lines[header_end:], navigation_data)
            
            self.logger.info(f"解析完成: {len(navigation_data['satellites'])} 颗卫星")
            return navigation_data
            
        except Exception as e:
            self.error_logger.error(f"解析导航文件失败: {e}")
            raise
    
    def _parse_header(self, lines, navigation_data):
        """解析文件头"""
        header_end = 0
        
        for i, line in enumerate(lines):
            if 'END OF HEADER' in line:
                header_end = i + 1
                break
            
            # 解析版本信息
            if 'RINEX VERSION / TYPE' in line:
                parts = line.split()
                navigation_data['header']['version'] = float(parts[0])
                navigation_data['header']['type'] = parts[1]
            
            # 解析程序信息
            elif 'PGM / RUN BY / DATE' in line:
                navigation_data['header']['program'] = line[:20].strip()
                navigation_data['header']['run_by'] = line[20:40].strip()
                navigation_data['header']['date'] = line[40:60].strip()
            
            # 解析注释
            elif 'COMMENT' in line:
                if 'comments' not in navigation_data['header']:
                    navigation_data['header']['comments'] = []
                navigation_data['header']['comments'].append(line[:60].strip())
        
        return header_end
    
    def _parse_satellite_data(self, lines, navigation_data):
        """解析卫星数据"""
        i = 0
        while i < len(lines):
            line = lines[i].strip()
            if not line:
                i += 1
                continue
            
            # 解析卫星标识
            if len(line) >= 3 and line[0] in self.system_map:
                system = self.system_map[line[0]]
                
                # 检查是否支持该系统
                if not self.supported_systems.get(system, False):
                    i += 1
                    continue
                
                # 解析PRN号
                try:
                    prn = int(line[1:3])
                    sat_id = f"{line[0]}{prn:02d}"
                    
                    # 解析星历数据
                    ephemeris = self._parse_ephemeris_data(lines[i:i+8])
                    if ephemeris:
                        if system not in navigation_data['satellites']:
                            navigation_data['satellites'][system] = {}
                        
                        navigation_data['satellites'][system][sat_id] = ephemeris
                        navigation_data['systems'].add(system)
                        
                        self.logger.debug(f"解析卫星数据: {sat_id}")
                    
                    i += 8  # 跳过8行星历数据
                except (ValueError, IndexError) as e:
                    self.logger.warning(f"解析卫星标识失败: {line} - {e}")
                    i += 1
            else:
                i += 1
    
    def _parse_ephemeris_data(self, lines):
        """解析星历数据"""
        try:
            if len(lines) < 8:
                return None
            
            ephemeris = {}
            
            # 第一行：卫星标识和时间
            line1 = lines[0].strip()
            if len(line1) < 68:
                return None
            
            # 解析时间
            year = int(line1[4:8])
            month = int(line1[9:11])
            day = int(line1[12:14])
            hour = int(line1[15:17])
            minute = int(line1[18:20])
            second = int(line1[21:23])
            
            ephemeris['time'] = datetime(year, month, day, hour, minute, second)
            
            # 解析轨道参数
            ephemeris['sv_clock_bias'] = float(line1[23:42])
            ephemeris['sv_clock_drift'] = float(line1[42:61])
            ephemeris['sv_clock_drift_rate'] = float(line1[61:80])
            
            # 第二行：轨道参数1
            line2 = lines[1].strip()
            if len(line2) >= 80:
                ephemeris['iode'] = float(line2[3:22])
                ephemeris['crs'] = float(line2[22:41])
                ephemeris['delta_n'] = float(line2[41:60])
                ephemeris['m0'] = float(line2[60:79])
            
            # 第三行：轨道参数2
            line3 = lines[2].strip()
            if len(line3) >= 80:
                ephemeris['cuc'] = float(line3[3:22])
                ephemeris['e'] = float(line3[22:41])
                ephemeris['cus'] = float(line3[41:60])
                ephemeris['sqrt_a'] = float(line3[60:79])
            
            # 第四行：轨道参数3
            line4 = lines[3].strip()
            if len(line4) >= 80:
                ephemeris['toe'] = float(line4[3:22])
                ephemeris['cic'] = float(line4[22:41])
                ephemeris['omega0'] = float(line4[41:60])
                ephemeris['cis'] = float(line4[60:79])
            
            # 第五行：轨道参数4
            line5 = lines[4].strip()
            if len(line5) >= 80:
                ephemeris['i0'] = float(line5[3:22])
                ephemeris['crc'] = float(line5[22:41])
                ephemeris['omega'] = float(line5[41:60])
                ephemeris['omega_dot'] = float(line5[60:79])
            
            # 第六行：轨道参数5
            line6 = lines[5].strip()
            if len(line6) >= 80:
                ephemeris['idot'] = float(line6[3:22])
                ephemeris['codes_on_l2'] = float(line6[22:41])
                ephemeris['week_no'] = float(line6[41:60])
                ephemeris['l2_p_flag'] = float(line6[60:79])
            
            # 第七行：轨道参数6
            line7 = lines[6].strip()
            if len(line7) >= 80:
                ephemeris['sv_accuracy'] = float(line7[3:22])
                ephemeris['sv_health'] = float(line7[22:41])
                ephemeris['tgd'] = float(line7[41:60])
                ephemeris['iodc'] = float(line7[60:79])
            
            # 第八行：轨道参数7
            line8 = lines[7].strip()
            if len(line8) >= 80:
                ephemeris['transmission_time'] = float(line8[3:22])
                ephemeris['fit_interval'] = float(line8[22:41])
            
            return ephemeris
            
        except (ValueError, IndexError) as e:
            self.logger.warning(f"解析星历数据失败: {e}")
            return None
    
    def _parse_observation_file(self, file_path):
        """解析观测文件"""
        # TODO: 实现观测文件解析
        self.logger.warning("观测文件解析功能待实现")
        return None
