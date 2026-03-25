from pathlib import Path

import logging
import os
import sys
from logging.handlers import RotatingFileHandler

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import router

REPO_ROOT = Path(__file__).resolve().parents[2]
LOG_DIR = REPO_ROOT / "runtime" / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOG_DIR / "backend.log"


def _setup_logging() -> None:
    # 创建格式化器
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)s [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )
    
    # 文件处理器 - 记录 DEBUG 及以上级别的日志
    file_handler = RotatingFileHandler(
        LOG_FILE, maxBytes=50 * 1024 * 1024, backupCount=10, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    file_handler.setLevel(logging.DEBUG)
    
    # 控制台处理器 - 记录 INFO 及以上级别的日志
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(fmt)
    console_handler.setLevel(logging.INFO)

    # 配置根日志记录器 - 只添加一次 handler
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    
    # 清除现有处理器，避免重复
    for handler in root.handlers[:]:
        root.removeHandler(handler)
    
    root.addHandler(file_handler)
    # When running under start.sh, stdout is redirected to backend.log.
    # Disable console handler to avoid duplicate log lines in the same file.
    disable_console = str(os.getenv("BACKEND_DISABLE_CONSOLE_LOG", "1")).strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    if not disable_console:
        root.addHandler(console_handler)
    
    # 设置 uvicorn 日志 - 使用 propagate=False 避免重复
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        log = logging.getLogger(name)
        # 清除 uvicorn 自带的 handler
        for handler in log.handlers[:]:
            log.removeHandler(handler)
        log.handlers = []
        log.propagate = True  # 让日志传播到 root logger
        if name == "uvicorn.access":
            log.setLevel(logging.WARNING)  # 减少访问日志
        else:
            log.setLevel(logging.INFO)
    
    # 设置业务模块日志级别
    business_loggers = [
        "app.services.llm_service",
        "app.services.asr_service",
        "app.services.asr.volcano_provider",
        "app.services.asr.funasr_provider",
        "app.services.remotion_service",
        "app.services.remotion_generator_service",
        "app.services.task_service",
        "app.services.chapter_service",
        "app.services.ffmpeg_service",
        "app.api.routes",
    ]
    for name in business_loggers:
        logging.getLogger(name).setLevel(logging.DEBUG)
    
    # 减少第三方库的日志干扰
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("aiohttp").setLevel(logging.WARNING)


_setup_logging()


app = FastAPI(title="AI Video Editor", version="0.1.0")
app.include_router(router, prefix="/api")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5480",
        "http://127.0.0.1:5480",
        "http://localhost:3001",
        "http://127.0.0.1:3001",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

FRONTEND_DIR = REPO_ROOT / "frontend"
if FRONTEND_DIR.exists():
    app.mount("/frontend", StaticFiles(directory=str(FRONTEND_DIR)), name="frontend")


@app.get("/")
def index() -> FileResponse:
    index_file = FRONTEND_DIR / "index.html"
    return FileResponse(index_file)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.on_event("startup")
def _on_startup() -> None:
    logging.getLogger(__name__).info("=" * 60)
    logging.getLogger(__name__).info("Application startup")
    logging.getLogger(__name__).info("Log file: %s", LOG_FILE)
    logging.getLogger(__name__).info("=" * 60)


@app.on_event("shutdown")
def _on_shutdown() -> None:
    logging.getLogger(__name__).info("Application shutdown")
