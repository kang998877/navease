#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
NTRIP源头数据检查脚本 - 专门用于检查QZSS数据情况

RTCM 消息类型范围速查表（仅按类型统计，部分类型重叠需结合消息体内系统ID判断）:
  GPS      星历1019      MSM1071-1077   SSR1057-1068
  GLONASS  星历1020      MSM1081-1087   SSR1069-1080
  伽利略   星历1048-1049  MSM1091-1097   SSR1240-1251(与北斗部分重叠)
  北斗     星历1042-1043  MSM1121-1127   SSR1240-1251(部分重叠)
  QZSS     星历1044-1047  MSM1128-1134   SSR1135-1146
"""

import socket
import base64
import struct
import time
from datetime import datetime

# NTRIP参数
NTRIP_CONFIG = {
    'server': 'ntrip.gnsslab.cn',
    'port': 2101,
    'mount': 'BCEP00BKG0',
    'user': 'kisilicon',
    'password': 'kisilicon123!@#'
}

def check_ntrip_source_table():
    """获取NTRIP源列表，查看所有可用挂载点"""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(10)
        sock.connect((NTRIP_CONFIG['server'], NTRIP_CONFIG['port']))
        
        # 请求源列表
        request = f"GET / HTTP/1.0\r\n" \
                  f"User-Agent: NTRIP_QZSS_Checker/1.0\r\n" \
                  f"Accept: */*\r\n" \
                  f"Connection: close\r\n\r\n"
        
        sock.send(request.encode())
        response = sock.recv(8192).decode()
        sock.close()
        
        print("=" * 60)
        print(f"📡 NTRIP源列表查询 - {datetime.now()}")
        print("=" * 60)
        
        if "SOURCETABLE 200 OK" in response or "ICY 200 OK" in response:
            lines = response.split('\n')
            qzss_mounts = []
            
            for line in lines:
                if line.startswith('STR;'):
                    parts = line.split(';')
                    if len(parts) > 1:
                        mountpoint = parts[1]
                        # 检查是否包含QZSS相关信息
                        if 'QZSS' in line or 'J' in line:
                            qzss_mounts.append(line)
                            print(f"✅ QZSS相关挂载点: {line}")
                        else:
                            print(f"📡 普通挂载点: {line[:100]}...")
            
            print(f"\n📊 统计: 共 {len([l for l in lines if l.startswith('STR;')])} 个挂载点")
            print(f"🛰️  QZSS相关挂载点: {len(qzss_mounts)} 个")
            return True
        else:
            print("❌ 获取源列表失败")
            return False
            
    except Exception as e:
        print(f"❌ 连接错误: {e}")
        return False

def decode_rtcm_message(data):
    """解析单条 RTCM 消息前几个字节，识别消息类型（用于旧逻辑兼容）。"""
    if len(data) < 5:
        return None
    if data[0] == 0xD3:
        msg_type = ((data[3] << 4) | (data[4] >> 4))
        msg_info = {'type': msg_type, 'is_qzss': False, 'description': get_rtcm_description(msg_type)}
        # QZSS 范围：星历1044-1047，MSM 1128-1134，SSR 1135-1146（速查表）
        if (1044 <= msg_type <= 1047) or (1128 <= msg_type <= 1134) or (1135 <= msg_type <= 1146) or msg_type in [4070, 4071]:
            msg_info['is_qzss'] = True
        return msg_info
    return None


# RTCM 3.x: 前 3 字节为头(D3 + 6bit保留+10bit长度)，length 为“消息长度-1”（含头），即整帧 = 3 + (length+1) 字节
def parse_rtcm_frames_from_buffer(buffer):
    """
    从字节流缓冲区中按 RTCM 3.x 帧边界解析出所有完整帧，返回 ([(msg_type, 帧字节数), ...], 剩余buffer)。
    """
    parsed = []
    i = 0
    while i <= len(buffer) - 3:
        if buffer[i] != 0xD3:
            i += 1
            continue
        length_field = ((buffer[i + 1] & 0x03) << 8) | buffer[i + 2]
        frame_len = 3 + (length_field + 1)
        if frame_len < 4 or frame_len > 4096:
            i += 1
            continue
        if i + frame_len > len(buffer):
            break
        msg_type = (buffer[i + 3] << 4) | (buffer[i + 4] >> 4)
        parsed.append((msg_type, frame_len))
        i += frame_len
    return parsed, buffer[i:] if i < len(buffer) else b""

def get_rtcm_description(msg_type):
    """获取RTCM消息类型描述（修正版）。部分类型重叠需结合消息体内系统ID判断。"""
    descriptions = {
        # GPS  星历1019  MSM1071-1077  SSR1057-1068
        1001: 'GPS L1 原始观测值',
        1002: 'GPS L1 扩展观测值',
        1003: 'GPS L1/L2 原始观测值',
        1004: 'GPS L1/L2 扩展观测值',
        1019: 'GPS 星历',
        # GLONASS  星历1020  MSM1081-1087
        1009: 'GLONASS L1 原始观测值',
        1010: 'GLONASS L1 扩展观测值',
        1011: 'GLONASS L1/L2 原始观测值',
        1012: 'GLONASS L1/L2 扩展观测值',
        1020: 'GLONASS 星历',
        # 北斗 (BDS)  星历1042-1043  MSM1121-1127  SSR与伽利略部分重叠1240-1251
        1042: '北斗 星历',
        1043: '北斗 电离层/对流层改正',
        1121: '北斗 MSM1 (原始观测值)',
        1122: '北斗 MSM2 (原始观测值)',
        1123: '北斗 MSM3 (原始观测值)',
        1124: '北斗 MSM4 (原始观测值)',
        1125: '北斗 MSM5 (原始观测值)',
        1126: '北斗 MSM6 (原始观测值)',
        1127: '北斗 MSM7 (原始观测值)',
        # QZSS  星历1044-1047  MSM1128-1134  SSR1135-1146
        1044: 'QZSS 星历',
        1045: 'QZSS 星历 (扩展)',
        1046: 'QZSS 电离层改正',
        1047: 'QZSS 对流层改正',
        1128: 'QZSS MSM1 (原始观测值)',
        1129: 'QZSS MSM2 (原始观测值)',
        1130: 'QZSS MSM3 (原始观测值)',
        1131: 'QZSS MSM4 (原始观测值)',
        1132: 'QZSS MSM5 (原始观测值)',
        1133: 'QZSS MSM6 (原始观测值)',
        1134: 'QZSS MSM7 (原始观测值)',
        1135: 'QZSS SSR 轨道改正',
        1136: 'QZSS SSR 钟差改正',
        1137: 'QZSS SSR 码偏差',
        # 伽利略  星历1048-1049  MSM1091-1097  SSR1240-1251(部分与北斗重叠)
        1048: '伽利略 星历',
        1049: '伽利略 电离层/对流层改正',
        1091: '伽利略 MSM1 (原始观测值)',
        1092: '伽利略 MSM2 (原始观测值)',
        1093: '伽利略 MSM3 (原始观测值)',
        1094: '伽利略 MSM4 (原始观测值)',
        1095: '伽利略 MSM5 (原始观测值)',
        1096: '伽利略 MSM6 (原始观测值)',
        1097: '伽利略 MSM7 (原始观测值)',
        # 通用/基准站
        1005: '基准站天线参考点(无高程)',
        1006: '基准站天线参考点(有高程)',
        1007: '天线描述',
        1008: '天线描述(2)',
        1033: '接收机和天线描述',
        1230: 'GLONASS 码相位偏差',
        # 其他常用
        1013: '系统参数',
        1014: '网络辅助数据',
        1015: 'GPS 电离层差分改正',
        1016: 'GPS 几何差分改正',
        1017: 'GPS 组合差分改正',
        1021: 'Helmert变换参数',
        1022: 'Helmert变换参数(2)',
        1023: '余留信息',
        1024: '余留信息(2)',
        1025: '投影参数',
        1026: '投影参数(2)',
        1027: '电离层参数',
        1028: '电离层参数(2)',
        1029: '文本信息',
        1030: 'GPS网络RTK改正',
        1031: 'GLONASS网络RTK改正',
        1032: '网络RTK改正(物理)',
        1034: 'GPS网络RTK改正(格网)',
        1035: 'GLONASS网络RTK改正(格网)',
        1037: 'GPS网络RTK改正(物理点)',
        1038: 'GLONASS网络RTK改正(物理点)',
        1039: '北斗网络RTK改正',
        1040: '北斗网络RTK改正(物理点)',
        1041: '北斗网络RTK改正(格网)',
        # GPS MSM / GLONASS MSM
        1071: 'GPS MSM1', 1072: 'GPS MSM2', 1073: 'GPS MSM3', 1074: 'GPS MSM4',
        1075: 'GPS MSM5', 1076: 'GPS MSM6', 1077: 'GPS MSM7',
        1081: 'GLONASS MSM1', 1082: 'GLONASS MSM2', 1083: 'GLONASS MSM3', 1084: 'GLONASS MSM4',
        1085: 'GLONASS MSM5', 1086: 'GLONASS MSM6', 1087: 'GLONASS MSM7',
    }
    return descriptions.get(msg_type, f'未知类型 {msg_type}')

def check_mountpoint_data():
    """连接指定挂载点，检查数据流中的QZSS消息"""
    try:
        print(f"\n{'='*60}")
        print(f"📡 检查挂载点: {NTRIP_CONFIG['mount']}")
        print(f"服务器: {NTRIP_CONFIG['server']}:{NTRIP_CONFIG['port']}")
        print(f"{'='*60}")
        
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(30)
        sock.connect((NTRIP_CONFIG['server'], NTRIP_CONFIG['port']))
        
        # 生成Basic认证
        auth = base64.b64encode(
            f"{NTRIP_CONFIG['user']}:{NTRIP_CONFIG['password']}".encode()
        ).decode()
        
        # 发送连接请求
        request = f"GET /{NTRIP_CONFIG['mount']} HTTP/1.0\r\n" \
                  f"User-Agent: NTRIP_QZSS_Checker/1.0\r\n" \
                  f"Authorization: Basic {auth}\r\n" \
                  f"Accept: */*\r\n" \
                  f"Connection: close\r\n\r\n"
        
        sock.send(request.encode())
        
        # 接收响应头
        response = sock.recv(1024).decode()
        
        if "200 OK" not in response:
            print(f"❌ 连接失败: {response[:200]}")
            sock.close()
            return False
        
        print("✅ 成功连接到挂载点，开始接收数据流（按 RTCM 3.x 帧完整解析）...")
        print("-" * 60)
        
        stats = {
            'total': 0,
            'qzss': 0,
            'gps': 0,
            'bds': 0,
            'glo': 0,
            'gal': 0,
            'types': {}
        }
        recv_buf = b""
        start_time = time.time()
        last_report = start_time
        
        # 接收数据（持续90秒或解析到至少500条消息后停止，避免错过低频星历）
        while time.time() - start_time < 90 and stats['total'] < 2000:
            try:
                data = sock.recv(4096)
                if not data:
                    break
                recv_buf += data
                frames, recv_buf = parse_rtcm_frames_from_buffer(recv_buf)
                # 按速查表：GPS 1019,1071-1077 | GLO 1020,1081-1087 | GAL 1048-1049,1091-1097 | 北斗 1042-1043,1121-1127 | QZSS 1044-1047,1128-1134,1135-1146
                for msg_type, _ in frames:
                    stats['total'] += 1
                    stats['types'][msg_type] = stats['types'].get(msg_type, 0) + 1
                    if msg_type == 1019 or (1071 <= msg_type <= 1077):
                        stats['gps'] += 1
                    elif msg_type == 1020 or (1081 <= msg_type <= 1087):
                        stats['glo'] += 1
                    elif 1048 <= msg_type <= 1049 or (1091 <= msg_type <= 1097):
                        stats['gal'] += 1
                    elif 1042 <= msg_type <= 1043 or (1121 <= msg_type <= 1127):
                        stats['bds'] += 1
                    elif (1044 <= msg_type <= 1047) or (1128 <= msg_type <= 1134) or (1135 <= msg_type <= 1146):
                        stats['qzss'] += 1
                if time.time() - last_report >= 5:
                    print(f"\n[{datetime.now().strftime('%H:%M:%S')}] "
                          f"已解析 {stats['total']} 条 RTCM 消息, "
                          f"GPS: {stats['gps']} 北斗: {stats['bds']} GLO: {stats['glo']} GAL: {stats['gal']} QZSS: {stats['qzss']}")
                    last_report = time.time()
            except socket.timeout:
                continue
        
        sock.close()
        
        print("\n" + "="*60)
        print("📊 数据流统计结果（按 RTCM 帧完整解析）")
        print("="*60)
        print(f"总 RTCM 消息数: {stats['total']}")
        if stats['total'] > 0:
            print(f"QZSS消息: {stats['qzss']} (占比: {stats['qzss']/stats['total']*100:.1f}%)")
        else:
            print("QZSS消息: 0")
        print(f"GPS消息: {stats['gps']}")
        print(f"北斗消息: {stats['bds']}")
        print(f"GLONASS消息: {stats['glo']}")
        print(f"伽利略消息: {stats['gal']}")
        print("\n📋 消息类型分布:")
        for msg_type, count in sorted(stats['types'].items()):
            desc = get_rtcm_description(msg_type)
            qzss_mark = " 🛰️" if (1044 <= msg_type <= 1047) or (1128 <= msg_type <= 1134) or (1135 <= msg_type <= 1146) else ""
            print(f"  类型 {msg_type}: {count} 次 - {desc}{qzss_mark}")
        
        return stats['qzss'] > 0
        
    except Exception as e:
        print(f"❌ 错误: {e}")
        return False

def main():
    """主函数"""
    print("🔍 NTRIP QZSS 数据检查工具")
    print(f"启动时间: {datetime.now()}")
    
    # 1. 检查源列表
    check_ntrip_source_table()
    
    # 2. 检查挂载点数据
    has_qzss = check_mountpoint_data()
    
    # 3. 结论
    print("\n" + "="*60)
    print("📋 检查结论")
    print("="*60)
    
    if has_qzss:
        print("✅ NTRIP源头有QZSS数据！问题可能在数据处理或入库环节")
    else:
        print("❌ NTRIP源头没有QZSS数据！确认了董金星说的问题")
        print("\n可能原因:")
        print("1. 基准站没有接收QZSS信号")
        print("2. NTRIP服务器配置问题")
        print("3. 挂载点BCEP00BKG0不包含QZSS数据")
        print("4. 需要更换其他包含QZSS的挂载点")
    
    print("\n建议:")
    if not has_qzss:
        print("1. 联系NTRIP服务提供商确认BCEP00BKG0是否支持QZSS")
        print("2. 尝试其他可能包含QZSS的挂载点")
        print("3. 检查基准站设备是否支持QZSS接收")

if __name__ == "__main__":
    main()