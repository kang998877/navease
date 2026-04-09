# -*- coding: utf-8 -*-
"""
FTP客户端模块
"""
import os
import time
import ftplib
import fnmatch
import ssl
from datetime import datetime, timedelta
from pathlib import Path
from utils.logger import get_ftp_logger, get_error_logger

class FTPClient:
    """FTP客户端"""
    
    def __init__(self, config):
        self.config = config
        self.logger = get_ftp_logger()
        self.error_logger = get_error_logger()
        self.ftp = None
        self.current_server = None
        self.last_check_time = None
        
        # 数据源配置
        self.data_source = config.get('data_source', 'RINEX')
        
        # 导入状态管理器
        from .state_manager import StateManager
        self.state_manager = StateManager(config['state_file'])
    
    def set_data_source(self, data_source):
        """设置数据源类型"""
        if data_source in ['RINEX', 'RTCM']:
            self.data_source = data_source
            self.logger.info(f"数据源已设置为: {data_source}")
        else:
            self.error_logger.error(f"不支持的数据源类型: {data_source}")
    
    def get_target_file(self):
        """根据数据源类型获取目标文件名"""
        if self.data_source == 'RTCM':
            return self.config['target_files']['rtcm']  # 返回 'RTCM'
        else:  # RINEX
            return self.config['target_files']['rinex']  # 返回 'EE.txt'
        
    def connect(self, server_config=None):
        """连接FTP服务器"""
        if server_config is None:
            # 尝试连接所有服务器
            for server in self.config['servers']:
                if self._connect_to_server(server):
                    return True
            return False
        else:
            return self._connect_to_server(server_config)
    
    def _connect_to_server(self, server_config):
        """连接到指定服务器，尝试多种连接方式"""
        connection_methods = []
        
        # 根据配置决定尝试的连接方式
        if server_config.get('use_ftps', False):
            if server_config.get('ftps_mode') == 'explicit':
                connection_methods = [
                    ('explicit_ftps', '显式FTPS'),
                    ('implicit_ftps', '隐式FTPS'),
                    ('plain_ftp', '普通FTP')
                ]
            else:  # implicit
                connection_methods = [
                    ('implicit_ftps', '隐式FTPS'),
                    ('explicit_ftps', '显式FTPS'),
                    ('plain_ftp', '普通FTP')
                ]
        else:
            connection_methods = [('plain_ftp', '普通FTP')]
        
        # 尝试各种连接方式
        for method, method_name in connection_methods:
            try:
                self.logger.info(f"尝试{method_name}连接: {server_config['name']}")
                
                if method == 'explicit_ftps':
                    success = self._try_explicit_ftps(server_config)
                elif method == 'implicit_ftps':
                    success = self._try_implicit_ftps(server_config)
                elif method == 'plain_ftp':
                    success = self._try_plain_ftp(server_config)
                else:
                    continue
                
                if success:
                    self.current_server = server_config
                    self.logger.info(f"FTP连接成功: {server_config['name']} ({server_config['host']}:{server_config['port']}) - {method_name}")
                    return True
                    
            except Exception as e:
                self.logger.warning(f"{method_name}连接失败: {e}")
                continue
        
        # 所有方式都失败
        self.error_logger.error(f"所有连接方式都失败 ({server_config['name']})")
        return False
    
    def _try_explicit_ftps(self, server_config):
        """尝试显式FTPS连接"""
        self.ftp = ftplib.FTP_TLS()
        
        # 设置SSL上下文
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        self.ftp.ssl_version = ssl.PROTOCOL_TLS
        
        # 连接服务器
        self.ftp.connect(
            host=server_config['host'],
            port=server_config['port'],
            timeout=self.config['timeout']
        )
        
        # 启用显式TLS
        self.ftp.auth()
        self.logger.info("显式FTPS模式已启用")
        
        # 登录
        self.ftp.login(
            user=server_config['username'],
            passwd=server_config['password']
        )
        
        # 保护数据连接
        self.ftp.prot_p()
        self.logger.info("数据连接保护已启用")
        
        # 切换到指定目录
        if server_config['remote_path']:
            self.ftp.cwd(server_config['remote_path'])
        
        return True
    
    def _try_implicit_ftps(self, server_config):
        """尝试隐式FTPS连接"""
        self.ftp = ftplib.FTP_TLS()
        
        # 设置SSL上下文
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        self.ftp.ssl_version = ssl.PROTOCOL_TLS
        
        # 连接服务器（隐式模式，连接时就已经加密）
        self.ftp.connect(
            host=server_config['host'],
            port=server_config['port'],
            timeout=self.config['timeout']
        )
        
        self.logger.info("隐式FTPS模式已启用")
        
        # 登录
        self.ftp.login(
            user=server_config['username'],
            passwd=server_config['password']
        )
        
        # 保护数据连接
        self.ftp.prot_p()
        self.logger.info("数据连接保护已启用")
        
        # 切换到指定目录
        if server_config['remote_path']:
            self.ftp.cwd(server_config['remote_path'])
        
        return True
    
    def _try_plain_ftp(self, server_config):
        """尝试普通FTP连接"""
        self.ftp = ftplib.FTP()
        
        # 连接服务器
        self.ftp.connect(
            host=server_config['host'],
            port=server_config['port'],
            timeout=self.config['timeout']
        )
        
        # 登录
        self.ftp.login(
            user=server_config['username'],
            passwd=server_config['password']
        )
        
        # 切换到指定目录
        if server_config['remote_path']:
            self.ftp.cwd(server_config['remote_path'])
        
        return True
    
    def disconnect(self):
        """断开FTP连接"""
        if self.ftp:
            try:
                self.ftp.quit()
                self.logger.info("FTP连接已断开")
            except Exception as e:
                self.logger.warning(f"FTP断开连接时出错: {e}")
            finally:
                self.ftp = None
    
    def check_latest_directory(self):
        """检查最新目录"""
        try:
            if not self.ftp:
                if not self.connect():
                    return None
            
            # 更新检查时间
            self.state_manager.update_last_check_time()
            
            # 获取目录列表
            dir_list = []
            self.ftp.retrlines('LIST', dir_list.append)
            
            # 找到所有有效的目录
            valid_dirs = []
            
            for line in dir_list:
                # 解析目录信息
                dir_info = self._parse_directory_info(line)
                if not dir_info:
                    continue
                
                dirname = dir_info['name']
                
                # 检查目录是否匹配YYYYMMDDHH格式
                if not self._is_valid_directory_name(dirname):
                    continue
                
                # 直接使用目录名作为时间标识，不依赖文件元信息
                valid_dirs.append({
                    'name': dirname,
                    'remote_path': f"{self.current_server['remote_path']}/{dirname}",
                    'target_file': self.get_target_file()
                })
            
            if not valid_dirs:
                self.logger.info("未发现有效目录")
                return None
            
            # 按目录名排序，获取最新的目录（YYYYMMDDHH格式天然按时间排序）
            valid_dirs.sort(key=lambda x: x['name'], reverse=True)
            latest_dir = valid_dirs[0]
            
            # 检查是否需要处理这个目录（基于目录名比较）
            if self.state_manager.should_process_directory_by_name(latest_dir['name']):
                self.logger.info(f"发现需要处理的最新目录: {latest_dir['name']}")
                return latest_dir
            else:
                self.logger.info(f"最新目录已处理或无需处理: {latest_dir['name']}")
                return None
            
        except Exception as e:
            self.error_logger.error(f"检查最新目录失败: {e}")
            return None
    
    def download_all_files_from_directory(self, dir_info, local_base_path=None):
        """从目录下载所有文件"""
        try:
            dirname = dir_info['name']
            remote_path = dir_info['remote_path']
            
            if not local_base_path:
                local_base_path = f"./downloads/{dirname}"
            
            # 确保本地目录存在
            os.makedirs(local_base_path, exist_ok=True)
            
            retry_count = 0
            max_retries = self.config.get('retry_count', 3)
            
            while retry_count < max_retries:
                try:
                    if not self.ftp:
                        if not self.connect():
                            raise Exception("FTP连接失败")
                    
                    # 切换到目标目录
                    self.ftp.cwd(remote_path)
                    
                    # 获取目录中的所有文件
                    file_list = []
                    self.ftp.retrlines('LIST', file_list.append)
                    
                    downloaded_files = []
                    total_size = 0
                    
                    for line in file_list:
                        # 解析文件信息
                        file_info = self._parse_directory_info(line)
                        if not file_info or file_info['type'] != 'file':
                            continue
                        
                        filename = file_info['name']
                        remote_size = file_info['size']
                        
                        # 跳过隐藏文件和目录
                        if filename.startswith('.'):
                            continue
                        
                        local_file_path = os.path.join(local_base_path, filename)
                        
                        self.logger.info(f"开始下载文件: {dirname}/{filename}")
                        
                        # 下载文件
                        with open(local_file_path, 'wb') as f:
                            self.ftp.retrbinary(f'RETR {filename}', f.write)
                        
                        # 验证文件大小
                        local_size = os.path.getsize(local_file_path)
                        if local_size != remote_size:
                            raise Exception(f"文件大小不匹配: {filename} 本地={local_size}, 远程={remote_size}")
                        
                        downloaded_files.append({
                            'filename': filename,
                            'size': local_size,
                            'path': local_file_path
                        })
                        total_size += local_size
                        
                        self.logger.info(f"文件下载成功: {dirname}/{filename} ({local_size} bytes)")
                    
                    if not downloaded_files:
                        self.logger.warning(f"目录 {dirname} 中没有找到文件")
                        return None
                    
                    # 不在这里更新状态，等处理成功后再更新
                    # self.state_manager.update_processed_directory_by_name(dirname)
                    
                    self.logger.info(f"目录下载完成: {dirname} ({len(downloaded_files)} 个文件, {total_size} bytes)")
                    return {
                        'directory': dirname,
                        'files': downloaded_files,
                        'total_size': total_size,
                        'local_path': local_base_path
                    }
                    
                except Exception as e:
                    retry_count += 1
                    self.error_logger.error(f"下载目录失败 (尝试 {retry_count}/{max_retries}): {e}")
                    
                    if retry_count < max_retries:
                        time.sleep(self.config.get('retry_delay', 5))
                        # 重新连接
                        self.disconnect()
                        if not self.connect():
                            break
                    else:
                        raise e
            
            return None
            
        except Exception as e:
            self.error_logger.error(f"从目录下载所有文件失败: {e}")
            return None
    
    def download_file_from_directory(self, dir_info, local_path=None):
        """从目录下载目标文件（支持动态文件选择）"""
        try:
            dirname = dir_info['name']
            target_file = dir_info.get('target_file', self.get_target_file())
            remote_path = dir_info['remote_path']
            
            if not local_path:
                local_path = f"./downloads/{dirname}/{target_file}"
            
            # 确保本地目录存在
            os.makedirs(os.path.dirname(local_path), exist_ok=True)
            
            retry_count = 0
            max_retries = self.config.get('retry_count', 3)
            
            while retry_count < max_retries:
                try:
                    if not self.ftp:
                        if not self.connect():
                            raise Exception("FTP连接失败")
                    
                    # 切换到目标目录
                    self.ftp.cwd(remote_path)
                    
                    self.logger.info(f"开始下载文件: {dirname}/{target_file}")
                    
                    with open(local_path, 'wb') as f:
                        self.ftp.retrbinary(f'RETR {target_file}', f.write)
                    
                    # 验证文件大小
                    local_size = os.path.getsize(local_path)
                    remote_size = self._get_remote_file_size(target_file)
                    
                    if local_size != remote_size:
                        raise Exception(f"文件大小不匹配: 本地={local_size}, 远程={remote_size}")
                    
                    # 不在这里更新状态，等处理成功后再更新
                    # self.state_manager.update_processed_directory_by_name(dirname)
                    
                    self.logger.info(f"文件下载成功: {dirname}/{target_file} ({local_size} bytes)")
                    return local_path
                    
                except Exception as e:
                    retry_count += 1
                    self.error_logger.error(f"下载文件失败 (尝试 {retry_count}/{max_retries}): {e}")
                    
                    if retry_count < max_retries:
                        time.sleep(self.config.get('retry_delay', 5))
                        # 重新连接
                        self.disconnect()
                        if not self.connect():
                            break
                    else:
                        raise e
            
            return None
            
        except Exception as e:
            self.error_logger.error(f"从目录下载文件失败: {e}")
            return None
    
    def _parse_directory_info(self, line):
        """解析目录信息"""
        try:
            # FTP LIST 格式解析
            parts = line.split()
            if len(parts) < 9:
                return None
            
            # 提取目录信息
            permissions = parts[0]
            size = int(parts[4])
            month = parts[5]
            day = int(parts[6])
            time_str = parts[7]
            dirname = ' '.join(parts[8:])
            
            # 解析时间
            current_year = datetime.now().year
            time_parts = time_str.split(':')
            if len(time_parts) == 2:
                hour, minute = map(int, time_parts)
                dir_time = datetime(current_year, self._month_to_num(month), day, hour, minute)
            else:
                # 如果时间格式不同，使用当前时间
                dir_time = datetime.now()
            
            # 判断是文件还是目录
            file_type = 'directory' if permissions.startswith('d') else 'file'
            
            return {
                'name': dirname,
                'size': size,
                'time': dir_time,
                'permissions': permissions,
                'type': file_type
            }
            
        except Exception as e:
            self.logger.warning(f"解析目录信息失败: {line} - {e}")
            return None
    
    def _is_valid_directory_name(self, dirname):
        """检查目录名是否符合YYYYMMDDHH格式"""
        try:
            if len(dirname) != 10:
                return False
            
            # 检查是否为数字
            if not dirname.isdigit():
                return False
            
            # 检查日期时间是否有效
            year = int(dirname[:4])
            month = int(dirname[4:6])
            day = int(dirname[6:8])
            hour = int(dirname[8:10])
            
            # 基本范围检查
            if not (2020 <= year <= 2030):
                return False
            if not (1 <= month <= 12):
                return False
            if not (1 <= day <= 31):
                return False
            if not (0 <= hour <= 23):
                return False
            
            # 尝试创建日期时间对象
            datetime(year, month, day, hour)
            return True
            
        except (ValueError, TypeError):
            return False
    
    def _month_to_num(self, month):
        """月份名称转数字"""
        months = {
            'Jan': 1, 'Feb': 2, 'Mar': 3, 'Apr': 4, 'May': 5, 'Jun': 6,
            'Jul': 7, 'Aug': 8, 'Sep': 9, 'Oct': 10, 'Nov': 11, 'Dec': 12
        }
        return months.get(month, 1)
    
    def _get_remote_file_size(self, filename):
        """获取远程文件大小"""
        try:
            size = self.ftp.size(filename)
            return size if size else 0
        except:
            return 0
    
    def __enter__(self):
        """上下文管理器入口"""
        self.connect()
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        """上下文管理器出口"""
        self.disconnect()
