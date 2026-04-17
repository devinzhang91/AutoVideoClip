# GRS AI 封面生成设计

**日期**: 2026-04-15
**状态**: 已批准

## 1. 背景

当前封面生成仅支持 ComfyUI（本地）和 Volcano（云端）两种 image provider。用户希望引入 GRS AI（https://grsai.dakka.com.cn）作为封面生成的优先选项，在 GRS 不可用时自动降级到现有 provider。

## 2. 目标

- 封面优先使用 GRS AI 生成
- GRS 失败时自动降级到 `model_state.json` 配置的 provider（ComfyUI / Volcano）
- 支持文生图（T2I）和图生图（I2I）两种模式
- GRS 参数可配置，图片比例根据视频尺寸自动推断

## 3. GRS AI 接口说明

### 3.1 生成接口

```
POST /v1/draw/nano-banana
Headers: { "Content-Type": "application/json", "Authorization": "Bearer {apikey}" }
```

**请求体**:
```json
{
  "model": "nano-banana-fast",
  "prompt": "提示词",
  "aspectRatio": "16:9",
  "imageSize": "1K",
  "urls": ["https://example.com/ref.png"],
  "webHook": "-1",
  "shutProgress": true
}
```

- `model`: 默认 `nano-banana-fast`，可在 `.env` 配置
- `aspectRatio`: 根据视频宽高推断，竖版用 `"9:16"`，横版用 `"16:9"`
- `imageSize`: 默认 `1K`，可在 `.env` 配置
- `urls`: 可选，传入参考图 URL 或 Base64，用于图生图模式
- `webHook: "-1"`: 不使用 webhook，立即返回 task id 用于轮询
- `shutProgress: true`: 关闭进度推送，直接获取最终结果

**响应**（立即返回）:
```json
{
  "id": "f44bcf50-f2d0-4c26-a467-26f2014a771b"
}
```

### 3.2 结果查询接口

```
POST /v1/draw/result
Body: { "id": "..." }
```

**响应**:
```json
{
  "code": 0,
  "data": {
    "id": "...",
    "results": [{ "url": "https://example.com/output.png", "content": "..." }],
    "progress": 100,
    "status": "succeeded",
    "failure_reason": "",
    "error": ""
  }
}
```

- 轮询间隔: 5 秒
- 超时: 120 秒
- `status` 可能值: `running` / `succeeded` / `failed`

## 4. 配置

### 4.1 新增环境变量（`.env`）

```bash
# GRS AI 封面专用配置（可选，不填则跳过 GRS，走现有逻辑）
GRS_API_BASE_URL=https://grsai.dakka.com.cn
GRS_API_KEY=your-apikey-here
GRS_MODEL=nano-banana-fast          # 可选，默认 nano-banana-fast
GRS_IMAGE_SIZE=1K                   # 可选，默认 1K
```

### 4.2 现有配置不变

- `model_state.json` 中的 `image_provider` 配置不受影响，继续控制 ComfyUI / Volcano
- GRS 仅作为封面专用优先 provider，与 Clapperboard 使用的 image provider 无关

## 5. 实现方案

### 5.1 新增文件

**`backend/app/services/text2image/grs_provider.py`**

实现 `BaseImageProvider` 接口：

```python
class GRSImageProvider(BaseImageProvider):
    name = "grsai"

    def __init__(
        self,
        base_url: str = "https://grsai.dakka.com.cn",
        api_key: str = "",
        model: str = "nano-banana-fast",
        image_size: str = "1K",
        poll_interval: int = 5,
        poll_timeout: int = 120,
    ) -> None:
        ...

    async def generate(
        self,
        prompt: str,
        output_path: Path,
        options: ImageOptions | None = None,
    ) -> ImageResult:
        ...
```

