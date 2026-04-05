"""Qwen3-ASR-0.6B local ASR provider with word-level timestamps.

Reference: https://www.modelscope.cn/models/Qwen/Qwen3-ASR-0.6B/summary

This provider loads the Qwen3-ASR-0.6B model locally and performs ASR with
word-level timestamp support.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import numpy as np

from app.services.asr.base import BaseASRProvider
from app.services.asr.schemas import ASROptions, ASRResult, ASRSegment, WordInfo

logger = logging.getLogger(__name__)

# Lazy imports for heavy dependencies
try:
    import torch
    TORCH_AVAILABLE = True
except ImportError:
    TORCH_AVAILABLE = False
    torch = None  # type: ignore

try:
    from qwen_asr import Qwen3ASRModel, Qwen3ForcedAligner
    QWEN_ASR_AVAILABLE = True
except ImportError:
    QWEN_ASR_AVAILABLE = False
    Qwen3ASRModel = None  # type: ignore
    Qwen3ForcedAligner = None  # type: ignore


class QwenASRProvider(BaseASRProvider):
    """Qwen3-ASR-0.6B local ASR provider.

    Supports word-level timestamps for precise subtitle alignment.

    Args:
        model_path: Path to the local model directory or HuggingFace model name.
                   Default: "Qwen/Qwen3-ASR-0.6B"
        device: Device to run inference on. "auto", "cuda", "mps", or "cpu".
        torch_dtype: Torch data type for model weights. Default: torch.float16
        chunk_length_s: Length of audio chunks in seconds for long-form transcription.
        batch_size: Batch size for inference. Default: 16
    """

    name = "qwen_asr"

    def __init__(
        self,
        model_path: str | None = None,
        forced_aligner_path: str | None = None,
        device: str = "auto",
        torch_dtype: Any = None,
        chunk_length_s: float = 30.0,
        batch_size: int = 16,
    ) -> None:
        # If model_path not provided, use default (will download from HuggingFace)
        self.model_path = model_path or "Qwen/Qwen3-ASR-0.6B"
        self.forced_aligner_path = forced_aligner_path
        self.device = device  # Will resolve on load
        self._torch_dtype = torch_dtype
        self.chunk_length_s = chunk_length_s
        self.batch_size = batch_size
        self._model = None
        self._aligner = None

    def _resolve_device(self, device: str) -> str:
        """Resolve device string to actual device."""
        if not TORCH_AVAILABLE:
            raise RuntimeError("PyTorch is required for Qwen ASR. Install with: pip install torch")

        if device == "auto":
            if torch.cuda.is_available():
                return "cuda"
            elif hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
                return "mps"
            else:
                return "cpu"
        return device

    def _load_model(self) -> Qwen3ASRModel:
        """Load the Qwen ASR model using qwen-asr package."""
        if self._model is not None:
            return self._model

        # Check dependencies
        if not TORCH_AVAILABLE:
            raise RuntimeError(
                "PyTorch is required for Qwen ASR. "
                "Install with: pip install torch"
            )
        if not QWEN_ASR_AVAILABLE:
            raise RuntimeError(
                "qwen-asr is required for Qwen ASR. "
                "Install with: pip install qwen-asr"
            )

        # Resolve device and dtype
        device = self._resolve_device(self.device)
        torch_dtype = self._torch_dtype or (torch.bfloat16 if device != "cpu" else torch.float32)

        logger.info("[ASR] Loading Qwen3-ASR model from %s...", self.model_path)
        logger.info("[ASR] Device: %s, Dtype: %s", device, torch_dtype)

        try:
            # Load model using qwen-asr
            self._model = Qwen3ASRModel.from_pretrained(
                self.model_path,
                dtype=torch_dtype,
                device_map=device if device != "auto" else "auto",
                max_inference_batch_size=self.batch_size,
            )

            # Also load forced aligner for timestamps
            aligner_path = self.forced_aligner_path
            if aligner_path and Path(aligner_path).exists():
                logger.info("[ASR] Loading forced aligner from %s...", aligner_path)
                self._aligner = Qwen3ForcedAligner.from_pretrained(
                    aligner_path,
                    dtype=torch_dtype,
                    device_map=device if device != "auto" else "auto",
                )
            else:
                logger.warning("[ASR] Forced aligner not found at %s, timestamps will be unavailable", aligner_path)
                self._aligner = None

            logger.info("[ASR] Qwen3-ASR model loaded successfully")
            return self._model

        except Exception as exc:
            logger.exception("[ASR] Failed to load Qwen ASR model from %s", self.model_path)
            raise RuntimeError(f"Failed to load Qwen ASR model: {exc}") from exc

    def _parse_chunks(self, chunks: list[dict], video_index: int) -> list[ASRSegment]:
        """Parse pipeline output chunks into ASRSegments.

        The Qwen ASR pipeline returns word-level chunks. We need to group them
        into sentence-level segments while preserving word timestamps.
        """
        if not chunks:
            return []

        segments: list[ASRSegment] = []
        current_words: list[WordInfo] = []
        segment_start_ms = 0.0
        seg_idx = 0

        for chunk in chunks:
            text = chunk.get("text", "").strip()
            timestamp = chunk.get("timestamp")

            if not text or timestamp is None:
                continue

            # Parse timestamp (format varies: can be tuple or dict)
            if isinstance(timestamp, (list, tuple)) and len(timestamp) >= 2:
                start_s, end_s = timestamp[0], timestamp[1]
            elif isinstance(timestamp, dict):
                start_s = timestamp.get("start", 0.0)
                end_s = timestamp.get("end", start_s + 0.5)
            else:
                # Fallback: estimate from previous
                start_s = (segment_start_ms / 1000.0) + len(current_words) * 0.2
                end_s = start_s + 0.5

            # Convert to milliseconds
            start_ms = float(start_s) * 1000.0
            end_ms = float(end_s) * 1000.0 if end_s else start_ms + 500.0

            # Create word info
            word_info = WordInfo(
                text=text,
                start_time=start_ms,
                end_time=end_ms,
                blank_duration=0,
            )

            current_words.append(word_info)

            # Check for sentence boundaries (punctuation marks)
            # Chinese sentence-ending punctuation: 。！？；
            # English sentence-ending punctuation: . ! ? ;
            is_sentence_end = any(c in text for c in "。！？；.!?;")

            # Also check for natural pauses (gap > 1 second)
            is_long_pause = False
            if len(current_words) > 1:
                prev_word = current_words[-2]
                gap_ms = start_ms - prev_word.end_time
                is_long_pause = gap_ms > 1000.0

            if is_sentence_end or is_long_pause:
                # Create a segment from accumulated words
                if current_words:
                    seg_text = "".join(w.text for w in current_words)
                    segments.append(
                        ASRSegment(
                            id=f"seg_{video_index}_{seg_idx}",
                            start_time=current_words[0].start_time,
                            end_time=current_words[-1].end_time,
                            text=seg_text,
                            confidence=1.0,  # Qwen doesn't provide confidence scores
                            words=current_words.copy(),
                        )
                    )
                    seg_idx += 1
                    current_words = []
                    segment_start_ms = end_ms

        # Handle remaining words as final segment
        if current_words:
            seg_text = "".join(w.text for w in current_words)
            segments.append(
                ASRSegment(
                    id=f"seg_{video_index}_{seg_idx}",
                    start_time=current_words[0].start_time,
                    end_time=current_words[-1].end_time,
                    text=seg_text,
                    confidence=1.0,
                    words=current_words.copy(),
                )
            )

        return segments

    def _fallback_grouping(self, text: str, chunks: list[dict], video_index: int) -> list[ASRSegment]:
        """Fallback method: group text into sentence-like segments."""
        if not text:
            return []

        # Split by sentence-ending punctuation
        import re

        # Pattern for sentence boundaries
        sentence_pattern = r'[^。！？；.!?;]+[。！？；.!?;]+'
        sentences = re.findall(sentence_pattern, text)

        # Handle remaining text without ending punctuation
        remaining = re.sub(sentence_pattern, '', text).strip()
        if remaining:
            sentences.append(remaining)

        segments = []
        total_duration_ms = 0.0

        # Estimate timing based on character count
        total_chars = sum(len(s) for s in sentences)
        if chunks and len(chunks) > 0:
            # Use actual timing from chunks if available
            last_chunk = chunks[-1]
            if isinstance(last_chunk.get("timestamp"), (list, tuple)) and len(last_chunk["timestamp"]) >= 2:
                total_duration_ms = last_chunk["timestamp"][1] * 1000.0

        if total_duration_ms == 0:
            # Fallback: estimate 0.3s per character (average speaking rate)
            total_duration_ms = total_chars * 300.0

        current_time_ms = 0.0
        for idx, sentence in enumerate(sentences):
            if not sentence.strip():
                continue

            # Calculate duration proportionally
            char_ratio = len(sentence) / max(total_chars, 1)
            duration_ms = total_duration_ms * char_ratio

            segments.append(
                ASRSegment(
                    id=f"seg_{video_index}_{idx}",
                    start_time=current_time_ms,
                    end_time=current_time_ms + duration_ms,
                    text=sentence.strip(),
                    confidence=1.0,
                    words=[],  # No word-level info in fallback mode
                )
            )
            current_time_ms += duration_ms

        return segments

    async def recognize(
        self,
        audio_path: Path,
        video_index: int,
        options: ASROptions | None = None,
    ) -> ASRResult:
        """Perform ASR on the audio file.

        Args:
            audio_path: Path to the audio file (wav, mp3, etc.)
            video_index: Index of the video this audio belongs to
            options: Optional ASR options

        Returns:
            ASRResult containing segments with word-level timestamps
        """
        import asyncio

        logger.info("[ASR] Start Qwen ASR: video=%d, path=%s", video_index, audio_path)

        try:
            # Run model inference in a thread pool (it's CPU/GPU intensive)
            loop = asyncio.get_event_loop()
            model = self._load_model()

            # Transcribe using qwen-asr
            lang = options.language if options else None
            
            # Map language codes to qwen-asr format
            lang_map = {
                "zh": "Chinese",
                "zh-CN": "Chinese", 
                "zh-cn": "Chinese",
                "zh-TW": "Chinese",
                "en": "English",
                "en-US": "English",
                "en-GB": "English",
                "yue": "Cantonese",
                "ar": "Arabic",
                "de": "German",
                "fr": "French",
                "es": "Spanish",
                "pt": "Portuguese",
                "id": "Indonesian",
                "it": "Italian",
                "ko": "Korean",
                "ru": "Russian",
                "th": "Thai",
                "vi": "Vietnamese",
                "ja": "Japanese",
                "tr": "Turkish",
                "hi": "Hindi",
                "ms": "Malay",
                "nl": "Dutch",
            }
            if lang:
                lang = lang_map.get(lang, lang)

            def transcribe():
                kwargs = {"language": lang} if lang else {}
                return model.transcribe(str(audio_path), **kwargs)

            results = await loop.run_in_executor(None, transcribe)

            # If aligner is available, get timestamps separately
            if self._aligner and results and len(results) > 0:
                logger.info("[ASR] Running forced alignment for timestamps...")

                def align():
                    # Use forced aligner to get word-level timestamps
                    # Language can be auto-detected or passed from ASR result
                    lang = getattr(results[0], 'language', None)
                    if not lang:
                        lang = 'zh'  # Default to Chinese
                    return self._aligner.align(str(audio_path), results[0].text, language=lang)

                alignment_result = await loop.run_in_executor(None, align)
                # Store alignment result for parsing
                if alignment_result and len(alignment_result) > 0:
                    results[0]._alignment = alignment_result[0]
                    # Debug: log alignment result structure
                    align_obj = alignment_result[0]
                    logger.debug("[ASR] Alignment result type: %s", type(align_obj))
                    logger.debug("[ASR] Alignment result attrs: %s", dir(align_obj) if hasattr(align_obj, '__dict__') else 'N/A')
                    if hasattr(align_obj, 'words'):
                        logger.debug("[ASR] Alignment has %d words", len(align_obj.words))
                    if hasattr(align_obj, 'timestamps'):
                        logger.debug("[ASR] Alignment has %d timestamps", len(align_obj.timestamps))
                    logger.info("[ASR] Forced alignment completed")

            # Parse result
            if not results or len(results) == 0:
                return ASRResult(
                    video_index=video_index,
                    provider=self.name,
                    segments=[],
                    raw_response={"results": []},
                )

            result = results[0]
            text = result.text if hasattr(result, "text") else str(result)
            language = result.language if hasattr(result, "language") else "unknown"

            logger.info("[ASR] Raw output: text=%s, language=%s", text[:50], language)

            # Build segments from result
            segments = self._parse_qwen_result(result, video_index)

            logger.info("[ASR] Completed: segments=%d, total_words=%d",
                       len(segments),
                       sum(len(s.words) for s in segments))

            # Build utterances from segments for pipeline compatibility
            utterances = []
            for seg in segments:
                utterances.append({
                    "text": seg.text,
                    "start_time": seg.start_time,
                    "end_time": seg.end_time,
                    "words": [{"text": w.text, "start_time": w.start_time, "end_time": w.end_time} for w in seg.words] if seg.words else []
                })

            return ASRResult(
                video_index=video_index,
                provider=self.name,
                segments=segments,
                raw_response={
                    "text": text,
                    "language": language,
                    "result": {
                        "utterances": utterances,
                        "text": text,
                        "language": language,
                    },
                },
            )

        except Exception as exc:
            logger.exception("[ASR] Qwen ASR failed: audio_path=%s video_index=%d", audio_path, video_index)
            raise RuntimeError(f"Qwen ASR recognition failed: {exc}") from exc

    def _parse_qwen_result(self, result: Any, video_index: int) -> list[ASRSegment]:
        """Parse qwen-asr result into ASRSegments.

        Handles both simple text output and forced aligner output with timestamps.
        """
        text = result.text if hasattr(result, "text") else str(result)

        # Check if we have alignment result from forced aligner
        if hasattr(result, "_alignment") and result._alignment:
            return self._parse_with_alignment(result, result._alignment, video_index)

        # Check if we have timestamps from forced aligner (older API)
        if hasattr(result, "timestamps") and result.timestamps:
            return self._parse_with_timestamps(result, video_index)

        # No timestamps available, use fallback grouping
        return self._fallback_grouping(text, [], video_index)

    def _parse_with_alignment(self, result: Any, alignment: Any, video_index: int) -> list[ASRSegment]:
        """Parse result with word-level timestamps from forced aligner alignment."""
        text = result.text if hasattr(result, "text") else ""

        # Get words and timestamps from alignment
        words = []

        # Option 1: items attribute (ForcedAlignItem with text, start_time, end_time)
        if hasattr(alignment, "items") and alignment.items:
            logger.debug("[ASR] Parsing from alignment.items: %d items", len(alignment.items))
            for item in alignment.items:
                word_text = getattr(item, "text", "")
                start_s = getattr(item, "start_time", 0.0)
                end_s = getattr(item, "end_time", 0.0)

                if word_text:
                    words.append(WordInfo(
                        text=word_text,
                        start_time=float(start_s) * 1000.0,
                        end_time=float(end_s) * 1000.0,
                        blank_duration=0,
                    ))

        # Option 2: words attribute
        elif hasattr(alignment, "words") and alignment.words:
            logger.debug("[ASR] Parsing from alignment.words: %d items", len(alignment.words))
            for word_info in alignment.words:
                if isinstance(word_info, dict):
                    word_text = word_info.get("word", word_info.get("text", ""))
                    start_ms = float(word_info.get("start", 0)) * 1000.0
                    end_ms = float(word_info.get("end", 0)) * 1000.0
                else:
                    word_text = getattr(word_info, "word", getattr(word_info, "text", ""))
                    start_ms = float(getattr(word_info, "start", 0)) * 1000.0
                    end_ms = float(getattr(word_info, "end", 0)) * 1000.0

                if word_text:
                    words.append(WordInfo(
                        text=word_text,
                        start_time=start_ms,
                        end_time=end_ms,
                        blank_duration=0,
                    ))

        # Option 3: timestamps attribute (list of tuples)
        elif hasattr(alignment, "timestamps") and alignment.timestamps:
            timestamps = alignment.timestamps
            logger.debug("[ASR] Parsing from alignment.timestamps: %d items", len(timestamps))
            align_text = getattr(alignment, "text", "")
            if align_text:
                chars = list(align_text)
                for i, ts in enumerate(timestamps):
                    if isinstance(ts, (list, tuple)) and len(ts) >= 2:
                        start_ms = float(ts[0]) * 1000.0
                        end_ms = float(ts[1]) * 1000.0
                        char = chars[i] if i < len(chars) else ""
                        if char:
                            words.append(WordInfo(
                                text=char,
                                start_time=start_ms,
                                end_time=end_ms,
                                blank_duration=0,
                            ))

        logger.debug("[ASR] Parsed %d words from alignment", len(words))

        if not words:
            logger.warning("[ASR] No words parsed from alignment, falling back")
            return self._fallback_grouping(text, [], video_index)

        # Group words into sentences
        segments = []
        current_words: list[WordInfo] = []
        seg_idx = 0

        for word in words:
            current_words.append(word)

            # Check for sentence boundaries
            is_sentence_end = any(c in word.text for c in "。！？；.!?;")

            if is_sentence_end:
                seg_text = "".join(w.text for w in current_words)
                segments.append(
                    ASRSegment(
                        id=f"seg_{video_index}_{seg_idx}",
                        start_time=current_words[0].start_time,
                        end_time=current_words[-1].end_time,
                        text=seg_text,
                        confidence=1.0,
                        words=current_words.copy(),
                    )
                )
                seg_idx += 1
                current_words = []

        # Handle remaining words
        if current_words:
            seg_text = "".join(w.text for w in current_words)
            segments.append(
                ASRSegment(
                    id=f"seg_{video_index}_{seg_idx}",
                    start_time=current_words[0].start_time,
                    end_time=current_words[-1].end_time,
                    text=seg_text,
                    confidence=1.0,
                    words=current_words.copy(),
                )
            )

        return segments

    def _parse_with_timestamps(self, result: Any, video_index: int) -> list[ASRSegment]:
        """Parse result with word-level timestamps from forced aligner."""
        words = []
        text = result.text if hasattr(result, "text") else ""
        timestamps = result.timestamps if hasattr(result, "timestamps") else []

        if not timestamps:
            return self._fallback_grouping(text, [], video_index)

        # Parse timestamps - format depends on qwen-asr output
        for i, ts in enumerate(timestamps):
            if isinstance(ts, (list, tuple)) and len(ts) >= 2:
                start_ms = float(ts[0]) * 1000.0
                end_ms = float(ts[1]) * 1000.0
                # Try to get word text from the result
                word_text = getattr(result, "words", [None] * len(timestamps))[i] if hasattr(result, "words") else ""
                if not word_text:
                    word_text = text[i] if i < len(text) else ""

                words.append(WordInfo(
                    text=word_text,
                    start_time=start_ms,
                    end_time=end_ms,
                    blank_duration=0,
                ))

        if not words:
            return self._fallback_grouping(text, [], video_index)

        # Group words into sentences
        segments = []
        current_words: list[WordInfo] = []
        seg_idx = 0

        for word in words:
            current_words.append(word)

            # Check for sentence boundaries
            is_sentence_end = any(c in word.text for c in "。！？；.!?;")

            if is_sentence_end:
                seg_text = "".join(w.text for w in current_words)
                segments.append(
                    ASRSegment(
                        id=f"seg_{video_index}_{seg_idx}",
                        start_time=current_words[0].start_time,
                        end_time=current_words[-1].end_time,
                        text=seg_text,
                        confidence=1.0,
                        words=current_words.copy(),
                    )
                )
                seg_idx += 1
                current_words = []

        # Handle remaining words
        if current_words:
            seg_text = "".join(w.text for w in current_words)
            segments.append(
                ASRSegment(
                    id=f"seg_{video_index}_{seg_idx}",
                    start_time=current_words[0].start_time,
                    end_time=current_words[-1].end_time,
                    text=seg_text,
                    confidence=1.0,
                    words=current_words.copy(),
                )
            )

        return segments

    async def align_text(
        self,
        audio_path: Path,
        text: str,
        language: str = "zh",
        video_index: int = 0,
    ) -> ASRResult:
        """Align existing text with audio using ForcedAligner.

        This allows using external ASR results (e.g., from Volcano) and adding
        word-level timestamps using Qwen3-ForcedAligner.

        Args:
            audio_path: Path to the audio file
            text: Text to align (from external ASR)
            language: Language code (default: 'zh' for Chinese)
            video_index: Index of the video this audio belongs to

        Returns:
            ASRResult containing segments with word-level timestamps
        """
        import asyncio

        if not self.forced_aligner_path:
            raise RuntimeError("forced_aligner_path not configured")

        logger.info("[ASR] Start forced alignment: video=%d, path=%s", video_index, audio_path)

        try:
            loop = asyncio.get_event_loop()

            # Ensure aligner is loaded
            if self._aligner is None:
                self._load_aligner()

            def align():
                return self._aligner.align(str(audio_path), text, language=language)

            alignment_result = await loop.run_in_executor(None, align)

            if not alignment_result or len(alignment_result) == 0:
                return ASRResult(
                    video_index=video_index,
                    provider=self.name,
                    segments=[],
                    raw_response={"text": text, "language": language},
                )

            # Parse alignment result
            alignment = alignment_result[0]

            # Create a mock result object with _alignment attribute
            class MockResult:
                def __init__(self, text, alignment):
                    self.text = text
                    self._alignment = alignment
                    self.language = language

            mock_result = MockResult(text, alignment)
            segments = self._parse_with_alignment(mock_result, alignment, video_index)

            logger.info("[ASR] Alignment completed: segments=%d, total_words=%d",
                       len(segments), sum(len(s.words) for s in segments))

            return ASRResult(
                video_index=video_index,
                provider=self.name,
                segments=segments,
                raw_response={
                    "text": text,
                    "language": language,
                    "alignment": alignment.__dict__ if hasattr(alignment, "__dict__") else str(alignment),
                },
            )

        except Exception as exc:
            logger.exception("[ASR] Forced alignment failed: audio_path=%s", audio_path)
            raise RuntimeError(f"Forced alignment failed: {exc}") from exc

    def _load_aligner(self) -> None:
        """Load only the forced aligner (without ASR model)."""
        if self._aligner is not None:
            return

        if not TORCH_AVAILABLE:
            raise RuntimeError("PyTorch is required. Install with: pip install torch")
        if not QWEN_ASR_AVAILABLE:
            raise RuntimeError("qwen-asr is required. Install with: pip install qwen-asr")
        if not self.forced_aligner_path:
            raise RuntimeError("forced_aligner_path not configured")

        device = self._resolve_device(self.device)
        torch_dtype = self._torch_dtype or (torch.bfloat16 if device != "cpu" else torch.float32)

        logger.info("[ASR] Loading forced aligner from %s...", self.forced_aligner_path)
        logger.info("[ASR] Device: %s, Dtype: %s", device, torch_dtype)

        try:
            self._aligner = Qwen3ForcedAligner.from_pretrained(
                self.forced_aligner_path,
                dtype=torch_dtype,
                device_map=device if device != "auto" else "auto",
            )
            logger.info("[ASR] Forced aligner loaded successfully")
        except Exception as exc:
            logger.exception("[ASR] Failed to load forced aligner")
            raise RuntimeError(f"Failed to load forced aligner: {exc}") from exc

    def get_model_info(self) -> dict[str, Any]:
        """Get information about the loaded model."""
        return {
            "model_path": self.model_path,
            "forced_aligner_path": self.forced_aligner_path,
            "device": self.device,
            "torch_dtype": str(self._torch_dtype) if self._torch_dtype else "auto",
            "chunk_length_s": self.chunk_length_s,
            "batch_size": self.batch_size,
            "loaded": self._model is not None,
            "aligner_loaded": self._aligner is not None,
            "torch_available": TORCH_AVAILABLE,
            "qwen_asr_available": QWEN_ASR_AVAILABLE,
        }
