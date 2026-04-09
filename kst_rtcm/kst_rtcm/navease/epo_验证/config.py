# -*- coding: utf-8 -*-
"""
EPO Data Engine 配置文件
"""

# FTP服务器配置
FTP_CONFIG = {
    'servers': [
        {
            'name': 'primary_ftp',
            'host': '120.27.221.11',
            'port': 21,  # 普通FTP端口
            'username': 'brdcuser',
            'password': 'brdcuser123456',
            'remote_path': '/EE/',
            'priority': 1,
            'use_ftps': False  # 普通FTP
        },
        {
            'name': 'backup',
            'host': 'backup.example.com',
            'port': 21,
            'username': 'brdcuser',
            'password': 'brdcuser123456',
            'remote_path': '/EE/',
            'priority': 2,
            'use_ftps': False
        }
    ],
    'file_pattern': 'YYYYMMDDHH/',  # 目录匹配模式
    'data_source': 'RINEX',         # 数据源类型：'RINEX' 或 'RTCM'
    'target_files': {               # 目标文件配置
        'rinex': 'EE.txt',          # RINEX文件名
        'rtcm': 'RTCM'              # RTCM文件名
    },
    'check_interval': 50,           # 检查间隔（分钟）
    'timeout': 30,                  # 连接超时（秒）
    'retry_count': 3,              # 重试次数
    'retry_delay': 5,              # 重试延迟（秒）
    'state_file': './state/ftp_state.json',  # 本地状态文件
    'only_latest': True,           # 只处理最新目录
}

# 支持的系统配置（数据源 -> data_preprocessor -> agnss 会按此过滤；未 True 的系统不会进入下游）
SUPPORTED_SYSTEMS = {
    'GPS': True,
    'BDS': True,
    'GLONASS': False,
    'GALILEO': False,
    'QZSS': True,   # 开启后 NTRIP 中的 1044/1045/1046/1047 等 QZSS 星历才会被转发到 agnss
}

# 输出配置
OUTPUT_CONFIG = {
    'format': 'epo',          # 输出格式
    'path': './output/',       # 输出路径
    'backup_path': './backup/', # 备份路径
    'publish_path': '',        # 数据发布路径（如果为空则不发布，否则将数据复制到此路径）
    'max_files': 100,          # 最大文件数
    'rtcm_processing': {       # RTCM处理配置
        'interval': 14400,     # 时间间隔（秒），4小时
        'max_eph': 42,         # 每颗卫星最大星历数量
        'system_mapping': {    # 系统ID映射（与NtripProcessorEPO一致）
            'GPS': 2,
            'BDS': 1,
            'GLONASS': 3,
            'GALILEO': 4,
            'QZSS': 5
        },
        # PRN过滤规则配置
        # exclude: 排除的PRN范围列表，格式为 [(start, end), ...]，闭区间
        # include: 包含的PRN范围列表（如果指定，则只包含这些范围）
        # 注意：如果同时指定include和exclude，先应用include，再应用exclude
        'prn_filters': {
            'BDS': {
                # 排除BDS PRN 1-18 和 45-64
                'exclude': [(1, 18), (45, 64)]
                # 如果需要只包含特定范围，可以添加：
                # 'include': [(19, 44)]
            }
            # 其他系统的过滤规则可以在这里添加
            # 'GPS': {
            #     'exclude': [(1, 5)]  # 例如：排除GPS PRN 1-5
            # }
        }
    },
    # EPO → 4047 KSRTCM 消息输出配置
    # quant_cfg.json / nav18_constants.json / data_info 均已随代码放入 xh_epo/ 目录，无需在此配置
    'epo_ksrtcm': {
        'path': './output/epo_ksrtcm/',   # KSRTCM 二进制文件输出目录
    },
    'database': {               # 数据库配置（预留）
        'enabled': False,
        'type': 'mysql',
        'host': 'localhost',
        'port': 3306,
        'database': 'epo_data',
        'username': 'user',
        'password': 'pass'
    }
}

# 日志配置
LOG_CONFIG = {
    'level': 'INFO',
    'file_path': './logs/epo_engine.log',
    'max_size': '10MB',
    'backup_count': 5,
    
    # 分类日志配置
    'categories': {
        'system': {
            'file_path': './logs/system.log',
            'level': 'INFO',
            'notify': False
        },
        'ftp': {
            'file_path': './logs/ftp.log',
            'level': 'INFO',
            'notify': False
        },
        'processing': {
            'file_path': './logs/processing.log',
            'level': 'DEBUG',
            'notify': False
        },
        'error': {
            'file_path': './logs/error.log',
            'level': 'ERROR',
            'notify': True,  # 错误需要通知
            'notify_threshold': 3,  # 连续错误次数阈值
            'notify_cooldown': 300  # 通知冷却时间（秒）
        },
        'critical': {
            'file_path': './logs/critical.log',
            'level': 'CRITICAL',
            'notify': True,  # 严重错误立即通知
            'notify_immediate': True
        }
    },
    
    # 数据库日志（预留）
    'database': {
        'enabled': False,
        'table': 'epo_logs'
    }
}

# 通知配置
NOTIFICATION_CONFIG = {
    'enabled': True,
    'providers': {
        'email': {
            'enabled': False,  # 预留接口
            'smtp_server': 'smtp.gmail.com',
            'smtp_port': 587,
            'username': 'your_email@gmail.com',
            'password': 'your_password',
            'to_addresses': ['admin@example.com'],
            'subject_prefix': '[EPO Engine]'
        },
        'sms': {
            'enabled': False,  # 预留接口
            'provider': 'twilio',
            'api_key': 'your_api_key',
            'phone_numbers': ['+1234567890']
        },
        'webhook': {
            'enabled': False,  # 预留接口
            'url': 'https://hooks.slack.com/your-webhook',
            'timeout': 30
        }
    },
    'rules': {
        'error': {
            'enabled': True,
            'providers': ['email'],
            'cooldown': 300  # 5分钟冷却时间
        },
        'critical': {
            'enabled': True,
            'providers': ['email', 'sms'],
            'immediate': True
        }
    }
}

# 健康检查配置
HEALTH_CHECK_CONFIG = {
    'interval': 60,           # 健康检查间隔（秒）
    'timeout': 10,           # 健康检查超时（秒）
    'max_errors': 5,         # 最大错误次数
    'recovery_time': 300,    # 恢复时间（秒）
}

# AGNSS 服务配置
AGNSS_SERVICE_CONFIG = {
    'enabled': True,                    # 是否启用 AGNSS 服务同步
    'url': 'http://naveasy-agnss:8081', # AGNSS 服务地址（Kubernetes Service名称）
    'timeout': 60,                      # 请求超时（秒）
    'retry_count': 3,                   # 重试次数
    'retry_delay': 5,                   # 重试延迟（秒）
}

# 指标收集配置
METRICS_CONFIG = {
    'enabled': True,
    'interval': 30,          # 指标收集间隔（秒）
    'retention_days': 30,    # 指标保留天数
    'database': {           # 指标数据库配置（预留）
        'enabled': False,
        'type': 'influxdb',
        'host': 'localhost',
        'port': 8086,
        'database': 'epo_metrics'
    }
}