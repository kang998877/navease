# -*- coding: utf-8 -*-
"""
状态管理器 - 管理本地状态记录
"""
import os
import json
from datetime import datetime
from pathlib import Path
from utils.logger import get_system_logger, get_error_logger

class StateManager:
    """状态管理器"""
    
    def __init__(self, state_file):
        self.state_file = Path(state_file)
        self.logger = get_system_logger()
        self.error_logger = get_error_logger()
        
        # 确保状态目录存在
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        
        # 加载状态
        self.state = self._load_state()
    
    def _load_state(self):
        """加载状态文件"""
        try:
            if self.state_file.exists():
                with open(self.state_file, 'r', encoding='utf-8') as f:
                    state = json.load(f)
                self.logger.info(f"状态文件加载成功: {self.state_file}")
                return state
            else:
                # 创建默认状态
                default_state = {
                    'last_check_time': None,
                    'last_processed_directory': None,
                    'last_processed_time': None,
                    'processed_directories': [],
                    'version': '1.0'
                }
                self._save_state(default_state)
                return default_state
                
        except Exception as e:
            self.error_logger.error(f"加载状态文件失败: {e}")
            return {
                'last_check_time': None,
                'last_processed_directory': None,
                'last_processed_time': None,
                'processed_directories': [],
                'version': '1.0'
            }
    
    def _save_state(self, state=None):
        """保存状态文件"""
        try:
            if state is None:
                state = self.state
            
            with open(self.state_file, 'w', encoding='utf-8') as f:
                json.dump(state, f, indent=2, ensure_ascii=False)
            
            self.logger.debug(f"状态文件保存成功: {self.state_file}")
            
        except Exception as e:
            self.error_logger.error(f"保存状态文件失败: {e}")
    
    def get_last_processed_directory(self):
        """获取最后处理的目录"""
        return self.state.get('last_processed_directory')
    
    def get_last_processed_time(self):
        """获取最后处理时间"""
        last_time = self.state.get('last_processed_time')
        if last_time:
            return datetime.fromisoformat(last_time)
        return None
    
    def update_last_check_time(self):
        """更新最后检查时间"""
        self.state['last_check_time'] = datetime.now().isoformat()
        self._save_state()
    
    def update_processed_directory(self, dir_name, dir_time):
        """更新已处理目录"""
        self.state['last_processed_directory'] = dir_name
        self.state['last_processed_time'] = dir_time.isoformat()
        
        # 添加到已处理目录列表（保持最近100个）
        processed_dirs = self.state.get('processed_directories', [])
        if dir_name not in processed_dirs:
            processed_dirs.append(dir_name)
            # 保持最近100个目录
            if len(processed_dirs) > 100:
                processed_dirs = processed_dirs[-100:]
            self.state['processed_directories'] = processed_dirs
        
        self._save_state()
        self.logger.info(f"更新已处理目录: {dir_name} ({dir_time})")
    
    def update_processed_directory_by_name(self, dir_name):
        """更新已处理目录（基于目录名）"""
        self.state['last_processed_directory'] = dir_name
        self.state['last_processed_time'] = datetime.now().isoformat()
        
        # 添加到已处理目录列表（保持最近100个）
        processed_dirs = self.state.get('processed_directories', [])
        if dir_name not in processed_dirs:
            processed_dirs.append(dir_name)
            # 保持最近100个目录
            if len(processed_dirs) > 100:
                processed_dirs = processed_dirs[-100:]
            self.state['processed_directories'] = processed_dirs
        
        self._save_state()
        self.logger.info(f"更新已处理目录: {dir_name}")
    
    def is_directory_processed(self, dir_name):
        """检查目录是否已处理"""
        return dir_name in self.state.get('processed_directories', [])
    
    def get_latest_directory_info(self):
        """获取最新目录信息"""
        return {
            'directory': self.state.get('last_processed_directory'),
            'time': self.state.get('last_processed_time'),
            'check_time': self.state.get('last_check_time')
        }
    
    def should_process_directory(self, dir_name, dir_time):
        """判断是否应该处理目录"""
        try:
            # 检查是否已处理过
            if self.is_directory_processed(dir_name):
                self.logger.debug(f"目录已处理过: {dir_name}")
                return False
            
            # 获取最后处理时间
            last_processed_time = self.get_last_processed_time()
            if last_processed_time is None:
                # 第一次运行，处理最新目录
                self.logger.info(f"首次运行，处理目录: {dir_name}")
                return True
            
            # 比较时间，只处理更新的目录
            if dir_time > last_processed_time:
                self.logger.info(f"发现新目录: {dir_name} (时间: {dir_time})")
                return True
            else:
                self.logger.debug(f"目录时间不新: {dir_name} (时间: {dir_time})")
                return False
                
        except Exception as e:
            self.error_logger.error(f"判断目录处理失败: {e}")
            return False
    
    def should_process_directory_by_name(self, dir_name):
        """判断是否应该处理目录（基于目录名比较）"""
        try:
            # 检查是否已处理过
            if self.is_directory_processed(dir_name):
                self.logger.debug(f"目录已处理过: {dir_name}")
                return False
            
            # 首次运行，处理第一个目录
            if not self.state.get('last_processed_directory'):
                self.logger.info(f"首次运行，处理目录: {dir_name}")
                return True
            
            # 基于目录名比较（YYYYMMDDHH格式天然按时间排序）
            last_processed = self.state.get('last_processed_directory')
            if last_processed:
                if dir_name <= last_processed:
                    self.logger.debug(f"目录名未更新: {dir_name} <= {last_processed}")
                    return False
            
            self.logger.info(f"目录需要处理: {dir_name}")
            return True
            
        except Exception as e:
            self.logger.error(f"判断目录处理状态失败: {e}")
            return True  # 出错时默认处理
    
    def cleanup_old_records(self, days=30):
        """清理旧记录"""
        try:
            cutoff_time = datetime.now() - timedelta(days=days)
            cutoff_iso = cutoff_time.isoformat()
            
            # 清理旧的已处理目录记录
            processed_dirs = self.state.get('processed_directories', [])
            original_count = len(processed_dirs)
            
            # 这里可以根据实际需求实现清理逻辑
            # 暂时保持简单，只清理超过100个的记录
            if len(processed_dirs) > 100:
                self.state['processed_directories'] = processed_dirs[-100:]
                self._save_state()
                self.logger.info(f"清理旧记录: {original_count} -> {len(self.state['processed_directories'])}")
            
        except Exception as e:
            self.error_logger.error(f"清理旧记录失败: {e}")
