import express from "express";
import { createProxyMiddleware } from "http-proxy-middleware";

const app = express();
const port = process.env.REMOTION_PORT || 3080;
const REMOTION_STUDIO_PORT = 3001;

app.use(express.json({ limit: "20mb" }));

// 健康检查
app.get("/health", (_req, res) => {
  res.json({ 
    status: "ok", 
    service: "remotion-proxy",
    message: "This is a proxy service. Real Remotion Studio runs on port 3001"
  });
});

// 渲染接口
app.post("/api/render", (req, res) => {
  const taskId = req.body?.task_id || "unknown_task";

  res.json({
    success: true,
    task_id: taskId,
    output_path: `output/${taskId}_final.mp4`,
    message: "Please use the new flow: AI剪辑 -> 启动预览(3001) -> 确认渲染",
    note: "真正的Remotion Studio预览在 http://localhost:3001"
  });
});

// 代理到 Remotion Studio (3001端口)
app.use("/", createProxyMiddleware({
  target: `http://localhost:${REMOTION_STUDIO_PORT}`,
  changeOrigin: true,
  ws: true, // 支持 WebSocket (Remotion Studio 需要)
  onError: (err, req, res) => {
    res.status(503).json({
      error: "Remotion Studio not running",
      message: "请先点击'启动预览'按钮启动Remotion Studio服务",
      studioPort: REMOTION_STUDIO_PORT,
      proxyPort: port
    });
  }
}));

app.listen(port, () => {
  console.log(`[remotion-proxy] listening on http://localhost:${port}`);
  console.log(`[remotion-proxy] proxying to Remotion Studio on port ${REMOTION_STUDIO_PORT}`);
  console.log(`[remotion-proxy] 注意: 请先点击'启动预览'启动3001端口服务`);
});
