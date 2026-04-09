import os
import binascii
import datetime
import argparse
import sys
import time
import mmap
import cProfile
import pstats
import io
import json
import bitstruct as bs



from kst_rtcm.rtcm import rtcm
from kst_rtcm.gnss import sat2id, time2str, utc2gpst, timeadd, epoch2time, eph_to_json, GTimetJSONEncoder

# ---------------------------------------------------------------------------
# EPO / EPH 解析约定（均为 RTCM3）：
#   - EPO：固定 msg 4047（12bit ID）。解析语句：
#       msg_id = ((data[3]<<4)|(data[4]>>4)) & 0xFFF
#       if msg_id == 4047: ks_dbg_type=data[4]&0x0F; ks_dbg_id=data[5]&0xFF
#       msg_id = 40470000 + ks_dbg_type*100 + ks_dbg_id   # 如 40471003
#     当前仅识别并统计 4047，未对 4047 载荷做星历解码，故不会产出 .eph。
#   - EPH：msg 1019(GPS)/1042(BDS)/1020(GLO)/1044(QZS)/1045,1046(GAL) 等，
#     在 eph_msg_types 中则调用 decode_rtcm3 -> eph_data -> 写出 .eph / .rtcm3。
# ---------------------------------------------------------------------------

def clean_filename(filename):
    """
    清理文件名，自动移除前后的引号和空格
    
    Args:
        filename (str): 原始文件名
        
    Returns:
        str: 清理后的文件名
    """
    if not filename or not isinstance(filename, str):
        return filename
    
    # 移除前后空格
    cleaned = filename.strip()
    
    # 移除前后的引号（单引号或双引号）
    if len(cleaned) >= 2:
        if (cleaned.startswith('"') and cleaned.endswith('"')) or \
           (cleaned.startswith("'") and cleaned.endswith("'")):
            cleaned = cleaned[1:-1]
    
    # 再次移除可能的空格
    cleaned = cleaned.strip()
    
    return cleaned

