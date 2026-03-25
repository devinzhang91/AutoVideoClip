# AI Video Editor Backend

## 1. Install

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Optional local ASR:

```bash
pip install funasr
```

## 2. Run

```bash
cd backend
python run.py
```

Or start all services from repo root (frontend: 5480, backend: 5481, remotion: 3080):

```bash
export ARK_API_KEY="your-volcano-ark-api-key"
./start.sh
```

Frontend UI will be available at http://localhost:5480 and automatically talks to the backend at :5481.
Remotion renders on :3080 and the preview iframe is fixed to http://localhost:3080.

Stop services:

```bash
./stop.sh
```

Service endpoint:
- `GET /` (frontend web page)
- `GET /health`
- `POST /api/tasks/create`
- `POST /api/upload?task_id=...`
- `POST /api/tasks/{task_id}/process`
- `GET /api/tasks/{task_id}/status`
- `GET /api/tasks/{task_id}/result`
- `GET /api/tasks/{task_id}/artifacts`
- `POST /api/tasks/{task_id}/render`

## 3. ASR strategy

- Default: local `FunASR` (`configs/system.json`).
- If `configs/llm_config.json` -> `providers.volcano_asr.enabled=true`, backend tries volcano first.
- When volcano request fails, backend falls back to local FunASR.

## 4. LLM strategy

- LLM calls use OpenAI-compatible `/chat/completions`.
- Default points to local Ollama: `http://localhost:11434/v1`.
- Model and URL are configured in `configs/llm_config.json`.

## 5. Data outputs

Task runtime data is written to:
- `data/tasks/{task_id}/config.json`
- `data/tasks/{task_id}/asr_results.json`
- `data/tasks/{task_id}/llm_correction.json`
- `data/tasks/{task_id}/llm_clipping.json`
- `data/tasks/{task_id}/llm_chapters.json`
- `data/tasks/{task_id}/remotion_input.json`
- `data/tasks/{task_id}/result.json`
