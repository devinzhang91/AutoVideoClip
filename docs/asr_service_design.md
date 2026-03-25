# ASR服务设计（含火山ASR支持）

## ASR提供商对比

| 特性 | FunASR (本地) | 火山ASR (云端) |
|------|--------------|---------------|
| **部署方式** | 本地运行，需要GPU/CPU资源 | 云端API调用 |
| **音频来源** | 本地文件路径 | 需要公网可访问的URL |
| **响应方式** | 同步返回结果 | 异步：提交任务 → 轮询查询 |
| **网络依赖** | 无（纯本地） | 需要稳定的网络连接 |
| **费用** | 免费（自建成本） | 按调用量计费 |
| **中文效果** | 良好 | 优秀（豆包大模型） |
| **附加功能** | 基础识别 | ITN、顺滑、情绪检测、性别检测等 |

## 关键设计问题

### 问题1：火山ASR的音频URL来源

火山ASR要求音频必须通过**公网可访问的URL**提交，而FunASR可以直接读取本地文件。

**可选方案**：

**方案A：统一使用本地ASR（FunASR）**
- 优点：实现简单，无需处理URL问题
- 缺点：无法使用火山ASR的高质量识别

**方案B：火山ASR时上传到临时存储**
- 流程：本地音频 → 上传到阿里云OSS/腾讯云COS/火山自己的存储 → 获取URL → 提交ASR
- 优点：可以使用火山ASR
- 缺点：增加复杂度和成本，需要配置对象存储

**方案C：用户自行提供音频URL**
- 流程：用户直接提供音频URL（如已存储在OSS的视频）
- 优点：最简单
- 缺点：适用场景有限，用户必须先把视频传到云端

**推荐方案B**，但需要确认：
- 是否接受增加对象存储的依赖？
- 是否有现成的OSS/COS账号？

### 问题2：轮询策略

火山ASR是异步模式：
1. 提交任务 → 获取任务ID
2. 轮询查询结果直到完成

**轮询参数设计**：
```python
{
    "initial_interval": 1.0,      # 首次查询等待时间（秒）
    "max_interval": 5.0,          # 最大轮询间隔（秒）
    "max_retries": 60,            # 最大轮询次数
    "timeout": 300                # 总超时时间（秒）
}
```

**轮询退避策略**：
- 第1-5次：每1秒查询
- 第6-15次：每2秒查询
- 第16次后：每5秒查询

### 问题3：统一接口设计

无论使用哪种ASR，对外提供统一接口：

```python
class ASRService:
    """ASR服务统一接口"""
    
    async def recognize(
        self,
        audio_path: str,           # 本地音频路径
        video_index: int,          # 视频索引
        options: ASROptions = None
    ) -> ASRResult:
        """
        返回统一格式的识别结果
        """
        pass

@dataclass
class ASRResult:
    """统一的ASR结果格式"""
    video_index: int
    segments: List[ASRSegment]
    raw_response: dict          # 原始响应（调试用）
    provider: str               # "funasr" 或 "volcano"
    
@dataclass
class ASRSegment:
    id: str
    start_time: float           # 秒
    end_time: float             # 秒
    text: str
    confidence: float = 1.0
    # 火山ASR特有字段
    words: List[WordInfo] = None
    definite: bool = True
    
@dataclass
class WordInfo:
    text: str
    start_time: float
    end_time: float
    blank_duration: int
```

## 火山ASR专用配置

```json
{
    "volcano": {
        "enabled": true,
        "app_id": "your-app-id",
        "access_key": "your-access-key",
        "resource_id": "volc.seedasr.auc",
        "base_url": "https://openspeech.bytedance.com/api/v3/auc/bigmodel",
        "polling": {
            "initial_interval": 1.0,
            "max_interval": 5.0,
            "max_retries": 60,
            "timeout": 300
        },
        "request_options": {
            "model_name": "bigmodel",
            "enable_itn": true,
            "enable_punc": true,
            "enable_ddc": false,
            "language": "zh-CN",
            "show_utterances": true,
            "enable_speaker_info": false
        },
        "storage": {
            "provider": "oss",           // oss/cos/custom
            "bucket": "your-bucket",
            "region": "cn-beijing",
            "access_key_id": "",
            "access_key_secret": "",
            "temp_url_expiry": 3600      // 临时URL有效期（秒）
        }
    }
}
```

## 处理流程对比

### FunASR流程