class RTCM3Parser:
    def __init__(self):
        # RTCM3 消息头长度（字节）
        self.HEADER_LENGTH = 3
        self.CRC_LENGTH = 3
        self.PREAMBLE = 0xD3
        self.debug = False
        # 添加警告文件路径
        self.warning_file_path = None
        self.warning_messages = []
        
        # 星历相关属性
        self.eph_file_path = None
        self.eph_data = []  # 存储解析的星历数据
        self.rtcm3_file_path = None  # 重新编码的RTCM3文件路径
        self.rtcm3_data = []  # 存储重新编码的RTCM3数据
        self.reference_time = None  # 参考时间，用于RTCM解析
        self.leap_seconds = 18  # GPS-UTC时间差（秒），默认18秒
        
        # 星历消息类型映射（EPH 使用；EPO 固定为 msg 4047，见 parse_rtcm_message 中 4047 分支）
        self.eph_msg_types = {
            1019: 'GPS',    # GPS星历
            1020: 'GLO',    # GLONASS星历
            1042: 'BDS',    # BDS星历
            63: 'BDS',      # BDS星历（备用）
            1044: 'QZS',    # QZSS星历
            1045: 'GAL',    # Galileo F/NAV星历
            1046: 'GAL',    # Galileo I/NAV星历
            1041: 'IRN',    # IRNSS星历
            1043: 'SBS',    # SBAS星历
        }
        # EPO 固定为 RTCM msg 4047（12bit ID）；当前仅识别并扩展 ID，未做 4047 载荷星历解码
        self.epo_msg_id = 4047
        
    def set_warning_file(self, file_path):
        """设置警告文件路径"""
        self.warning_file_path = file_path
        self.warning_messages = []
    
    def set_eph_file(self, file_path):
        """设置星历文件路径"""
        self.eph_file_path = file_path
        self.eph_data = []

    def set_rtcm3_file(self, file_path):
        """设置重新编码的RTCM3文件路径"""
        self.rtcm3_file_path = file_path
        self.rtcm3_data = []
    
    def set_reference_time(self, time_str):
        """设置参考时间，格式: 'YYYY-MM-DD HH:MM:SS'"""
        try:
            dt = datetime.datetime.strptime(time_str, '%Y%m%d')
            # 转换为GPS时间
            epoch = [dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second]
            self.reference_time = utc2gpst(epoch2time(epoch))
            if self.debug:
                print(f"设置参考时间: {time_str} -> GPST: {time2str(self.reference_time)}")
        except Exception as e:
            print(f"解析参考时间失败: {e}")
            # 使用当前时间作为默认值
            now = datetime.datetime.utcnow()
            epoch = [now.year, now.month, now.day, now.hour, now.minute, now.second]
            self.reference_time = utc2gpst(epoch2time(epoch))
    
    def add_warning(self, message):
        """添加警告消息"""
        self.warning_messages.append(message)
    
    def save_warnings(self):
        """保存警告消息到文件"""
        if self.warning_file_path and self.warning_messages:
            try:
                with open(self.warning_file_path, 'w', encoding='utf-8') as f:
                    for msg in self.warning_messages:
                        f.write(msg + '\n')
                print(f"警告信息已保存到: {self.warning_file_path}")
            except Exception as e:
                print(f"保存警告文件失败: {e}")
        
    def parse_rtcm_message(self, data):
        """解析单个 RTCM3 消息。EPO 固定为 msg 4047，EPH 为 1019/1042 等。"""
        try:
            total_length = len(data)
            # ----- 消息 ID：RTCM3 第 4～5 字节的前 12 位 -----
            # data[0]=0xD3(前导), data[1:2]=长度, data[3:4]=保留(4bit)+消息ID(12bit)
            msg_id = ((data[3] << 4) | (data[4] >> 4)) & 0xFFF

            # ----- EPO 专用：msg 4047，扩展为 4047xxxx（便于统计区分子类型） -----
            # 4047 时 data[4] 低 4 位 = ks_dbg_type, data[5] = ks_dbg_id
            if self.epo_msg_id == int(msg_id):  # 4047
                ks_dbg_type = data[4] & 0x0F
                ks_dbg_id = data[5] & 0xFF
                msg_id = msg_id * 10000 + ks_dbg_type * 100 + ks_dbg_id  # 如 40471003

            # ----- CRC：最后 3 字节为 CRC-24Q，前面为 crc_data -----
            crc_data = data[:total_length-3]
            calculated_crc = self.calculate_crc_optimized(crc_data)
            
            # 提取接收到的CRC（最后3字节）
            received_crc = (data[total_length-3] << 16) | (data[total_length-2] << 8) | data[total_length-1]
            
            # 验证CRC
            if calculated_crc != received_crc:
                if self.debug:
                    print(f"CRC校验失败: 消息ID={msg_id}, 计算值={calculated_crc:06X}, 接收值={received_crc:06X}")
                    # 打印错误数据的十六进制
                    hex_data = ' '.join([f'{b:02X}' for b in data[:total_length]])
                    print(f"错误数据(前20字节): {hex_data}")
                
                # 返回CRC错误信息
                return None,  {
                    'msg_id': msg_id,
                    'calculated_crc': calculated_crc,
                    'received_crc': received_crc,
                    'data_length': total_length,
                    'error_type': 'CRC_ERROR'
                }
            else:
                # EPH：仅 1019/1042 等在 eph_msg_types 中才解码并写入 .eph；EPO(4047) 不在此列，仅统计不解码
                if msg_id in self.eph_msg_types:
                    eph = self.decode_rtcm3(data)
                    if eph:
                        if self.debug:
                            sys_name = self.eph_msg_types[msg_id]
                            print(f"成功解析{sys_name}星历消息: ID={msg_id}, 长度={total_length}")

                        # 重新编码星历数据为RTCM3格式并保存
                        self._encode_and_store_eph(eph, msg_id)
                
            if self.debug:
                print(f"成功解析RTCM消息: ID={msg_id}, 长度={total_length}, CRC={calculated_crc:06X}")
                
            return msg_id, None
            
        except Exception as e:
            print(f"解析RTCM消息时出错: {str(e)}")
            return None, None
        
    def decode_rtcm3(self, data):
        """解析RTCM3消息，专门处理星历消息"""
        try:
            # 提取消息ID
            msg_id = ((data[3] << 4) | (data[4] >> 4)) & 0xFFF
            
            # 检查是否为星历消息
            if msg_id not in self.eph_msg_types:
                return None
            
            # 创建RTCM解析器实例
            rtcm_parser = rtcm()
            
            # 设置参考时间
            if self.reference_time:
                rtcm_parser.set_reference_date(self.reference_time)
            else:
                # 使用当前时间作为默认值
                now = datetime.datetime.now(datetime.timezone.utc)
                epoch = [now.year, now.month, now.day, now.hour, now.minute, now.second]
                rtcm_parser.set_reference_date(utc2gpst(epoch2time(epoch)))
            
            # 解析RTCM消息
            i, obs, eph, geph, seph = rtcm_parser.decode(data)
            
            if eph is not None or geph is not None or seph is not None:
                # 转换星历数据为JSON格式
                tmp_eph = eph if eph is not None else (geph if geph is not None else (seph if seph is not None else None))
                eph_json = eph_to_json(tmp_eph)
                if eph_json:
                    self.eph_data.append(eph_json)
                    if self.debug:
                        sys_name = self.eph_msg_types[msg_id]
                        prn = sat2id(tmp_eph.sat) if hasattr(tmp_eph, 'sat') else 'Unknown'
                        print(f"解析到{sys_name}星历: PRN={prn}")                
                return tmp_eph
            elif obs is not None:
                # 转换观测数据为JSON格式
                print(f"解析到观测MSG,暂未实现解析功能。")
                return obs
            else:
                if self.debug:
                    print(f"解析到未知消息类型: {msg_id}")
            return None
            
        except Exception as e:
            if self.debug:
                print(f"解析星历消息失败: {e}")
            return None
    
    
    
    def gpst_to_utc_str(self, gpst_time):
        """将GPST时间转换为UTC时间字符串"""
        try:
            # GPST转UTC需要减去闰秒
            utc_time = timeadd(gpst_time, -self.leap_seconds)
            return time2str(utc_time)
        except:
            return None
    
    def save_ephemeris(self):
        """保存星历数据到文件"""
        if not self.eph_file_path or not self.eph_data:
            return
        
        try:
            with open(self.eph_file_path, 'w', encoding='utf-8') as f:
                # 写入文件头注释
                f.write(f"# RTCM星历数据解析结果\n")
                f.write(f"# 解析时间: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                f.write(f"# 总计星历数量: {len(self.eph_data)}\n")
                f.write(f"# 格式: JSONL (每行一个JSON对象)\n")
                f.write(f"# ========================================\n")
                f.write(f"# 字段说明 (GPS/BDS/GAL/QZS 通用):\n")
                f.write(f"#   sys      - 系统标识: G=GPS, C=BDS, E=Galileo, J=QZSS, R=GLONASS\n")
                f.write(f"#   prn      - 卫星号, 如 G01 E02 C06 J01\n")
                f.write(f"#   toe_utc  - 星历参考时刻 (UTC)\n")
                f.write(f"#   week     - GPS周 (无 1024 卷绕)\n")
                f.write(f"#   toes     - 星历参考时刻 (周内秒)\n")
                f.write(f"#   tocs     - 钟差参考时刻 (周内秒)\n")
                f.write(f"#   iode     - 星历数据龄期 (与导航电文匹配用)\n")
                f.write(f"#   iodc     - 钟差数据龄期 (GPS/QZS有, GAL为null)\n")
                f.write(f"#   af0,af1,af2 - 钟差多项式系数 (s, s/s, s/s^2)\n")
                f.write(f"#   e        - 轨道偏心率\n")
                f.write(f"#   sqrtA,A  - 长半轴平方根(m^0.5)、长半轴(m)\n")
                f.write(f"#   i0       - 参考时刻轨道倾角(rad)\n")
                f.write(f"#   OMG0     - 参考时刻升交点赤经(rad)\n")
                f.write(f"#   omg      - 近点角(rad)\n")
                f.write(f"#   M0       - 参考时刻平近点角(rad)\n")
                f.write(f"#   OMGd     - 升交点赤经变化率(rad/s)\n")
                f.write(f"#   idot     - 轨道倾角变化率(rad/s)\n")
                f.write(f"#   crs,crc  - 轨道半径谐波改正(m)\n")
                f.write(f"#   cus,cuc  - 纬度幅角谐波改正(rad)\n")
                f.write(f"#   cis,cic  - 倾角谐波改正(rad)\n")
                f.write(f"#   deln     - 平均角速度改正(rad/s)\n")
                f.write(f"#   tgd      - 群时延(秒), GPS L1/L2 或 单频等效\n")
                f.write(f"#   svh      - 卫星健康状态 (0=健康)\n")
                f.write(f"#   fit      - 拟合区间 (GPS: 0=4h 1=6h)\n")
                f.write(f"# BDS 独有: tgd_b - B3 频点群时延(s)\n")
                f.write(f"# GAL 独有: dvs   - 数据/信号健康\n")
                f.write(f"# GLONASS(R): pos,vel,acc=位置/速度/加速度(m), frq=频道号, taun,gamn=钟差参数, age=星历龄期\n")
                f.write(f"# ========================================\n")
                
                # 写入每个星历数据
                for eph_json in self.eph_data:
                    # 格式化JSON输出，确保对齐，使用自定义编码器处理gtime_t对象
                    json_str = json.dumps(eph_json, ensure_ascii=False, separators=(',', ':'), cls=GTimetJSONEncoder)
                    f.write(json_str + '\n')
            
            print(f"星历数据已保存到: {self.eph_file_path}")
            print(f"共保存 {len(self.eph_data)} 条星历记录")
            
            # 统计各系统星历数量
            sys_count = {}
            for eph in self.eph_data:
                sys_name = eph.get('sys', 'Unknown')
                sys_count[sys_name] = sys_count.get(sys_name, 0) + 1
            
            print("各系统星历统计:")
            for sys_name, count in sorted(sys_count.items()):
                print(f"  {sys_name}: {count} 条")
                
        except Exception as e:
            print(f"保存星历文件失败: {e}")

    def _encode_and_store_eph(self, eph, msg_id):
        """重新编码星历数据为RTCM3格式并存储"""
        try:
            # 创建RTCM编码器
            rtcm_encoder = rtcm()

            # 根据消息类型确定编码方式
            sys_name = self.eph_msg_types[msg_id]

            if sys_name == 'GLO':
                # GLONASS星历使用geph编码
                encoded_data = rtcm_encoder.encode(geph=eph)
            else:
                # GPS, BDS, GAL, QZS星历使用eph编码
                encoded_data = rtcm_encoder.encode(eph=eph)

            if encoded_data:
                self.rtcm3_data.append(encoded_data)
                if self.debug:
                    prn = sat2id(eph.sat) if hasattr(eph, 'sat') else 'Unknown'
                    print(f"成功编码{sys_name}星历: PRN={prn}, 长度={len(encoded_data)}字节")

        except Exception as e:
            if self.debug:
                print(f"编码星历数据失败: {e}")

    def save_rtcm3_data(self):
        """保存重新编码的RTCM3数据到文件"""
        if not self.rtcm3_file_path or not self.rtcm3_data:
            return

        try:
            with open(self.rtcm3_file_path, 'wb') as f:
                # 写入所有编码后的RTCM3数据
                for rtcm_data in self.rtcm3_data:
                    f.write(rtcm_data)

            print(f"重新编码的RTCM3数据已保存到: {self.rtcm3_file_path}")
            print(f"共保存 {len(self.rtcm3_data)} 条RTCM3消息")

            # 计算总大小
            total_size = sum(len(data) for data in self.rtcm3_data)
            print(f"总大小: {total_size} 字节 ({total_size/1024:.2f} KB)")

        except Exception as e:
            print(f"保存RTCM3文件失败: {e}")
    
    # 预计算CRC表
    CRC_TABLE = [0] * 256
    for i in range(256):
        crc = i << 16
        for _ in range(8):
            crc = (crc << 1) ^ (0x1864CFB if crc & 0x800000 else 0)
            crc &= 0xFFFFFF
        CRC_TABLE[i] = crc

    def calculate_crc(self, data):
        """计算RTCM3消息的CRC-24Q"""
        crc = 0
        for byte in data:
            crc ^= (byte << 16)
            for _ in range(8):
                if crc & 0x800000:
                    crc = (crc << 1) ^ 0x1864CFB
                else:
                    crc = crc << 1
                crc &= 0xFFFFFF
        return crc
        
    def calculate_crc_optimized(self, data):
        """使用查表法优化CRC计算"""
        crc = 0
        for byte in data:
            crc = ((crc << 8) ^ self.CRC_TABLE[(crc >> 16) ^ byte]) & 0xFFFFFF
        return crc
        
    def find_rtcm_messages(self, data, start_offset=0, total_file_size=None):
        """在数据中查找所有RTCM消息"""
        messages = []
        crc_errors = []
        ignored_incomplete = []  # 新增：记录被忽略的不完整数据
        i = 0
        data_size = len(data)
        find_rtcm_msg = False
        
        # 如果没有提供总文件大小，使用数据大小
        if total_file_size is None:
            total_file_size = start_offset + data_size
        
        # 确认D3前导码
        if data[i] == self.PREAMBLE:
            absolute_position = start_offset
            if self.debug:
                print(f"在位置0x{absolute_position:X}找到D3前导码")
            
            # 尝试解析消息
            remaining_data = data
            msg_id, error_info = self.parse_rtcm_message(remaining_data)
            
            if msg_id is not None:
                # 成功解析到有效RTCM消息
                messages = {
                    'position': absolute_position,
                    'msg_id': msg_id,
                    'length': data_size
                }
                find_rtcm_msg = True
            elif error_info is not None: 
                crc_errors = error_info
                # 打印异常数据段
                abnormal_data_length = error_info.get('data_length', 16)
                abnormal_data = remaining_data[:abnormal_data_length]
                hex_str = ' '.join(f'{b:02X}' for b in abnormal_data)
                warning_msg = f"发现假D3或CRC错误，位置0x{absolute_position:X}: {hex_str}"
                if error_info.get('msg_id') is not None:
                    warning_msg += f"\n  消息ID: {error_info['msg_id']}, 长度: {error_info.get('data_length', 'unknown')}"
                    warning_msg += f"\n  计算CRC: {error_info.get('calculated_crc', 0x000000):06X}, 接收CRC: {error_info.get('received_crc', 0x000000):06X}"
                
                # 保存警告信息而不是直接打印
                self.add_warning(warning_msg)
                 
        return find_rtcm_msg, messages, crc_errors, ignored_incomplete
        
    def parse_file(self, file_path, chunk_size=1024*1024):
        """解析文件中的RTCM消息 - 支持分次读取和进度显示"""
        if not os.path.exists(file_path):
            print(f"文件不存在: {file_path}")
            return {}, {}, {}, []
            
        # 用于存储消息ID及其出现次数
        msg_counts = {}
        # 用于存储消息ID及其时间戳
        msg_timestamps = {}
        # 用于存储CRC错误统计
        crc_error_counts = {}
        # 用于存储被忽略的不完整数据
        ignored_incomplete = []
        
        try:
            # 获取文件大小
            file_size = os.path.getsize(file_path)
            print(f"文件大小: {file_size:,} 字节 ({file_size/1024/1024:.2f} MB)")
            
            if file_size == 0:
                print("文件为空")
                return msg_counts, msg_timestamps, crc_error_counts, ignored_incomplete
            
            # 初始化进度跟踪
            bytes_processed = 0
            last_progress = -1
            
            # 用于存储跨块的数据
            buffer = bytearray()
            # 跟踪buffer中数据在文件中的起始位置
            buffer_start_offset = 0
            
            with open(file_path, 'rb', buffering=8*1024*1024) as f:  # 增加文件读取缓冲区
                print("开始解析文件...")
                print("进度: [" + " " * 50 + "] 0%", end='\r')
                
                while True:
                    # 读取数据块
                    if self.debug:
                        start_time = time.perf_counter()
                    chunk = f.read(chunk_size)
                    if self.debug:
                        end_time = time.perf_counter()
                        print(f"读取数据块时间: {end_time - start_time:.6f}秒")
                    if not chunk:
                        break
                    
                    # 将新数据添加到缓冲区
                    buffer.extend(chunk)
                    bytes_processed += len(chunk)
                    
                    # 更新进度显示（精确到1%）
                    current_progress = int((bytes_processed / file_size) * 100)
                    if current_progress != last_progress:
                        # 创建进度条
                        filled_length = int(50 * current_progress / 100)
                        bar = "█" * filled_length + "-" * (50 - filled_length)
                        print(f"进度: [{bar}] {current_progress}%", end='\r')
                        last_progress = current_progress
                    
                    # 处理缓冲区中的完整RTCM消息
                    original_buffer_length = len(buffer)
                    if self.debug:
                        start_time = time.perf_counter()
                    messages, crc_errors, ignored, buffer = self._process_data_chunk(
                        buffer, buffer_start_offset, file_size
                    )
                    if self.debug:
                        end_time = time.perf_counter()
                        print(f"处理数据块时间: {end_time - start_time:.6f}秒")
                    # 更新buffer起始位置：原起始位置 + 已处理的数据长度
                    processed_data_length = original_buffer_length - len(buffer)
                    buffer_start_offset += processed_data_length
                    
                    # 更新统计信息
                    self._update_statistics(messages, crc_errors, ignored,
                                          msg_counts, msg_timestamps, crc_error_counts, ignored_incomplete)
                
                # 处理剩余的缓冲区数据
                if len(buffer) > 0:
                    messages, crc_errors, ignored, buffer = self._process_data_chunk(
                        buffer, buffer_start_offset, file_size
                    )
                    self._update_statistics(messages, crc_errors, ignored,
                                          msg_counts, msg_timestamps, crc_error_counts, ignored_incomplete)
                
                # 确保进度显示为100%
                print(f"进度: [{'█' * 50}] 100%")
                print(f"\n解析完成！")
                
                # 统计信息
                total_messages = len(msg_counts) + len(crc_error_counts) + len(ignored_incomplete)
                print(f"处理的数据块数量: {bytes_processed // chunk_size + (1 if bytes_processed % chunk_size else 0)}")
                print(f"找到有效RTCM消息: {sum(msg_counts.values())} 个")
                print(f"找到CRC错误消息: {sum(crc_error_counts.values())} 个")
                if ignored_incomplete:
                    print(f"忽略文件末尾不完整数据: {len(ignored_incomplete)} 个")
                
                # 保存星历数据
                if self.eph_data:
                    self.save_ephemeris()

                # 保存重新编码的RTCM3数据
                if self.rtcm3_data:
                    self.save_rtcm3_data()
                        
        except Exception as e:
            print(f"\n处理文件时出错: {str(e)}")
            import traceback
            traceback.print_exc()
            
        return msg_counts, msg_timestamps, crc_error_counts, ignored_incomplete
    
    def _process_data_chunk(self, buffer, start_offset, file_size):
        """处理数据块，返回消息、错误、忽略的数据和剩余buffer"""
        # 从buffer开头开始处理，找到可以安全处理的数据长度
        processed_length = 0
        messages = []
        crc_errors = []
        ignored_incomplete = []
        i = 0
        processed_loc = 0
        unknown_bytes = []
        warning_msg = None
        d3_found = False
        
        if self.debug:
            print(f"处理数据块: buffer长度={len(buffer)}, start_offset={start_offset}")

        # 使用memoryview避免不必要的拷贝
        view = memoryview(buffer)
        if self.debug:
            start_time = time.perf_counter()
        while(i <len(view)):
            if view[i] == 0xD3:
                d3_found = True
                # 尝试读取消息长度
                if i + 3 < len(view):
                    length_bytes = view[i+1:i+3]
                    length = ((length_bytes[0] & 0x03) << 8) | length_bytes[1]
                    total_length = length + 6  # 3字节头 + 数据 + 3字节CRC
                    
                    # 如果完整消息在buffer中，更新处理长度
                    if i + total_length <= len(view):
                        processed_loc = i + total_length
  
                        # 提取要处理的数据
                        data_to_process = view[i:processed_loc]
                        
                        if self.debug:
                            print(f"处理数据: 长度={processed_loc-i}, 剩余buffer={len(view) - processed_loc}")
                        
                        # 处理完整的RTCM消息
                        ret,msg, crc_error, ignored_incomplete = self.find_rtcm_messages(
                            data_to_process, start_offset + i, file_size
                        )
                        if self.debug:
                            end_time = time.perf_counter()
                            print(f"find_rtcm_messages: {end_time - start_time:.6f}秒")
                        if self.debug:
                            if ret is True:
                                print(f"找到1个有效RTCM消息")
                            else:
                                print(f"找到1个CRC错误")
                        if ret is True:
                            messages.append(msg)
                            # 返回处理结果和剩余buffer
                            processed_bytes = total_length
                        else:
                            crc_errors.append(crc_error)
                            processed_bytes = 1
                            processed_loc = i + 1
                        i += processed_bytes        
                    else:
                        # 消息不完整，停止处理
                        if self.debug:
                            print(f"消息不完整，停止处理: 位置=0x{start_offset + i:X}, 需要长度={total_length}, 剩余buffer={len(view) - i}")
                        break
                else:
                    break
            else:
                i += 1
                if d3_found is False:
                    hex_str = ' '.join(f'{b:02X}' for b in view[0:i])
                    warning_msg = f"发现开头不为D3数据，位置0x{start_offset:X}: {hex_str}"   
                
        # 将剩余的memoryview转换回bytearray
        if self.debug:
            end_time = time.perf_counter()
            print(f"处理数据函数时间: {end_time - start_time:.6f}秒")
        remaining_buffer = bytearray(view[processed_loc:])
        if warning_msg:
            self.add_warning(warning_msg)
        
        return messages, crc_errors, ignored_incomplete, remaining_buffer

                        
    
    def _update_statistics(self, messages, crc_errors, ignored, 
                          msg_counts, msg_timestamps, crc_error_counts, ignored_incomplete):
        """更新统计信息"""
        # 统计有效消息
        for msg in messages:
            msg_id = msg['msg_id']

            # 更新消息计数
            msg_counts[msg_id] = msg_counts.get(msg_id, 0) + 1
        
        # 统计CRC错误消息
        for error in crc_errors:
            msg_id = error['msg_id']
            # 更新错误计数
            crc_error_counts[msg_id] = crc_error_counts.get(msg_id, 0) + 1
        
        # 添加忽略的数据
        ignored_incomplete.extend(ignored)
        
    def print_results(self, msg_counts, msg_timestamps, crc_error_counts, ignored_incomplete=None, input_file=None):
        """打印解析结果并保存到文件"""
        # 准备输出内容
        output_lines = []
        output_lines.append("="*80)
        output_lines.append("RTCM消息解析结果汇总")
        output_lines.append("="*80)

        # 打印有效消息统计
        if msg_counts:
            output_lines.append("\n有效RTCM消息统计:")
            output_lines.append("-" * 70)
            output_lines.append(f"{'消息ID':<10} {'出现次数':<10} {'首次出现时间':<20} {'最后出现时间':<20}")
            output_lines.append("-" * 70)
            
            for msg_id in sorted(msg_counts.keys()):
                count = msg_counts[msg_id]
                output_lines.append(f'{msg_id:<10} {count:<10}')
        else:
            output_lines.append("\n未找到有效的RTCM消息")

        # 打印被忽略的不完整数据统计
        if ignored_incomplete:
            output_lines.append(f"\n 忽略的文件末尾不完整数据:")
            output_lines.append("-" * 60)
            output_lines.append(f"{'位置':<10} {'消息ID':<10} {'错误类型':<15} {'剩余字节':<10}")
            output_lines.append("-" * 60)
            
            for item in ignored_incomplete:
                output_lines.append(f"{item['position']:<10} {item['msg_id']:<10} {item['error_type']:<15} {item['remaining_bytes']:<10}")
            
            output_lines.append("-" * 60)
            output_lines.append(f"{'总计':<10} {len(ignored_incomplete):<10}")
        
        # 打印总体统计
        total_valid = sum(msg_counts.values()) if msg_counts else 0
        total_errors = sum(crc_error_counts.values()) if crc_error_counts else 0
        total_ignored = len(ignored_incomplete) if ignored_incomplete else 0
        total_messages = total_valid + total_errors + total_ignored
        
        output_lines.append(f"\n总体统计:")
        output_lines.append("-" * 30)
        output_lines.append(f"有效消息数量: {total_valid}")
        output_lines.append(f"CRC错误数量: {total_errors}")
        output_lines.append(f"忽略不完整数据: {total_ignored}")
        output_lines.append(f"消息总数量: {total_messages}")
        if total_messages > 0:
            success_rate = (total_valid / total_messages) * 100
            output_lines.append(f"成功率: {success_rate:.10f}%")

        # 打印到控制台
        for line in output_lines:
            print(line)

        # 如果提供了输入文件路径，保存到文件
        if input_file:
            output_file = os.path.splitext(input_file)[0] + '_result.log'
            try:
                with open(output_file, 'w', encoding='utf-8') as f:
                    for line in output_lines:
                        f.write(line + '\n')
                print(f"\n结果已保存到文件: {output_file}")
            except Exception as e:
                print(f"\n保存结果到文件时出错: {e}")


def profile_to_flamegraph(profile_data, output_file):
    """将profile数据转换为火焰图格式"""
    stats = pstats.Stats(profile_data)
    output_stack = []
    
    # 生成火焰图格式的数据
    with open(output_file, 'w', encoding='utf-8') as f:
        for func, (cc, nc, tt, ct, callers) in stats.stats.items():
            # 函数名格式化
            if func[0] == '~':
                continue  # 跳过内建函数
            fname = f"{func[2]}:{func[1]}" if func[1] else func[2]
            # 写入函数调用栈和时间
            f.write(f"{fname} {int(ct * 1000000)}\n")

def main():
    version = "1.0.2"
    print(f"######################### RTCM解析器 v{version} #########################")
    # 设置默认值
    file_name = None
    file_type = 1
    debug_mode = False

    if len(sys.argv) > 1:  
        # 创建命令行参数解析器
        parser = argparse.ArgumentParser(description='RTCM解析器和NMEA/RTCM分离工具')
        parser.add_argument('-f', '--file', type=str, help='输入文件路径')
        parser.add_argument('-t', '--type', type=int, default=1, choices=[1, 2], 
                        help='文件类型: 1=RTCM解析, 2=NMEA/RTCM分离 (默认: 1)')
        parser.add_argument('-m', '--mode', type=int, default=0, choices=[0, 1],
                        help='调试模式: 0=关闭, 1=开启 (默认: 0)')
        parser.add_argument('-d', '--date', type=str, 
                        help='参考日期时间，格式: "YYYY-MM-DD HH:MM:SS" (用于星历解析)')
        
        # 解析命令行参数
        args = parser.parse_args()
        
        # 更新参数值
        if args.file:
            file_name = args.file
        file_type = args.type
        debug_mode = bool(args.mode)
        reference_date = args.date
        
        # if args.profile:
        #     # 使用性能分析运行主要功能
        #     def process_file():
        #         if file_type == 1:
        #             # RTCM解析模式
        #             parser = RTCM3Parser()
        #             parser.debug = debug_mode
        #             base_name = os.path.splitext(file_name)[0]
        #             warning_file_path = f"{base_name}_rtcm_parse.war"
        #             parser.set_warning_file(warning_file_path)
        #             msg_counts, msg_timestamps, crc_error_counts, ignored_incomplete = parser.parse_file(file_name)
        #             parser.save_warnings()
        #             parser.print_results(msg_counts, msg_timestamps, crc_error_counts, ignored_incomplete, file_name)
        #         else:
        #             # NMEA/RTCM分离模式
        #             process_nmea_rtcm(file_name, debug_mode)
            
        #     run_with_profile(process_file)
        #     return
    
    # 原有的处理逻辑
    if file_name is None:
        file_name = clean_filename(input("请输入文件路径: "))
    
    # 如果没有提供参考日期，询问用户
    reference_date = None
    if len(sys.argv) <= 1:  # 交互模式
        date_input = input("请输入参考日期时间 (格式: YYYY-MM-DD HH:MM:SS，可选): ").strip()
        if date_input:
            reference_date = date_input

    print(f"文件路径: {file_name}")
    print(f"文件类型: {file_type}")
    print(f"调试模式: {debug_mode}")
    if reference_date:
        print(f"参考日期: {reference_date}")
    
    # 根据参数执行相应功能
    if file_type == 1:
        # RTCM解析模式
        if file_name is None:
            print("错误: RTCM解析模式需要指定输入文件 (-f)")
            parser.print_help()
            exit(1)
        
        print(f"RTCM解析模式: 文件={file_name}, 调试模式={'开启' if debug_mode else '关闭'}")
        parser = RTCM3Parser()
        parser.debug = debug_mode
        
        # 设置警告文件路径
        base_name = os.path.splitext(file_name)[0]
        warning_file_path = f"{base_name}_rtcm_parse.war"
        parser.set_warning_file(warning_file_path)
        
        # 设置星历文件路径（与输入文件在同一目录）
        eph_file_path = f"{base_name}.eph"
        parser.set_eph_file(eph_file_path)

        # 设置重新编码的RTCM3文件路径
        rtcm3_file_path = f"{base_name}.rtcm3"
        parser.set_rtcm3_file(rtcm3_file_path)
        
        # 设置参考时间
        if reference_date:
            parser.set_reference_time(reference_date)
        
        start_time = time.time()
        msg_counts, msg_timestamps, crc_error_counts, ignored_incomplete = parser.parse_file(file_name)
        process_time = time.time() - start_time
        print(f"\n处理时长: {process_time:.2f} 秒")
        # 保存警告信息
        parser.save_warnings()
        parser.print_results(msg_counts, msg_timestamps, crc_error_counts, ignored_incomplete, file_name)
        

        
    elif file_type == 2:
        # NMEA/RTCM分离模式
        if file_name is None:
            print("错误: NMEA/RTCM分离模式需要指定输入文件 (-f)")
            parser.print_help()
            exit(1)
        
        print(f"NMEA/RTCM分离模式: 文件={file_name}, 调试模式={'开启' if debug_mode else '关闭'}")
        nmea_file, rtcm_file = separate_nmea_rtcm(file_name)
        
        if nmea_file and rtcm_file:
            print(f"分离完成!")
            print(f"NMEA文件: {nmea_file}")
            print(f"RTCM文件: {rtcm_file}")
            

            print(f"\n解析生成的RTCM文件...")
            parser = RTCM3Parser()
            parser.debug = debug_mode
            
            # 设置警告文件路径
            base_name = os.path.splitext(rtcm_file)[0]
            warning_file_path = f"{base_name}_rtcm_parse.war"
            parser.set_warning_file(warning_file_path)
            
            start_time = time.time()
            msg_counts, msg_timestamps, crc_error_counts, ignored_incomplete = parser.parse_file(rtcm_file)
            process_time = time.time() - start_time
            print(f"\n处理时长: {process_time:.2f} 秒")
                        
            # 保存警告信息
            parser.save_warnings()
            parser.print_results(msg_counts, msg_timestamps, crc_error_counts, ignored_incomplete, file_name)

   
        else:
            print("分离失败!")
    
    else:
        print("错误: 不支持的文件类型")
        parser.print_help()

def separate_nmea_rtcm(input_file_path):
    """
    分离混合文件中的NMEA和RTCM数据
    参考file_decoder.py的逻辑：
    1. 先从buffer前面开始找\r\n
    2. 检查\r\n前面的data，非ascii的就是rtcm
    3. 然后再从头找$ 或者 #，如果都没有，则认为是ASCII，放入nmea，同时打印出来警告用户
    4. 其余的data，都认为是binary，放入rtcm
    返回: (nmea_file_path, rtcm_file_path)
    """
    if not os.path.exists(input_file_path):
        print(f"错误: 文件 {input_file_path} 不存在")
        return None, None
    
    # 生成输出文件路径
    base_name = os.path.splitext(input_file_path)[0]
    nmea_file_path = f"{base_name}.nmea"
    rtcm_file_path = f"{base_name}.rtcm"
    warning_file_path = f"{base_name}_separation.war"
    
    print(f"开始分离文件: {input_file_path}")
    print(f"NMEA输出文件: {nmea_file_path}")
    print(f"RTCM输出文件: {rtcm_file_path}")
    print(f"警告文件: {warning_file_path}")
    
    nmea_count = 0
    rtcm_count = 0
    binary_count = 0
    warning_messages = []
    
    try:
        with open(input_file_path, 'rb') as input_file, \
             open(nmea_file_path, 'wb') as nmea_file, \
             open(rtcm_file_path, 'wb') as rtcm_file:
            
            file_size = os.path.getsize(input_file_path)
            bytes_processed = 0
            last_progress = -1
            
            buffer = bytearray()
            chunk_size = 1024 * 1024  # 1MB chunks
            
            print("开始分离数据...")
            print("进度: [" + " " * 50 + "] 0%", end='\r')
            
            while True:
                chunk = input_file.read(chunk_size)
                if not chunk:
                    break
                
                buffer.extend(chunk)
                bytes_processed += len(chunk)
                
                # 更新进度显示
                current_progress = int((bytes_processed / file_size) * 100)
                if current_progress != last_progress:
                    filled_length = int(50 * current_progress / 100)
                    bar = "█" * filled_length + "-" * (50 - filled_length)
                    print(f"进度: [{bar}] {current_progress}%", end='\r')
                    last_progress = current_progress
                
                # 处理buffer中的数据 - 参考file_decoder.py的逻辑
                while b'\r\n' in buffer:
                    line, buffer = buffer.split(b'\r\n', 1)
                    
                    # 检查这一行数据的类型，分离ASCII和非ASCII数据
                    ascii_data, non_ascii_data = classify_line_data(line, warning_messages)
                    
                    # 写入ASCII数据到NMEA文件
                    if ascii_data:
                        nmea_file.write(ascii_data)
                        nmea_count += 1
                    
                    # 写入非ASCII数据到RTCM文件
                    if non_ascii_data:
                        rtcm_file.write(non_ascii_data)
                        rtcm_count += 1
                    
                    # 如果两者都为空，归类为二进制数据
                    if not ascii_data and not non_ascii_data and line:
                        rtcm_file.write(line)
                        binary_count += 1
                
            
            # 处理最后剩余的buffer数据
            if buffer:
                # 分离ASCII和非ASCII数据
                ascii_data, non_ascii_data = classify_line_data(buffer, warning_messages)
                
                # 写入ASCII数据到NMEA文件
                if ascii_data:
                    nmea_file.write(ascii_data)
                    nmea_count += 1
                
                # 写入非ASCII数据到RTCM文件
                if non_ascii_data:
                    rtcm_file.write(non_ascii_data)
                    rtcm_count += 1
                
                # 如果两者都为空但buffer不为空，归类为二进制数据
                if not ascii_data and not non_ascii_data and buffer:
                    rtcm_file.write(buffer)
                    binary_count += 1
            
            # 确保进度显示为100%
            print(f"进度: [{'█' * 50}] 100%")
            print(f"\n分离完成！")
            print(f"NMEA语句数量: {nmea_count}")
            print(f"RTCM消息数量: {rtcm_count}")
            print(f"二进制数据块: {binary_count}")
            
            # 保存警告信息到文件
            if warning_messages:
                try:
                    # 使用UTF-8 with BOM编码，确保Windows下中文显示正常
                    with open(warning_file_path, 'w', encoding='utf-8-sig') as warning_file:
                        for warning in warning_messages:
                            warning_file.write(warning + '\n')
                    print(f"警告信息已保存到: {warning_file_path}")
                    print(f"警告数量: {len(warning_messages)}")
                except Exception as e:
                    print(f"保存警告文件时出错: {str(e)}")
            else:
                print("没有警告信息需要保存")
            
    except Exception as e:
        print(f"分离文件时出错: {str(e)}")
        import traceback
        traceback.print_exc()
        return None, None
    
    return nmea_file_path, rtcm_file_path

def classify_line_data(line_data, warning_messages=None):
    """
    分类一行数据的类型，从尾部开始检查分离ASCII和非ASCII数据
    返回: (ascii_data, non_ascii_data)
    如果ASCII数据长度小于5字节，则认为是误判，归入非ASCII数据
    对于ASCII部分，查找$ 和 #，如果找到则将前面的数据归入非ASCII
    """
    if not line_data:
        return b'', b''
    
    # 从尾部开始查找，找到最后一个非ASCII字节的位置
    line_data = line_data + b'\r\n'
    last_non_ascii_pos = -1
    for i in range(len(line_data) - 1, -1, -1):
        if line_data[i] >= 127 or (line_data[i] < 32 and line_data[i] != 10 and line_data[i] != 13):  # 非ASCII字节
            last_non_ascii_pos = i
            break
    
    if last_non_ascii_pos == -1:
        # 没有找到非ASCII字节，整行都是ASCII数据
        ascii_data = line_data
        non_ascii_data = b''
    else:
        # 找到了非ASCII字节，分离数据
        # 非ASCII数据：从开头到最后一个非ASCII字节（包含）
        non_ascii_data = line_data[:last_non_ascii_pos + 1]
        # ASCII数据：从最后一个非ASCII字节之后到结尾
        ascii_data = line_data[last_non_ascii_pos + 1:]
    
    # 在ASCII数据中查找$ 或 # 的最后一个位置（从后往前找）
    dollar_pos = ascii_data.rfind(b'$')
    hash_pos = ascii_data.rfind(b'#')
    
    # 找到最早出现的$ 或 # 位置
    nmea_start_pos = -1
    if dollar_pos != -1 and hash_pos != -1:
        nmea_start_pos = max(dollar_pos, hash_pos)
    elif dollar_pos != -1:
        nmea_start_pos = dollar_pos
    elif hash_pos != -1:
        nmea_start_pos = hash_pos
    
    if nmea_start_pos >= 0:
        # 找到了$ 或 #，但不在开头，将前面的数据归入非ASCII
        non_ascii_data = non_ascii_data + ascii_data[:nmea_start_pos]
        ascii_data = ascii_data[nmea_start_pos:]
        
        # 优化后的NMEA语句有效性检查
        def is_valid_nmea_start(ascii_data):
            """检查ASCII数据是否为有效的NMEA语句开头"""
            if len(ascii_data) < 7:
                return False
            
            # 检查前三个字符是否为字母（A-Z或a-z）
            for i in range(1, 4):
                if i >= len(ascii_data):
                    return False
                char = ascii_data[i]
                if not (65 <= char <= 90 or 97 <= char <= 122):  # A-Z 或 a-z
                    return False
            
            return True
        
        if not is_valid_nmea_start(ascii_data):
            # ASCII数据太短或格式不正确，归入非ASCII数据
            non_ascii_data = non_ascii_data + ascii_data
            ascii_data = b''
    elif nmea_start_pos == -1:
        # 没有找到$ 或 #，整个ASCII部分归入非ASCII数据
        try:
            non_ascii_data = non_ascii_data + ascii_data
            
            # 安全地将ASCII数据转换为字符串（所有字节都小于127）
            ascii_text = ascii_data.decode('ascii', errors='replace').strip()
            ascii_data = b''

            if ascii_text and warning_messages is not None:
                warning_msg = f"警告: 发现包含回车换行的BINARY数据: {ascii_text}"
                warning_messages.append(warning_msg)
        except Exception:
            # 如果ASCII解码失败，使用十六进制表示
            try:
                hex_str = ' '.join(f'{b:02X}' for b in ascii_data)
                if hex_str and warning_messages is not None:
                    warning_msg = f"警告: 发现包含回车换行的BINARY数据(十六进制): {hex_str}"
                    warning_messages.append(warning_msg)
            except Exception:
                pass
    
    return ascii_data, non_ascii_data


if __name__ == "__main__":
    main() 