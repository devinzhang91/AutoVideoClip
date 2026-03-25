# 剪映跨平台支持 - macOS & Windows

## 功能概述

pyJianYingDraft 库现已支持同时生成 macOS 和 Windows 两个平台的剪映草稿，通过配置参数可以灵活切换。

## 平台差异

### 1. 草稿文件名
- **macOS**: `draft_info.json`
- **Windows**: `draft_content.json`

### 2. 路径分隔符
- **macOS**: `/` (正斜杠)
- **Windows**: `\` (反斜杠)

### 3. 其他字段差异
未来可能扩展支持更多平台特定的字段和元数据格式。

## 使用方法

### 1. 配置文件设置

在 `config.json` 中配置目标平台：

```json
{
    "jianying": {
        "draft_folder": "/path/to/jianying/drafts",
        "platform": "macos"  // 或 "windows"
    }
}
```

**可选值:**
- `"macos"` - macOS 剪映（默认）
- `"windows"` - Windows 剪映

### 2. Web界面配置

1. 访问 http://localhost:5050
2. 点击右上角 ⚙️ 设置按钮
3. 在 "🔑 API密钥配置" tab 中找到 "剪映平台" 下拉菜单
4. 选择目标平台：
   - **macOS 剪映** - 适用于 macOS 系统的剪映专业版
   - **Windows 剪映** - 适用于 Windows 系统的剪映专业版

### 3. 代码示例

```python
import pyJianYingDraft as draft

# 方式1: 显式指定平台
platform = draft.Platform.WINDOWS  # 或 draft.Platform.MACOS
draft_folder = draft.DraftFolder(
    "/path/to/drafts",
    platform=platform
)

# 方式2: 使用默认平台（macOS）
draft_folder = draft.DraftFolder("/path/to/drafts")

# 创建草稿
script = draft_folder.create_draft(
    "my_draft",
    width=1080,
    height=1920,
    fps=30
)

# 添加轨道和素材...
script.save()  # 自动使用平台对应的文件名
```

### 4. 自动平台检测

```python
import pyJianYingDraft as draft

# 自动检测当前系统平台
platform = draft.Platform.auto_detect()
print(f"当前平台: {platform.value}")  # "macos" 或 "windows"

draft_folder = draft.DraftFolder("/path/to/drafts", platform=platform)
```

## API 参考

### Platform 枚举

```python
class Platform(Enum):
    MACOS = "macos"
    WINDOWS = "windows"
    
    @classmethod
    def auto_detect(cls) -> 'Platform':
        """自动检测当前平台"""
        
    def get_draft_filename(self) -> str:
        """获取草稿JSON文件名"""
        
    def get_path_separator(self) -> str:
        """获取路径分隔符"""
        
    def normalize_path(self, path: str) -> str:
        """将路径标准化为平台格式"""
```

### DraftFolder 构造函数

```python
def __init__(self, folder_path: str, platform: Optional[Platform] = None):
    """
    Args:
        folder_path: 剪映草稿文件夹路径
        platform: 目标平台，默认为 Platform.MACOS
    """
```

### ScriptFile 构造函数

```python
def __init__(self, width: int, height: int, fps: int, 
             maintrack_adsorb: bool, platform: Optional[Platform] = None):
    """
    Args:
        width: 视频宽度
        height: 视频高度
        fps: 帧率
        maintrack_adsorb: 主轨磁吸
        platform: 目标平台，默认为 Platform.MACOS
    """
```

## 兼容性说明

### 向后兼容

所有现有代码无需修改即可运行：
- 不传 `platform` 参数时，默认使用 `Platform.MACOS`
- 保持与旧版本 API 完全兼容

### 草稿读取

`DraftFolder.load_template()` 方法会自动尝试两种文件名：
1. 优先尝试 `draft_info.json` (macOS)
2. 回退到 `draft_content.json` (Windows)

这意味着可以在任何平台上读取任何平台生成的草稿。

## 实际应用场景

### 场景1: 跨平台团队协作

团队成员使用不同操作系统：
```python
# 团队成员A (macOS)
draft_folder = draft.DraftFolder("/path", platform=draft.Platform.MACOS)

# 团队成员B (Windows)
draft_folder = draft.DraftFolder("/path", platform=draft.Platform.WINDOWS)
```

### 场景2: 服务器批量生成

服务器根据用户请求生成不同平台的草稿：
```python
def generate_draft(user_platform: str):
    if user_platform == "windows":
        platform = draft.Platform.WINDOWS
    else:
        platform = draft.Platform.MACOS
    
    draft_folder = draft.DraftFolder("/tmp/drafts", platform=platform)
    # 生成草稿...
```

### 场景3: CI/CD 自动化

自动检测运行环境：
```python
platform = draft.Platform.auto_detect()
draft_folder = draft.DraftFolder("/output", platform=platform)
```

## 常见问题

### Q: 默认使用哪个平台？
A: 默认使用 macOS 平台 (`Platform.MACOS`)。

### Q: 可以在 Windows 上生成 macOS 草稿吗？
A: 可以！平台参数仅影响生成的草稿文件格式，与运行环境无关。

### Q: 现有代码需要修改吗？
A: 不需要。所有现有代码保持兼容，默认使用 macOS 格式。

### Q: 如何验证草稿平台？
A: 检查草稿文件夹中的 JSON 文件名：
- `draft_info.json` = macOS
- `draft_content.json` = Windows

### Q: 路径格式会自动转换吗？
A: 目前路径格式由用户指定。未来版本可能会添加自动转换功能。

## 更新日志

### 2026-01-20
- ✅ 新增 `Platform` 枚举类
- ✅ `DraftFolder` 支持 `platform` 参数
- ✅ `ScriptFile` 支持 `platform` 参数
- ✅ 自动平台检测功能
- ✅ Web界面支持平台选择
- ✅ 配置文件支持平台设置

## 示例代码

完整示例见 `demo.py`：

```python
import pyJianYingDraft as draft

# 创建 Windows 平台草稿
draft_folder = draft.DraftFolder(
    "output",
    platform=draft.Platform.WINDOWS
)

script = draft_folder.create_draft(
    "windows_draft",
    width=1920,
    height=1080,
    fps=30
)

# 添加视频轨道
script.add_track(draft.TrackType.video)

# 保存为 draft_content.json (Windows 格式)
script.save()
```

## 技术支持

如有问题或建议，请提交 Issue 或查看项目文档。
