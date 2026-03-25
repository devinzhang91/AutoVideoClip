# Remotion 共享依赖中心

这个目录作为所有 Remotion 项目的共享依赖中心。

## 目录结构

```
remotion/
├── node_modules/          # 共享的 npm 依赖
├── chrome/               # Chrome Headless Shell 缓存
│   └── mac-arm64/
│       └── chrome-headless-shell
├── templates/            # 项目模板
│   ├── package.json
│   ├── tsconfig.json
│   └── remotion.config.ts
└── server.js             # 可选：代理服务
```

## 环境变量配置

```bash
# 使用共享的 Chrome Headless Shell
export REMOTION_CHROME_HEADLESS_SHELL_PATH="/Users/zhangyoujin/Documents/projects/ai_video_editor/remotion/chrome/mac-arm64/chrome-headless-shell"

# 或者让 Remotion 自动下载到指定目录
export REMOTION_CHROME_HEADLESS_SHELL_CACHE_DIR="/Users/zhangyoujin/Documents/projects/ai_video_editor/remotion/chrome"
```

## 多个项目共享依赖的原理

1. **npm 依赖**: 通过 `npm link` 或符号链接共享
2. **Chrome**: 所有项目指向同一个可执行文件
3. **渲染时**: 各项目使用自己的 `src/` 和 `public/`，但共享 `node_modules/`
