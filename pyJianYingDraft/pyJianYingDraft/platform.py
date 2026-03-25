"""平台相关常量和枚举"""

from enum import Enum
import sys


class Platform(Enum):
    """剪映支持的平台类型"""
    MACOS = "macos"
    WINDOWS = "windows"
    
    @classmethod
    def auto_detect(cls) -> 'Platform':
        """自动检测当前平台"""
        if sys.platform == 'darwin':
            return cls.MACOS
        elif sys.platform == 'win32':
            return cls.WINDOWS
        else:
            # 默认使用 macOS 格式
            return cls.MACOS
    
    def get_draft_filename(self) -> str:
        """获取草稿JSON文件名"""
        if self == Platform.MACOS:
            return "draft_info.json"
        else:  # Windows
            return "draft_content.json"
    
    def get_path_separator(self) -> str:
        """获取路径分隔符"""
        if self == Platform.MACOS:
            return "/"
        else:  # Windows
            return "\\\\"
    
    def normalize_path(self, path: str) -> str:
        """将路径标准化为平台格式"""
        if self == Platform.MACOS:
            return path.replace("\\", "/")
        else:  # Windows
            return path.replace("/", "\\")


# 保持向后兼容：文件名列表按优先级排序
DRAFT_JSON_FILENAMES = ("draft_info.json", "draft_content.json")