核心流程：
1. 构造请求体，`aspectRatio` 从 `options.extra_params` 中获取（由调用方推断后传入）
2. POST `/v1/draw/nano-banana`（HTTP POST），获取 `id`
3. 每 5 秒轮询 `/v1/draw/result`（HTTP POST，body: `{"id": "..."}`）
4. `status == "succeeded"` → 从 `results[0].url` 下载图片
5. `status == "failed"` → 抛异常
6. 轮询超过 120s → 超时异常
7. 支持重试 3 次（指数退避，上限 30s）

**关于参考图（I2I 模式）**：
- GRS `urls` 字段支持 URL 或 Base64（API 文档明确支持）
- 调用方通过 `options.extra_params.get("reference_b64")` 传入 Base64 字符串
- 如果有值，填入请求体 `urls: ["data:image/png;base64,{reference_b64}"]`
- 本地 plate 文件的 Base64 编码在 `cover_orchestrator_service.py` 中完成（早于 GRS 调用），GRS Provider 本身只接收已编码的字符串

### 5.2 修改 `cover_orchestrator_service.py`

在 `generate_cover` 方法中，封面生成逻辑调整为：

```
if .env 配置了 GRS_API_KEY:
    try:
        # 推断 aspectRatio
        aspect_ratio = infer_aspect_ratio_from_video(task_id)
        # 构造 ImageOptions，extra_params 传 aspectRatio 和 reference_url
        options = ImageOptions(...)
        # 调用 GRSImageProvider
        result = await grs_provider.generate(prompt, output_path, options)
        成功 → 写入 status.json，返回
    except Exception as exc:
        记录 warning，降级到现有逻辑

# 降级：走现有 _generate_t2i / _generate_i2i
```

**视频比例推断**：
- 读取任务第一个视频的宽高（通过 ffmpeg 或已有 metadata）
- 如果高度 > 宽度 → 竖版 → `aspectRatio = "9:16"`
- 否则 → 横版 → `aspectRatio = "16:9"`

**封面状态输出**（`cover/status.json` 新增字段）：

```json
{
  "cover_provider": "grsai",
  "grs_model": "nano-banana-fast",
  "grs_image_size": "1K",
  "grs_aspect_ratio": "16:9",
  ...
}
```

## 6. 数据流

```
generate_cover(task_id, script, cover_cfg)
    │
    ├── GRS_API_KEY 已配置？
    │   ├── 是 → 推断 aspectRatio → GRSImageProvider.generate()
    │   │           │
    │   │           ├── 成功 → 写入 status.json + cover_final.png
    │   │           └── 失败 → 降级到 _generate_t2i / _generate_i2i
    │   │
    │   └── 否 → 直接走 _generate_t2i / _generate_i2i
    │
    └── 返回封面状态
```

## 7. 错误处理

| 场景 | 处理 |
|------|------|
| GRS API 调用失败 | 降级到 Text2ImageService |
| GRS 轮询超时（120s） | 降级到 Text2ImageService |
| GRS 任务失败（status=failed） | 降级到 Text2ImageService |
| 未配置 GRS_API_KEY | 直接使用 Text2ImageService（现有行为） |

## 8. 改动文件清单

| 文件 | 操作 |
|------|------|
| `backend/app/services/text2image/grs_provider.py` | 新增 |
| `backend/app/services/cover_orchestrator_service.py` | 修改：新增 GRS 调用和降级逻辑 |
| `.env` | 修改：新增 GRS 相关配置项 |
| `docs/superpowers/specs/2026-04-15-grs-cover-design.md` | 新增（本文档） |

## 9. 测试要点

1. **GRS T2I 正常流程**：配置 GRS_API_KEY，无底片，封面生成成功
2. **GRS I2I 正常流程**：配置 GRS_API_KEY，有底片，封面生成成功
3. **GRS 降级**：GRS API 不可用时，自动降级到 ComfyUI/Volcano
4. **比例推断**：竖版视频用 `9:16`，横版用 `16:9`
5. **无 GRS 配置**：不配置 GRS_API_KEY，封面生成走现有逻辑
6. **超时处理**：GRS 响应慢（>120s）时正确降级
