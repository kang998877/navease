# -*- coding: utf-8 -*-
"""
输出管理器 - 保存处理后的数据
"""
import os
import json
import pickle
import shutil
import stat
import sys
from datetime import datetime
from pathlib import Path

# 尝试导入 utils 模块，如果失败则添加项目根目录到 sys.path
try:
    from utils.logger import get_processing_logger, get_error_logger
except ImportError:
    # 获取当前文件所在目录
    current_file = Path(__file__).resolve()
    # 项目根目录应该是 epo_data_engine 的父目录
    # 例如：/opt/epo_data_engine/core/output_manager.py -> /opt/epo_data_engine
    project_root = current_file.parent.parent
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))
    from utils.logger import get_processing_logger, get_error_logger

# 平台检测：判断是否为 Unix/Linux 系统
IS_UNIX = sys.platform != 'win32'

class OutputManager:
    """输出管理器"""
    
    def __init__(self, config):
        self.config = config
        self.logger = get_processing_logger()
        self.error_logger = get_error_logger()
        
        # 创建输出目录
        self._create_output_directories()
    
    def _create_output_directories(self):
        """创建输出目录"""
        try:
            output_path = Path(self.config['path'])
            backup_path = Path(self.config['backup_path'])
            
            output_path.mkdir(parents=True, exist_ok=True)
            backup_path.mkdir(parents=True, exist_ok=True)
            
            # 如果配置了发布路径，也创建发布路径目录
            publish_path = self.config.get('publish_path', '')
            if publish_path:
                Path(publish_path).mkdir(parents=True, exist_ok=True)
                self.logger.info(f"发布路径已创建: {publish_path}")
            
            self.logger.info(f"输出目录已创建: {output_path}")
            
        except Exception as e:
            self.error_logger.error(f"创建输出目录失败: {e}")
            raise
    
    def _create_output_subdirectory(self, processed_data):
        """
        创建基于文件夹名称和日期时间的子目录
        
        Args:
            processed_data: 处理后的数据，可能包含 source_folder 字段
            
        Returns:
            Path: 子目录路径
        """
        try:
            base_path = Path(self.config['path'])
            
            # 获取源文件夹名称
            source_folder = processed_data.get('source_folder', '')
            if not source_folder:
                # 尝试从文件路径中提取
                source_file = processed_data.get('source_file', '')
                if source_file:
                    source_folder = Path(source_file).parent.name
                else:
                    source_folder = 'unknown'
            
            # 获取当前日期时间
            timestamp = processed_data.get('timestamp', datetime.now())
            date_str = timestamp.strftime('%Y%m%d')
            time_str = timestamp.strftime('%H%M%S')
            
            # 生成子目录名称：{文件夹名}_{日期}_{时间}
            subdir_name = f"{source_folder}_{date_str}_{time_str}"
            subdir_path = base_path / subdir_name
            
            # 创建子目录
            subdir_path.mkdir(parents=True, exist_ok=True)
            
            self.logger.info(f"创建输出子目录: {subdir_path}")
            
            return subdir_path
            
        except Exception as e:
            self.error_logger.error(f"创建输出子目录失败: {e}")
            raise
    
    def _publish_to_path(self, source_dir):
        """
        将数据复制到发布路径
        
        Args:
            source_dir: 源目录路径（Path对象）
        """
        try:
            publish_path = Path(self.config.get('publish_path', ''))
            if not publish_path:
                return
            
            if not source_dir.exists():
                self.error_logger.error(f"源目录不存在: {source_dir}")
                return
            
            # 创建发布路径（如果不存在）
            publish_path.mkdir(parents=True, exist_ok=True)
            
            # 复制source_dir里的内容到publish_path，如果有同名文件存在则覆盖
            for item in source_dir.iterdir():
                dest_item = publish_path / item.name
                
                try:
                    if item.is_file():
                        # 如果目标文件存在，尝试删除或直接覆盖
                        if dest_item.exists():
                            try:
                                # 先尝试直接删除
                                dest_item.unlink()
                                self.logger.debug(f"删除已存在的文件: {dest_item}")
                            except PermissionError as pe:
                                # 如果删除失败（可能是其他用户创建的文件），尝试修改所有者或直接覆盖
                                self.logger.debug(f"无法删除目标文件 {dest_item}，尝试其他方法: {pe}")
                                if IS_UNIX:
                                    # Unix/Linux 系统：尝试修改文件所有者
                                    try:
                                        # 尝试获取当前用户ID和组ID
                                        current_uid = os.getuid()
                                        current_gid = os.getgid()
                                        # 尝试修改文件所有者（如果当前用户有权限）
                                        try:
                                            os.chown(dest_item, current_uid, current_gid)
                                            self.logger.debug(f"已修改文件所有者: {dest_item}")
                                            # 修改所有者后再次尝试删除
                                            dest_item.unlink()
                                        except (PermissionError, OSError) as chown_err:
                                            # 如果无法修改所有者，尝试直接覆盖（需要文件有写权限）
                                            self.logger.debug(f"无法修改文件所有者，尝试直接覆盖: {chown_err}")
                                            # 尝试修改文件权限为可写
                                            try:
                                                os.chmod(dest_item, 0o666)
                                            except:
                                                pass
                                            # 直接覆盖，不删除
                                            pass
                                    except Exception as e2:
                                        self.logger.warning(f"处理目标文件时出错: {dest_item}, 错误: {e2}")
                                        # 继续尝试直接覆盖
                                else:
                                    # Windows 系统：只尝试修改权限
                                    try:
                                        os.chmod(dest_item, 0o666)
                                    except:
                                        pass
                                    # 直接覆盖，不删除
                        
                        # 复制文件（如果文件已存在且有写权限，会直接覆盖）
                        try:
                            shutil.copy2(item, dest_item)
                            self.logger.debug(f"已复制文件: {item.name} -> {dest_item}")
                        except PermissionError as copy_err:
                            # 如果复制也失败，尝试先修改目标文件权限
                            if dest_item.exists():
                                try:
                                    os.chmod(dest_item, 0o666)
                                    shutil.copy2(item, dest_item)
                                    self.logger.debug(f"已复制文件（修改权限后）: {item.name} -> {dest_item}")
                                except Exception as e3:
                                    self.error_logger.error(f"复制文件失败: {item.name} -> {dest_item}, 错误: {e3}")
                                    # 检查文件所有者信息（仅 Unix/Linux 系统）
                                    if IS_UNIX:
                                        try:
                                            stat_info = dest_item.stat()
                                            import pwd
                                            file_owner = pwd.getpwuid(stat_info.st_uid).pw_name
                                            current_user = pwd.getpwuid(os.getuid()).pw_name
                                            self.error_logger.error(f"文件所有者: {file_owner}, 当前用户: {current_user}")
                                        except:
                                            pass
                                    raise
                            else:
                                raise
                        
                    elif item.is_dir():
                        # 复制目录，如果目标目录存在则先删除再复制
                        if dest_item.exists():
                            try:
                                shutil.rmtree(dest_item)
                                self.logger.debug(f"删除已存在的目录: {dest_item}")
                            except PermissionError as pe:
                                self.logger.debug(f"无法删除目标目录 {dest_item}，尝试修改权限和所有者: {pe}")
                                # 尝试修改权限和所有者后删除
                                try:
                                    if IS_UNIX:
                                        # Unix/Linux 系统：尝试修改所有者和权限
                                        current_uid = os.getuid()
                                        current_gid = os.getgid()
                                        for root, dirs, files in os.walk(dest_item):
                                            for d in dirs:
                                                dir_path = os.path.join(root, d)
                                                try:
                                                    os.chown(dir_path, current_uid, current_gid)
                                                    os.chmod(dir_path, stat.S_IRWXU | stat.S_IRWXG | stat.S_IRWXO)
                                                except:
                                                    pass
                                            for f in files:
                                                file_path = os.path.join(root, f)
                                                try:
                                                    os.chown(file_path, current_uid, current_gid)
                                                    os.chmod(file_path, stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IWGRP | stat.S_IROTH | stat.S_IWOTH)
                                                except:
                                                    pass
                                        # 最后修改目录本身的所有者
                                        try:
                                            os.chown(dest_item, current_uid, current_gid)
                                            os.chmod(dest_item, stat.S_IRWXU | stat.S_IRWXG | stat.S_IRWXO)
                                        except:
                                            pass
                                    else:
                                        # Windows 系统：只尝试修改权限
                                        for root, dirs, files in os.walk(dest_item):
                                            for d in dirs:
                                                dir_path = os.path.join(root, d)
                                                try:
                                                    os.chmod(dir_path, stat.S_IRWXU | stat.S_IRWXG | stat.S_IRWXO)
                                                except:
                                                    pass
                                            for f in files:
                                                file_path = os.path.join(root, f)
                                                try:
                                                    os.chmod(file_path, stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IWGRP | stat.S_IROTH | stat.S_IWOTH)
                                                except:
                                                    pass
                                        try:
                                            os.chmod(dest_item, stat.S_IRWXU | stat.S_IRWXG | stat.S_IRWXO)
                                        except:
                                            pass
                                    shutil.rmtree(dest_item)
                                    self.logger.debug(f"已删除目录（修改权限后）: {dest_item}")
                                except Exception as e2:
                                    self.error_logger.error(f"删除目标目录失败: {dest_item}, 错误: {e2}")
                                    raise
                        
                        shutil.copytree(item, dest_item)
                        self.logger.debug(f"已复制目录: {item.name} -> {dest_item}")
                        
                except PermissionError as pe:
                    self.error_logger.error(f"复制 {item.name} 到 {dest_item} 时权限不足: {pe}")
                    # 检查目标路径的权限
                    if not os.access(publish_path, os.W_OK):
                        self.error_logger.error(f"发布路径 {publish_path} 没有写权限")
                    raise
                except Exception as e:
                    self.error_logger.error(f"复制 {item.name} 到 {dest_item} 失败: {e}")
                    raise
            
            self.logger.info(f"数据已发布到: {publish_path}")
            
        except Exception as e:
            self.error_logger.error(f"发布数据到路径失败: {e}")
            raise
    
    def save(self, processed_data):
        """保存处理后的数据"""
        try:
            self.logger.info("开始保存处理后的数据")
            
            # 创建基于文件夹名称和日期时间的子目录
            subdir_path = self._create_output_subdirectory(processed_data)
            
            # 检查是否为RTCM直接处理的数据
            if processed_data.get('data_source') == 'RTCM':
                self._save_rtcm_direct_format(processed_data, subdir_path)
            else:
                # 原有逻辑
                if self.config['format'] == 'epo':
                    self._save_epo_format(processed_data, subdir_path)
                elif self.config['format'] == 'rtcm3':
                    self._save_rtcm3_format(processed_data, subdir_path)
                elif self.config['format'] == 'json':
                    self._save_json_format(processed_data, subdir_path)
                else:
                    raise ValueError(f"不支持的输出格式: {self.config['format']}")
            
            # 保存到数据库（如果启用）
            if self.config['database']['enabled']:
                self._save_to_database(processed_data)
            
            # 如果配置了发布路径，则复制数据到发布路径
            if self.config.get('publish_path'):
                self._publish_to_path(subdir_path)
            
            self.logger.info("数据保存完成")
            
        except Exception as e:
            self.error_logger.error(f"保存数据失败: {e}")
            raise
    
    def _save_epo_format(self, processed_data, output_path):
        """保存为EPO格式（与NtripProcessorEPO兼容）"""
        try:
            timestamp = processed_data['timestamp']
            date_str = timestamp.strftime('%Y%m%d')
            time_str = timestamp.strftime('%H%M%S')
            
            # 为每个系统创建文件
            for system, system_data in processed_data['systems'].items():
                filename = f"{system.lower()}_{date_str}_{time_str}.epo"
                filepath = output_path / filename
                
                # 创建EPO文件内容
                epo_content = self._create_epo_content(system, system_data, processed_data['rtcm_messages'])
                
                # 保存文件
                with open(filepath, 'w', encoding='utf-8') as f:
                    f.write(epo_content)
                
                self.logger.info(f"EPO文件已保存: {filepath}")
            
            # 创建汇总文件
            summary_filename = f"summary_{date_str}_{time_str}.epo"
            summary_filepath = output_path / summary_filename
            
            summary_content = self._create_summary_content(processed_data)
            with open(summary_filepath, 'w', encoding='utf-8') as f:
                f.write(summary_content)
            
            self.logger.info(f"汇总文件已保存: {summary_filepath}")
            
        except Exception as e:
            self.error_logger.error(f"保存EPO格式失败: {e}")
            raise
    
    def _create_epo_content(self, system, system_data, rtcm_messages):
        """创建EPO文件内容"""
        content = []
        
        # 文件头
        content.append(f"# EPO Data Engine - {system} System")
        content.append(f"# Generated at: {datetime.now().isoformat()}")
        content.append(f"# Satellite count: {system_data['satellite_count']}")
        content.append("#")
        
        # 系统信息
        content.append(f"SYSTEM={system}")
        content.append(f"COUNT={system_data['satellite_count']}")
        content.append("")
        
        # 卫星数据
        for sat_id, ephemeris in system_data['satellites'].items():
            content.append(f"SATELLITE={sat_id}")
            content.append(f"TIME={ephemeris['time'].isoformat()}")
            content.append(f"PRN={sat_id[1:]}")
            content.append(f"WEEK={int(ephemeris.get('week_no', 0))}")
            content.append(f"TOE={ephemeris.get('toe', 0)}")
            content.append(f"SQRT_A={ephemeris.get('sqrt_a', 0)}")
            content.append(f"E={ephemeris.get('e', 0)}")
            content.append(f"I0={ephemeris.get('i0', 0)}")
            content.append(f"OMEGA0={ephemeris.get('omega0', 0)}")
            content.append(f"OMEGA={ephemeris.get('omega', 0)}")
            content.append(f"M0={ephemeris.get('m0', 0)}")
            content.append(f"DELTA_N={ephemeris.get('delta_n', 0)}")
            content.append(f"OMEGA_DOT={ephemeris.get('omega_dot', 0)}")
            content.append(f"CUC={ephemeris.get('cuc', 0)}")
            content.append(f"CUS={ephemeris.get('cus', 0)}")
            content.append(f"CRC={ephemeris.get('crc', 0)}")
            content.append(f"CRS={ephemeris.get('crs', 0)}")
            content.append(f"CIC={ephemeris.get('cic', 0)}")
            content.append(f"CIS={ephemeris.get('cis', 0)}")
            content.append(f"TGD={ephemeris.get('tgd', 0)}")
            content.append(f"IODC={int(ephemeris.get('iodc', 0))}")
            content.append(f"IODE={int(ephemeris.get('iode', 0))}")
            content.append(f"SV_CLOCK_BIAS={ephemeris.get('sv_clock_bias', 0)}")
            content.append(f"SV_CLOCK_DRIFT={ephemeris.get('sv_clock_drift', 0)}")
            content.append(f"SV_CLOCK_DRIFT_RATE={ephemeris.get('sv_clock_drift_rate', 0)}")
            content.append("")
        
        return "\n".join(content)
    
    def _create_summary_content(self, processed_data):
        """创建汇总文件内容"""
        content = []
        
        # 文件头
        content.append("# EPO Data Engine - Summary")
        content.append(f"# Generated at: {processed_data['timestamp'].isoformat()}")
        content.append(f"# Total systems: {len(processed_data['systems'])}")
        content.append(f"# Total RTCM messages: {len(processed_data['rtcm_messages'])}")
        content.append("#")
        
        # 系统汇总
        for system, system_data in processed_data['systems'].items():
            content.append(f"SYSTEM={system}")
            content.append(f"SATELLITE_COUNT={system_data['satellite_count']}")
            content.append("")
        
        # RTCM消息汇总
        content.append("# RTCM Messages")
        for msg in processed_data['rtcm_messages']:
            content.append(f"RTCM_TYPE={msg['type']}")
            content.append(f"SYSTEM={msg['system']}")
            content.append(f"SATELLITE={msg['satellite']}")
            content.append(f"TIMESTAMP={msg['timestamp'].isoformat()}")
            content.append("")
        
        return "\n".join(content)
    
    def _save_rtcm3_format(self, processed_data, output_path):
        """保存为RTCM3格式"""
        try:
            timestamp = processed_data['timestamp']
            date_str = timestamp.strftime('%Y%m%d')
            time_str = timestamp.strftime('%H%M%S')
            
            # 创建RTCM3二进制文件
            filename = f"rtcm3_{date_str}_{time_str}.rtcm3"
            filepath = output_path / filename
            
            # 这里需要调用RTKLIB编码RTCM3消息
            # 暂时保存为文本格式
            with open(filepath, 'w', encoding='utf-8') as f:
                f.write("# RTCM3 Messages\n")
                for msg in processed_data['rtcm_messages']:
                    f.write(f"Type: {msg['type']}, System: {msg['system']}, Satellite: {msg['satellite']}\n")
            
            self.logger.info(f"RTCM3文件已保存: {filepath}")
            
        except Exception as e:
            self.error_logger.error(f"保存RTCM3格式失败: {e}")
            raise
    
    def _save_json_format(self, processed_data, output_path):
        """保存为JSON格式"""
        try:
            timestamp = processed_data['timestamp']
            date_str = timestamp.strftime('%Y%m%d')
            time_str = timestamp.strftime('%H%M%S')
            
            filename = f"data_{date_str}_{time_str}.json"
            filepath = output_path / filename
            
            # 转换数据为JSON可序列化格式
            json_data = self._convert_to_json_serializable(processed_data)
            
            with open(filepath, 'w', encoding='utf-8') as f:
                json.dump(json_data, f, indent=2, ensure_ascii=False)
            
            self.logger.info(f"JSON文件已保存: {filepath}")
            
        except Exception as e:
            self.error_logger.error(f"保存JSON格式失败: {e}")
            raise
    
    def _convert_to_json_serializable(self, data):
        """转换数据为JSON可序列化格式"""
        if isinstance(data, datetime):
            return data.isoformat()
        elif isinstance(data, dict):
            return {k: self._convert_to_json_serializable(v) for k, v in data.items()}
        elif isinstance(data, list):
            return [self._convert_to_json_serializable(item) for item in data]
        else:
            return data
    
    def _save_to_database(self, processed_data):
        """保存到数据库（预留接口）"""
        try:
            # TODO: 实现数据库保存功能
            self.logger.info("数据库保存功能待实现")
            
        except Exception as e:
            self.error_logger.error(f"保存到数据库失败: {e}")
            raise
    
    def cleanup_old_files(self):
        """清理旧文件"""
        try:
            output_path = Path(self.config['path'])
            max_files = self.config.get('max_files', 100)
            
            # 获取所有文件并按时间排序
            files = list(output_path.glob('*'))
            files.sort(key=lambda x: x.stat().st_mtime, reverse=True)
            
            # 删除超出限制的文件
            if len(files) > max_files:
                for file in files[max_files:]:
                    file.unlink()
                    self.logger.info(f"已删除旧文件: {file}")
            
        except Exception as e:
            self.error_logger.error(f"清理旧文件失败: {e}")
    
    def _save_rtcm_direct_format(self, processed_data, output_path):
        """保存RTCM直接处理的数据，格式与NtripProcessorEPO完全一致"""
        try:
            self.logger.info("保存RTCM直接处理数据，使用NtripProcessorEPO兼容格式")
            
            # 1. 保存原始RTCM数据
            self._save_original_rtcm_data(processed_data, output_path)
            
            # 2. 按系统和卫星保存分离文件（Y{sys}_S{sat}.bin格式）
            self._save_satellite_binary_files(processed_data, output_path)
            
            # 3. 生成索引文件（index.bin和index.json）
            self._save_index_files(processed_data, output_path)
            
            self.logger.info("RTCM直接处理数据保存完成")
            
            # 4. 发布到 AGNSS 服务（如果启用）
            try:
                from config import AGNSS_SERVICE_CONFIG
                if AGNSS_SERVICE_CONFIG.get('enabled', False):
                    self._publish_to_agnss_service(processed_data, output_path)
            except Exception as e:
                self.error_logger.error(f"发布到 AGNSS 服务失败（不影响主流程）: {e}")
            
        except Exception as e:
            self.error_logger.error(f"保存RTCM直接格式失败: {e}")
            raise
    
    def _save_original_rtcm_data(self, processed_data, output_path):
        """保存原始RTCM数据"""
        try:
            original_file = output_path / "original.bin"
            
            with open(original_file, 'wb') as f:
                f.write(processed_data['original_data'])
            
            self.logger.info(f"原始RTCM数据已保存: {original_file} ({len(processed_data['original_data'])} 字节)")
            
        except Exception as e:
            self.error_logger.error(f"保存原始RTCM数据失败: {e}")
            raise
    
    def _save_satellite_binary_files(self, processed_data, output_path):
        """保存卫星二进制文件，格式：Y{sys}_S{sat}.bin"""
        try:
            saved_files = []
            
            for filename, data in processed_data['satellite_files'].items():
                filepath = output_path / filename
                
                with open(filepath, 'wb') as f:
                    f.write(data)
                
                saved_files.append({
                    'filename': filename,
                    'path': str(filepath),
                    'size': len(data)
                })
                
                self.logger.debug(f"卫星文件已保存: {filename} ({len(data)} 字节)")
            
            self.logger.info(f"共保存 {len(saved_files)} 个卫星文件")
            
        except Exception as e:
            self.error_logger.error(f"保存卫星文件失败: {e}")
            raise
    
    def _save_index_files(self, processed_data, output_path):
        """生成并保存索引文件（与NtripProcessorEPO格式一致）"""
        try:
            # 1. 保存二进制索引文件 (index.bin)
            self._save_binary_index(processed_data, output_path)
            
            # 2. 保存JSON索引文件 (index.json)
            self._save_json_index(processed_data, output_path)
            
        except Exception as e:
            self.error_logger.error(f"保存索引文件失败: {e}")
            raise
    
    def _save_binary_index(self, processed_data, output_path):
        """保存二进制索引文件（与NtripProcessorEPO的IndexNode格式一致）"""
        try:
            import struct
            
            index_file = output_path / "index.bin"
            index_data = processed_data['index_data']
            
            with open(index_file, 'wb') as f:
                for item in index_data:
                    # IndexNode结构：sys(1字节) + prn(1字节)
                    f.write(struct.pack('BB', item['sys'], item['prn']))
            
            self.logger.info(f"二进制索引文件已保存: {index_file} ({len(index_data)} 条记录)")
            
        except Exception as e:
            self.error_logger.error(f"保存二进制索引失败: {e}")
            raise
    
    def _save_json_index(self, processed_data, output_path):
        """保存JSON索引文件（与NtripProcessorEPO格式一致）"""
        try:
            import json
            
            index_file = output_path / "index.json"
            
            # 构建JSON索引数据
            json_data = {                
                "data_time": processed_data['timestamp'].strftime("%Y-%m-%d %H:%M:%S"),
                "gen_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "index": []
            }
            
            for item in processed_data['index_data']:
                json_data["index"].append({
                    "sys": item['sys'],
                    "prn": item['prn'],
                    "size": item['size'],
                    "file": f"/home/chris/tmp/{item['filename']}"
                })
            
            with open(index_file, 'w', encoding='utf-8') as f:
                json.dump(json_data, f, indent=2, ensure_ascii=False)
            
            self.logger.info(f"JSON索引文件已保存: {index_file}")
            
        except Exception as e:
            self.error_logger.error(f"保存JSON索引失败: {e}")
            raise
    
    def _publish_to_agnss_service(self, processed_data, output_path):
        """
        将 EPO 数据发布到 AGNSS 服务
        
        Args:
            processed_data: 处理后的数据
            output_path: 输出路径
        """
        try:
            import requests
            import base64
            import json
            from pathlib import Path
            from datetime import datetime
            from config import AGNSS_SERVICE_CONFIG
            
            self.logger.info("开始发布 EPO 数据到 AGNSS 服务...")
            
            # 1. 读取索引文件
            index_file = output_path / "index.bin"
            if not index_file.exists():
                self.error_logger.error(f"索引文件不存在: {index_file}")
                return
            
            with open(index_file, 'rb') as f:
                index_data = f.read()
            
            # 2. 读取所有卫星文件
            satellites = []
            for filename, data in processed_data['satellite_files'].items():
                # 解析文件名：Y{sys}_S{prn}.bin
                try:
                    parts = filename.replace('.bin', '').split('_')
                    sys = int(parts[0][1:])  # Y1 -> 1
                    prn = int(parts[1][1:])  # S19 -> 19
                    
                    satellites.append({
                        'sys': sys,
                        'prn': prn,
                        'data': base64.b64encode(data).decode('utf-8'),
                        'size': len(data)
                    })
                except Exception as e:
                    self.error_logger.error(f"解析卫星文件名失败: {filename}, 错误: {e}")
                    continue
            
            if not satellites:
                self.error_logger.error("没有可用的卫星数据")
                return
            
            # 3. 构建请求
            request_data = {
                'source': 'epo_data_engine',
                'sourceFolder': processed_data.get('source_folder', ''),
                'dataTime': processed_data['timestamp'].strftime('%Y-%m-%d %H:%M:%S'),
                'genTime': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                'indexData': base64.b64encode(index_data).decode('utf-8'),
                'satellites': satellites,
                'checksum': self._calculate_checksum(processed_data)
            }
            
            # 4. 发送请求（带重试）
            agnss_url = AGNSS_SERVICE_CONFIG.get('url', 'http://localhost:8080')
            api_url = f"{agnss_url}/api/v1/data/epo/batch-update"
            timeout = AGNSS_SERVICE_CONFIG.get('timeout', 60)
            retry_count = AGNSS_SERVICE_CONFIG.get('retry_count', 3)
            retry_delay = AGNSS_SERVICE_CONFIG.get('retry_delay', 5)
            
            self.logger.info(f"发送 EPO 数据到 AGNSS 服务: {api_url}")
            self.logger.info(f"卫星数量: {len(satellites)}, 索引大小: {len(index_data)} 字节")
            
            last_error = None
            for attempt in range(retry_count):
                try:
                    response = requests.post(
                        api_url,
                        json=request_data,
                        headers={'Content-Type': 'application/json'},
                        timeout=timeout
                    )
                    
                    # 5. 处理响应
                    if response.status_code == 200:
                        result = response.json()
                        if result.get('success'):
                            self.logger.info(f"✅ EPO 数据发布成功: transactionId={result.get('transactionId')}, "
                                           f"satellites={result.get('updatedSatellites')}, "
                                           f"time={result.get('processingTimeMs')}ms")
                            return  # 成功，退出
                        else:
                            self.error_logger.error(f"❌ EPO 数据发布失败: {result.get('message')}")
                            last_error = result.get('message')
                    else:
                        error_msg = f"HTTP {response.status_code}: {response.text}"
                        self.error_logger.error(f"❌ EPO 数据发布失败: {error_msg}")
                        last_error = error_msg
                    
                    # 如果不是最后一次尝试，等待后重试
                    if attempt < retry_count - 1:
                        import time
                        self.logger.info(f"等待 {retry_delay} 秒后重试... (尝试 {attempt + 1}/{retry_count})")
                        time.sleep(retry_delay)
                    
                except requests.exceptions.Timeout:
                    error_msg = f"请求超时 (timeout={timeout}s)"
                    self.error_logger.error(f"❌ {error_msg}")
                    last_error = error_msg
                    if attempt < retry_count - 1:
                        import time
                        self.logger.info(f"等待 {retry_delay} 秒后重试... (尝试 {attempt + 1}/{retry_count})")
                        time.sleep(retry_delay)
                        
                except requests.exceptions.ConnectionError as e:
                    error_msg = f"连接失败: {e}"
                    self.error_logger.error(f"❌ {error_msg}")
                    last_error = error_msg
                    if attempt < retry_count - 1:
                        import time
                        self.logger.info(f"等待 {retry_delay} 秒后重试... (尝试 {attempt + 1}/{retry_count})")
                        time.sleep(retry_delay)
                        
                except Exception as e:
                    error_msg = f"未知错误: {e}"
                    self.error_logger.error(f"❌ {error_msg}")
                    last_error = error_msg
                    if attempt < retry_count - 1:
                        import time
                        self.logger.info(f"等待 {retry_delay} 秒后重试... (尝试 {attempt + 1}/{retry_count})")
                        time.sleep(retry_delay)
            
            # 所有重试都失败
            self.error_logger.error(f"❌ EPO 数据发布失败，已重试 {retry_count} 次，最后错误: {last_error}")
            
        except Exception as e:
            self.error_logger.error(f"发布 EPO 数据到 AGNSS 服务失败: {e}")
            import traceback
            self.error_logger.error(traceback.format_exc())
    
    def _calculate_checksum(self, processed_data):
        """计算数据校验和"""
        try:
            import hashlib
            
            # 使用时间戳和卫星数量计算简单校验和
            checksum_data = f"{processed_data['timestamp']}{len(processed_data['satellite_files'])}"
            return hashlib.md5(checksum_data.encode()).hexdigest()
        except Exception as e:
            self.error_logger.error(f"计算校验和失败: {e}")
            return ""