```
本地音频文件
    ↓
FunASR模型推理（同步）
    ↓
返回识别结果
```

### 火山ASR流程

```
本地音频文件
    ↓
上传到对象存储（OSS/COS）
    ↓
获取临时访问URL
    ↓
POST /submit 提交任务
    ↓
获取 X-Api-Request-Id
    ↓
轮询 POST /query
    ↓
状态 = 20000000（成功）
    ↓
返回识别结果
    ↓（可选）
删除对象存储中的临时文件
```

## 代码实现要点

### 1. 对象存储上传封装

```python
class TempStorage:
    """临时存储封装，支持多种云服务商"""
    
    async def upload_file(self, local_path: str) -> str:
        """上传文件并返回公网URL"""
        pass
    
    async def delete_file(self, url: str):
        """删除临时文件"""
        pass
```

### 2. 火山ASR客户端

```python
class VolcanoASRClient:
    def __init__(self, config: VolcanoConfig):
        self.submit_url = f"{config.base_url}/submit"
        self.query_url = f"{config.base_url}/query"
        self.config = config
    
    async def submit_task(self, audio_url: str, request_id: str) -> dict:
        """提交识别任务"""
        headers = {
            "X-Api-App-Key": self.config.app_id,
            "X-Api-Access-Key": self.config.access_key,
            "X-Api-Resource-Id": self.config.resource_id,
            "X-Api-Request-Id": request_id,
            "X-Api-Sequence": "-1",
            "Content-Type": "application/json"
        }
        
        payload = {
            "user": {"uid": "ai_video_editor"},
            "audio": {
                "url": audio_url,
                "format": "mp3",  # 或从文件扩展名推断
            },
            "request": self.config.request_options
        }
        
        response = await httpx.post(
            self.submit_url,
            headers=headers,
            json=payload,
            timeout=30.0
        )
        
        # 检查header中的状态码
        status_code = response.headers.get("X-Api-Status-Code")
        if status_code != "20000000":
            raise ASRError(f"Submit failed: {status_code}")
        
        return {"request_id": request_id}
    
    async def query_result(self, request_id: str) -> dict:
        """查询识别结果"""
        headers = {
            "X-Api-App-Key": self.config.app_id,
            "X-Api-Access-Key": self.config.access_key,
            "X-Api-Resource-Id": self.config.resource_id,
            "X-Api-Request-Id": request_id,
            "Content-Type": "application/json"
        }
        
        response = await httpx.post(
            self.query_url,
            headers=headers,
            json={},
            timeout=30.0
        )
        
        status_code = response.headers.get("X-Api-Status-Code")
        
        if status_code == "20000000":
            # 成功
            return response.json()
        elif status_code in ["20000001", "20000002"]:
            # 处理中或队列中
            return {"status": "processing", "code": status_code}
        else:
            # 错误
            raise ASRError(f"Query failed: {status_code}")
    
    async def recognize_with_polling(self, audio_url: str) -> dict:
        """带轮询的完整识别流程"""
        request_id = str(uuid.uuid4())
        
        # 提交任务
        await self.submit_task(audio_url, request_id)
        
        # 轮询结果
        start_time = time.time()
        retry_count = 0
        interval = self.config.polling.initial_interval
        
        while time.time() - start_time < self.config.polling.timeout:
            result = await self.query_result(request_id)
            
            if result.get("status") != "processing":
                # 识别完成
                return result
            
            retry_count += 1
            if retry_count >= self.config.polling.max_retries:
                raise ASRError("Max retries exceeded")
            
            # 退避策略
            await asyncio.sleep(interval)
            interval = min(
                interval * 1.5,
                self.config.polling.max_interval
            )
        
        raise ASRError("Polling timeout")
```

## 需要确认的问题

1. **对象存储配置**
   - 使用哪个云服务商？（阿里云OSS、腾讯云COS、七牛云、或其他？）
   - 是否已有现成的存储桶？
   - 是否接受增加对象存储的配置和成本？

2. **火山ASR参数**
   - 是否启用 `enable_ddc`（顺滑）功能？
   - 是否启用 `enable_speaker_info`（说话人分离）？
   - 是否需要 ITN（文本规范化）？

3. **失败回退策略**
   - 如果火山ASR调用失败，是否自动回退到FunASR？
   - 还是直接报错？

4. **临时文件清理**
   - 上传OSS的临时音频文件何时删除？
   - 识别完成后立即删除？还是保留一段时间？

