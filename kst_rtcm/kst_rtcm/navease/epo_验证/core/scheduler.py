# -*- coding: utf-8 -*-
"""
调度器 - 定期检查和处理数据
"""
import time
import threading
from datetime import datetime, timedelta
from pathlib import Path
from utils.logger import get_system_logger, get_error_logger, get_critical_logger

class EpoScheduler:
    """EPO数据调度器"""
    
    def __init__(self, config, target_directory=None):
        self.config = config
        self.system_logger = get_system_logger()
        self.error_logger = get_error_logger()
        self.critical_logger = get_critical_logger()
        
        self.running = False
        self.thread = None
        self.last_check_time = None
        self.error_count = 0
        self.max_errors = 5
        self.target_directory = target_directory  # 指定目录
        
        # 导入核心组件
        from .ftp_client import FTPClient
        from .rinex_parser import RinexParser
        from .data_processor import DataProcessor
        from .rtcm_direct_processor import RTCMDirectProcessor
        from .output_manager import OutputManager
        from .epo_ksrtcm_processor import EpoKsrtcmProcessor
        
        # 初始化组件
        self.ftp_client = FTPClient(config['FTP_CONFIG'])
        self.rinex_parser = RinexParser(config['SUPPORTED_SYSTEMS'])
        self.data_processor = DataProcessor()
        self.rtcm_direct_processor = RTCMDirectProcessor(
            config['SUPPORTED_SYSTEMS'], 
            config['OUTPUT_CONFIG']['rtcm_processing']
        )
        self.output_manager = OutputManager(config['OUTPUT_CONFIG'])
    
        # EPO → 4047 KSRTCM 处理器
        epo_cfg = config['OUTPUT_CONFIG'].get('epo_ksrtcm', {})
        self.epo_ksrtcm_processor = EpoKsrtcmProcessor(
            quant_config_json=epo_cfg.get('quant_config_json', ''),
            nav18_constants=epo_cfg.get('nav18_constants', None),
        )
        self._epo_ksrtcm_output_dir = epo_cfg.get('path', './output/epo_ksrtcm/')
        self._epo_ksrtcm_data_info  = epo_cfg.get('data_info', 0x00)
    
    def start(self):
        """启动调度器"""
        if self.running:
            self.system_logger.warning("调度器已在运行")
            return
        
        try:
            self.running = True
            
            # 如果指定了目录，使用force_check模式
            if self.target_directory:
                self.system_logger.info(f"指定目录模式: {self.target_directory}")
                self._force_check_directory()
            else:
                # 启动调度线程
                self.thread = threading.Thread(target=self._run_loop, daemon=True)
                self.thread.start()
                self.system_logger.info("EPO Data Engine 调度器已启动")
            
        except Exception as e:
            self.critical_logger.critical(f"调度器启动失败: {e}")
            raise
    
    def stop(self):
        """停止调度器"""
        if not self.running:
            return
        
        self.running = False
        if self.thread:
            self.thread.join(timeout=10)
        
        # 断开FTP连接
        self.ftp_client.disconnect()
        
        self.system_logger.info("EPO Data Engine 调度器已停止")
    
    def _run_loop(self):
        """主循环"""
        self.system_logger.info("调度器主循环开始")
        
        while self.running:
            try:
                # 执行检查和处理
                self._check_and_process()
                
                # 重置错误计数
                self.error_count = 0
                
                # 等待下次检查
                check_interval = self.config['FTP_CONFIG']['check_interval']
                self.system_logger.info(f"等待 {check_interval} 分钟后进行下次检查")
                time.sleep(check_interval * 60)
                
            except Exception as e:
                self.error_count += 1
                self.error_logger.error(f"调度器运行错误 (第{self.error_count}次): {e}")
                
                # 如果错误次数过多，停止调度器
                if self.error_count >= self.max_errors:
                    self.critical_logger.critical(f"调度器错误次数过多，停止运行: {e}")
                    self.running = False
                    break
                
                # 错误后等待1分钟再重试
                time.sleep(60)
    
    def _check_and_process(self):
        """检查并处理最新目录"""
        try:
            self.system_logger.info("开始检查最新目录")
            
            # 连接FTP服务器
            if not self.ftp_client.connect():
                raise Exception("FTP连接失败")
            
            # 检查最新目录
            latest_dir = self.ftp_client.check_latest_directory()
            
            if not latest_dir:
                self.system_logger.info("未发现需要处理的新目录")
                return
            
            self.system_logger.info(f"发现需要处理的目录: {latest_dir['name']}")
            
            # 处理目录
            try:
                self._process_directory(latest_dir)
                self.system_logger.info(f"目录处理完成: {latest_dir['name']}")
                
            except Exception as e:
                self.error_logger.error(f"处理目录失败 {latest_dir['name']}: {e}")
                raise
            
        except Exception as e:
            self.error_logger.error(f"检查和处理目录失败: {e}")
            raise
        finally:
            # 断开FTP连接
            self.ftp_client.disconnect()
    
    def _process_directory(self, dir_info):
        """处理单个目录（支持RTCM和RINEX两种流程）"""
        try:
            dirname = dir_info['name']
            self.system_logger.info(f"开始处理目录: {dirname}")
            
            # 从目录下载目标文件
            local_path = self._download_file_from_directory(dir_info)
            if not local_path:
                raise Exception("文件下载失败")
            
            # 根据数据源类型选择处理流程
            if self.ftp_client.data_source == 'RTCM':
                processed_data = self._process_rtcm_file(local_path)

                if not processed_data:
                    raise Exception("数据处理失败")

                # 添加源文件夹和源文件信息
                processed_data['source_folder'] = dir_info.get('name', '')
                processed_data['source_file'] = str(local_path)

                # 保存数据（原有流程）
                self.output_manager.save(processed_data)

            else:  # RINEX / EE.txt
                processed_data = self._process_rinex_file(local_path)
            
            if not processed_data:
                raise Exception("数据处理失败")
            
            # 添加源文件夹和源文件信息
            processed_data['source_folder'] = dir_info.get('name', '')
            processed_data['source_file'] = str(local_path)
            
                # 保存数据（原有流程）
            self.output_manager.save(processed_data)
            
                # 额外：EE.txt → 差分编码 → 4047 KSRTCM 消息
                try:
                    self._process_ee_to_ksrtcm(local_path)
                except Exception as e:
                    # 不影响主流程，仅记录错误
                    self.error_logger.error(f"[EPO-4047] 生成 KSRTCM 消息失败（不影响主流程）: {e}")
            
            # 清理临时文件
            # self._cleanup_temp_file(local_path)
            
            # self.system_logger.info(f"目录处理完成: {dirname}")
            
        except Exception as e:
            self.error_logger.error(f"处理目录失败 {dir_info['name']}: {e}")
            raise
    
    def _download_file_from_directory(self, dir_info):
        """从目录下载文件"""
        try:
            # 创建下载目录
            download_dir = Path('./downloads')
            download_dir.mkdir(exist_ok=True)
            
            # 从目录下载目标文件
            local_path = self.ftp_client.download_file_from_directory(dir_info)
            
            if not local_path or not Path(local_path).exists():
                raise Exception("文件下载失败")
            
            return local_path
            
        except Exception as e:
            self.error_logger.error(f"从目录下载文件失败: {e}")
            raise
    
    def _process_rinex_file(self, local_path):
        """处理RINEX文件（现有流程）"""
        try:
            self.system_logger.info(f"使用RINEX处理流程: {local_path}")
            
            # 解析RINEX文件
            rinex_data = self.rinex_parser.parse_file(local_path)
            if not rinex_data:
                raise Exception("RINEX文件解析失败")
            
            # 处理数据
            processed_data = self.data_processor.process(rinex_data)
            return processed_data
            
        except Exception as e:
            self.error_logger.error(f"RINEX文件处理失败: {e}")
            raise
    
    def _process_ee_to_ksrtcm(self, local_path):
        """
        EE.txt → 差分编码 → 4047 KSRTCM 消息文件。

        流程：
          1. 调用 DifferentialEncoder 对 EE.txt 差分编码，每颗卫星得到一段 binary
          2. 拼接所有卫星 binary 并加上 data_info 首字节
          3. 封装为 4047 KSRTCM 帧（超过 1019B 自动分帧，最多 16 帧）
          4. 保存到 epo_ksrtcm 输出目录

        Returns:
            dict: 处理统计信息（不进入 OutputManager 常规流程）
        """
        try:
            self.system_logger.info(f"[EPO-4047] 开始处理 EE.txt → KSRTCM: {local_path}")

            stats = self.epo_ksrtcm_processor.process_ee_file(
                ee_file    = str(local_path),
                output_dir = self._epo_ksrtcm_output_dir,
                data_info  = self._epo_ksrtcm_data_info,
            )

            self.system_logger.info(
                f"[EPO-4047] 处理完成: "
                f"卫星={stats['num_satellites']}, "
                f"帧数={stats['total_frames']}, "
                f"输出={stats['output_file']} ({stats['total_output_bytes']} B)"
            )
            return stats

        except Exception as e:
            self.error_logger.error(f"[EPO-4047] EE.txt 处理失败: {e}")
            raise
    
    def _process_rtcm_file(self, local_path):
        """处理RTCM文件（新流程）"""
        try:
            self.system_logger.info(f"使用RTCM直接处理流程: {local_path}")
            
            # 直接处理RTCM文件
            processed_data = self.rtcm_direct_processor.process_rtcm_file(local_path)
            
            # 输出统计信息
            stats = self.rtcm_direct_processor.get_statistics(processed_data)
            self.system_logger.info(f"RTCM处理统计: {stats}")
            
            return processed_data
            
        except Exception as e:
            self.error_logger.error(f"RTCM文件处理失败: {e}")
            raise
    
    def _force_check_directory(self):
        """强制检查指定目录（单次执行模式）"""
        try:
            self.system_logger.info(f"开始强制检查指定目录: {self.target_directory}")
            
            # 验证目录格式
            if not self._validate_directory_format(self.target_directory):
                raise Exception(f"目录格式错误，应为YYYYMMDDHH格式: {self.target_directory}")
            
            # 连接FTP服务器
            if not self.ftp_client.connect():
                raise Exception("FTP连接失败")
            
            # 检查指定目录是否存在
            if not self._check_directory_exists(self.target_directory):
                raise Exception(f"指定目录不存在: {self.target_directory}")
            
            # 构建目录信息
            dir_info = {
                'name': self.target_directory,
                'remote_path': f"{self.ftp_client.current_server['remote_path']}/{self.target_directory}",
                'target_file': self.ftp_client.get_target_file()
            }
            
            # 处理目录
            self._process_directory(dir_info)
            
            self.system_logger.info(f"指定目录处理完成: {self.target_directory}")
            
        except Exception as e:
            self.error_logger.error(f"强制检查指定目录失败: {e}")
            raise
        finally:
            # 断开FTP连接
            self.ftp_client.disconnect()
            self.running = False
    
    def _validate_directory_format(self, directory):
        """验证目录格式是否为YYYYMMDDHH"""
        try:
            if len(directory) != 10:
                return False
            
            # 尝试解析为日期时间
            from datetime import datetime
            datetime.strptime(directory, '%Y%m%d%H')
            return True
            
        except ValueError:
            return False
    
    def _check_directory_exists(self, directory):
        """检查指定目录是否存在于FTP服务器"""
        try:
            remote_path = f"{self.ftp_client.current_server['remote_path']}/{directory}"
            
            # 尝试切换到目录
            try:
                self.ftp_client.ftp.cwd(remote_path)
                self.system_logger.info(f"目录存在: {remote_path}")
                return True
            except Exception:
                self.system_logger.warning(f"目录不存在: {remote_path}")
                return False
                
        except Exception as e:
            self.error_logger.error(f"检查目录存在性失败: {e}")
            return False
    
    def _cleanup_temp_file(self, file_path):
        """清理临时文件"""
        try:
            if Path(file_path).exists():
                Path(file_path).unlink()
                self.system_logger.debug(f"已清理临时文件: {file_path}")
        except Exception as e:
            self.system_logger.warning(f"清理临时文件失败: {e}")
    
    def get_status(self):
        """获取调度器状态"""
        return {
            'running': self.running,
            'last_check_time': self.last_check_time,
            'error_count': self.error_count,
            'max_errors': self.max_errors
        }
    
    def force_check(self):
        """强制检查（用于测试）"""
        if not self.running:
            raise Exception("调度器未运行")
        
        self.system_logger.info("执行强制检查")
        self._check_and_process()