def test_publish_to_path(src_folder, des_folder):
    """
    测试 _publish_to_path 方法
    
    Args:
        src_folder: 源文件夹路径
        des_folder: 目标文件夹路径（发布路径）
    """
    
    print(f"开始测试 _publish_to_path")
    print(f"源文件夹: {src_folder}")
    print(f"目标文件夹: {des_folder}")
    print("-" * 60)
    
    # 创建测试配置
    test_config = {
        'path': './test_output',
        'backup_path': './test_backup',
        'publish_path': des_folder
    }
    
    # 创建 OutputManager 实例
    try:
        output_manager = OutputManager(test_config)
    except Exception as e:
        print(f"创建 OutputManager 失败: {e}")
        return
    
    # 确保源文件夹存在
    src_path = Path(src_folder)
    if not src_path.exists():
        print(f"错误: 源文件夹不存在: {src_folder}")
        print("请先创建源文件夹并添加测试文件")
        return
    
    if not src_path.is_dir():
        print(f"错误: 源路径不是文件夹: {src_folder}")
        return
    
    # 检查源文件夹是否有内容
    items = list(src_path.iterdir())
    if not items:
        print(f"警告: 源文件夹为空: {src_folder}")
        print("建议在源文件夹中添加一些测试文件")
    
    print(f"源文件夹内容:")
    for item in items:
        if item.is_file():
            print(f"  文件: {item.name} ({item.stat().st_size} 字节)")
        elif item.is_dir():
            print(f"  目录: {item.name}")
    print("-" * 60)
    
    # 检查目标文件夹的初始状态
    des_path = Path(des_folder)
    if des_path.exists():
        existing_items = list(des_path.iterdir())
        if existing_items:
            print(f"目标文件夹已存在，包含 {len(existing_items)} 个项目:")
            for item in existing_items[:5]:  # 只显示前5个
                print(f"  {item.name}")
            if len(existing_items) > 5:
                print(f"  ... 还有 {len(existing_items) - 5} 个项目")
        else:
            print("目标文件夹存在但为空")
    else:
        print("目标文件夹不存在，将被创建")
    print("-" * 60)
    
    # 执行测试
    try:
        print("开始执行 _publish_to_path...")
        output_manager._publish_to_path(src_path)
        print("✓ _publish_to_path 执行成功")
    except Exception as e:
        print(f"✗ _publish_to_path 执行失败: {e}")
        import traceback
        traceback.print_exc()
        return
    
    # 验证结果
    print("-" * 60)
    print("验证结果:")
    if des_path.exists():
        copied_items = list(des_path.iterdir())
        print(f"目标文件夹现在包含 {len(copied_items)} 个项目:")
        for item in copied_items:
            if item.is_file():
                size = item.stat().st_size
                # 检查源文件夹中是否有同名文件
                src_file = src_path / item.name
                if src_file.exists() and src_file.is_file():
                    src_size = src_file.stat().st_size
                    status = "✓" if size == src_size else "⚠"
                    print(f"  {status} 文件: {item.name} ({size} 字节)")
                else:
                    print(f"  ? 文件: {item.name} ({size} 字节) [源文件夹中不存在]")
            elif item.is_dir():
                print(f"  ✓ 目录: {item.name}")
        
        # 检查源文件夹中的所有文件是否都被复制
        print("\n完整性检查:")
        all_copied = True
        for item in items:
            if item.is_file():
                dest_file = des_path / item.name
                if dest_file.exists():
                    print(f"  ✓ {item.name} 已复制")
                else:
                    print(f"  ✗ {item.name} 未复制")
                    all_copied = False
            elif item.is_dir():
                dest_dir = des_path / item.name
                if dest_dir.exists():
                    print(f"  ✓ {item.name}/ 已复制")
                else:
                    print(f"  ✗ {item.name}/ 未复制")
                    all_copied = False
        
        if all_copied:
            print("\n✓ 所有项目都已成功复制")
        else:
            print("\n⚠ 部分项目未成功复制")
    else:
        print("✗ 目标文件夹不存在，复制可能失败")
    
    print("-" * 60)
    print("测试完成")


if __name__ == '__main__':
    import argparse
    
    parser = argparse.ArgumentParser(description='测试 _publish_to_path 方法')
    parser.add_argument('src_folder', help='源文件夹路径')
    parser.add_argument('des_folder', help='目标文件夹路径（发布路径）')
    
    args = parser.parse_args()
    
    test_publish_to_path(args.src_folder, args.des_folder)
