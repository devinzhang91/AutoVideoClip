from __future__ import annotations

import asyncio
import gzip
import json
import logging
import ssl
import struct
import uuid
from pathlib import Path
from typing import Any

import aiohttp

from app.services.asr.base import BaseASRProvider
from app.services.asr.schemas import ASROptions, ASRResult, ASRSegment


logger = logging.getLogger(__name__)


class ProtocolVersion:
    V1 = 0b0001


class MessageType:
    CLIENT_FULL_REQUEST = 0b0001
    CLIENT_AUDIO_ONLY_REQUEST = 0b0010
    SERVER_FULL_RESPONSE = 0b1001
    SERVER_ERROR_RESPONSE = 0b1111


class MessageTypeSpecificFlags:
    NO_SEQUENCE = 0b0000
    POS_SEQUENCE = 0b0001
    NEG_SEQUENCE = 0b0010
    NEG_WITH_SEQUENCE = 0b0011


class SerializationType:
    NO_SERIALIZATION = 0b0000
    JSON = 0b0001


class CompressionType:
    NO_COMPRESSION = 0b0000
    GZIP = 0b0001


class AsrRequestHeader:
    def __init__(self) -> None:
        self.message_type = MessageType.CLIENT_FULL_REQUEST
        self.message_type_specific_flags = MessageTypeSpecificFlags.POS_SEQUENCE
        self.serialization_type = SerializationType.JSON
        self.compression_type = CompressionType.GZIP
        self.reserved_data = bytes([0x00])

    def with_message_type(self, message_type: int) -> "AsrRequestHeader":
        self.message_type = message_type
        return self

    def with_message_type_specific_flags(self, flags: int) -> "AsrRequestHeader":
        self.message_type_specific_flags = flags
        return self

    def with_serialization_type(self, serialization_type: int) -> "AsrRequestHeader":
        self.serialization_type = serialization_type
        return self

    def with_compression_type(self, compression_type: int) -> "AsrRequestHeader":
        self.compression_type = compression_type
        return self

    def to_bytes(self) -> bytes:
        header = bytearray()
        header.append((ProtocolVersion.V1 << 4) | 1)
        header.append((self.message_type << 4) | self.message_type_specific_flags)
        header.append((self.serialization_type << 4) | self.compression_type)
        header.extend(self.reserved_data)
        return bytes(header)


class VolcanoAsrError(RuntimeError):
    pass


class VolcanoASRProvider(BaseASRProvider):
    name = "volcano"

    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config
        self.ws_url = str(config.get("ws_url", "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_nostream"))
        self.app_key = str(config.get("app_key", config.get("app_id", "")))
        self.access_key = str(config.get("access_key", ""))
        self.resource_id = str(config.get("resource_id", "volc.bigasr.sauc.duration"))
        self.segment_duration_ms = int(config.get("segment_duration_ms", 200))
        self.verify_ssl = bool(config.get("verify_ssl", True))

        if not self.verify_ssl:
            logger.warning("SSL verification disabled for Volcano ASR (development mode)")

    def _auth_headers(self, request_id: str, connect_id: str) -> dict[str, str]:
        return {
            "X-Api-App-Key": self.app_key,
            "X-Api-Access-Key": self.access_key,
            "X-Api-Resource-Id": self.resource_id,
            "X-Api-Request-Id": request_id,
            "X-Api-Connect-Id": connect_id,
        }

    def _validate_auth(self) -> None:
        if not self.app_key or not self.access_key:
            raise VolcanoAsrError("volcano asr app_key/access_key is empty")

    def _read_wav_info(self, content: bytes) -> tuple[int, int, int, bytes]:
        if len(content) < 44:
            raise VolcanoAsrError("Invalid WAV file: too short")
        if content[:4] != b"RIFF" or content[8:12] != b"WAVE":
            raise VolcanoAsrError("Invalid WAV file: not RIFF/WAVE format")

        pos = 12
        fmt_data = b""
        wave_data = b""

        while pos + 8 <= len(content):
            chunk_id = content[pos : pos + 4]
            chunk_size = struct.unpack("<I", content[pos + 4 : pos + 8])[0]
            chunk_body_start = pos + 8
            chunk_body_end = chunk_body_start + chunk_size

            if chunk_body_end > len(content):
                raise VolcanoAsrError("Invalid WAV file: chunk size out of range")

            if chunk_id == b"fmt ":
                fmt_data = content[chunk_body_start:chunk_body_end]
            elif chunk_id == b"data":
                wave_data = content[chunk_body_start:chunk_body_end]
                break

            pos = chunk_body_end

        if not fmt_data or not wave_data:
            raise VolcanoAsrError("Invalid WAV file: missing fmt/data chunk")

        if len(fmt_data) < 16:
            raise VolcanoAsrError("Invalid WAV file: fmt chunk too short")

        num_channels = struct.unpack("<H", fmt_data[2:4])[0]
        sample_rate = struct.unpack("<I", fmt_data[4:8])[0]
        bits_per_sample = struct.unpack("<H", fmt_data[14:16])[0]

        if sample_rate != 16000 or bits_per_sample != 16 or num_channels != 1:
            raise VolcanoAsrError(
                f"WAV format must be 16k/16bit/mono, got rate={sample_rate}, bits={bits_per_sample}, channels={num_channels}"
            )

        return num_channels, bits_per_sample // 8, sample_rate, wave_data

    def _segment_size(self, channel_num: int, sample_width: int, sample_rate: int) -> int:
        size_per_sec = channel_num * sample_width * sample_rate
        return max(1, size_per_sec * self.segment_duration_ms // 1000)

    def _build_full_client_request(self, seq: int, options: ASROptions | None) -> bytes:
        header = (
            AsrRequestHeader()
            .with_message_type(MessageType.CLIENT_FULL_REQUEST)
            .with_message_type_specific_flags(MessageTypeSpecificFlags.POS_SEQUENCE)
            .with_serialization_type(SerializationType.JSON)
            .with_compression_type(CompressionType.GZIP)
        )

        audio_obj: dict[str, Any] = {
            "format": "wav",
            "codec": "raw",
            "rate": 16000,
            "bits": 16,
            "channel": 1,
        }
        # language 仅在 nostream 模式支持，按文档放在 audio 对象中
        if options and options.language:
            audio_obj["language"] = options.language

        request_payload = {
            "user": {"uid": "ai_video_editor"},
            "audio": audio_obj,
            "request": self.config.get(
                "request_options",
                {
                    "model_name": "bigmodel",
                    "enable_itn": True,
                    "enable_punc": True,
                    "enable_ddc": True,
                    "show_utterances": True,
                    "enable_nonstream": False,
                },
            ),
        }

        payload_bytes = json.dumps(request_payload, ensure_ascii=False).encode("utf-8")
        payload_gzip = gzip.compress(payload_bytes)

        packet = bytearray()
        packet.extend(header.to_bytes())
        packet.extend(struct.pack(">i", seq))
        packet.extend(struct.pack(">I", len(payload_gzip)))
        packet.extend(payload_gzip)
        return bytes(packet)

    def _build_audio_request(self, seq: int, segment: bytes, is_last: bool) -> bytes:
        # 注意：audio-only 必须是 NO_SERIALIZATION，payload 为原始音频压缩数据
        header = (
            AsrRequestHeader()
            .with_message_type(MessageType.CLIENT_AUDIO_ONLY_REQUEST)
            .with_serialization_type(SerializationType.NO_SERIALIZATION)
            .with_compression_type(CompressionType.GZIP)
        )

        send_seq = seq
        if is_last:
            header.with_message_type_specific_flags(MessageTypeSpecificFlags.NEG_WITH_SEQUENCE)
            send_seq = -seq
        else:
            header.with_message_type_specific_flags(MessageTypeSpecificFlags.POS_SEQUENCE)

        payload_gzip = gzip.compress(segment)

        packet = bytearray()
        packet.extend(header.to_bytes())
        packet.extend(struct.pack(">i", send_seq))
        packet.extend(struct.pack(">I", len(payload_gzip)))
        packet.extend(payload_gzip)
        return bytes(packet)

    def _parse_server_message(self, msg: bytes) -> dict[str, Any]:
        if len(msg) < 4:
            raise VolcanoAsrError("Invalid server message: too short")

        header_size = msg[0] & 0x0F
        message_type = msg[1] >> 4
        flags = msg[1] & 0x0F
        serialization_method = msg[2] >> 4
        compression = msg[2] & 0x0F

        payload = msg[header_size * 4 :]
        seq = None
        if flags & 0x01:
            if len(payload) < 4:
                raise VolcanoAsrError("Invalid server message: missing sequence")
            seq = struct.unpack(">i", payload[:4])[0]
            payload = payload[4:]

        is_last = bool(flags & 0x02)

        if message_type == MessageType.SERVER_FULL_RESPONSE:
            if len(payload) < 4:
                raise VolcanoAsrError("Invalid server full response: missing payload size")
            payload_size = struct.unpack(">I", payload[:4])[0]
            payload = payload[4:]
            if payload_size != len(payload):
                pass

            if compression == CompressionType.GZIP and payload:
                payload = gzip.decompress(payload)

            payload_msg: dict[str, Any] = {}
            if serialization_method == SerializationType.JSON and payload:
                payload_msg = json.loads(payload.decode("utf-8"))

            payload_msg["_seq"] = seq
            payload_msg["_is_last"] = is_last
            payload_msg["_message_type"] = message_type
            return payload_msg

        if message_type == MessageType.SERVER_ERROR_RESPONSE:
            if len(payload) < 8:
                raise VolcanoAsrError("Invalid server error response: payload too short")
            code = struct.unpack(">i", payload[:4])[0]
            size = struct.unpack(">I", payload[4:8])[0]
            err_payload = payload[8:]

            if compression == CompressionType.GZIP and err_payload:
                try:
                    err_payload = gzip.decompress(err_payload)
                except Exception:
                    pass

            err_msg = ""
            if err_payload:
                try:
                    if serialization_method == SerializationType.JSON:
                        err_obj = json.loads(err_payload.decode("utf-8"))
                        err_msg = json.dumps(err_obj, ensure_ascii=False)
                    else:
                        err_msg = err_payload.decode("utf-8", errors="replace")
                except Exception:
                    err_msg = err_payload.decode("utf-8", errors="replace")

            logger.error("volcano: error code=%s msg=%s", code, err_msg[:80] if err_msg else "")
            return {
                "_seq": seq,
                "_is_last": is_last,
                "_message_type": message_type,
                "code": code,
                "error": err_msg,
            }

        return {
            "_seq": seq,
            "_is_last": is_last,
            "_message_type": message_type,
        }

    def _to_segments(self, utterances: list[dict[str, Any]], video_index: int) -> list[ASRSegment]:
        segments: list[ASRSegment] = []
        for idx, u in enumerate(utterances):
            segments.append(
                ASRSegment(
                    id=f"seg_{video_index}_{idx}",
                    start_time=float(u.get("start_time", 0)),  # Already in ms from Volcano
                    end_time=float(u.get("end_time", 0)),      # Already in ms from Volcano
                    text=str(u.get("text", "")),
                    confidence=float(u.get("confidence", 1.0)),
                    definite=bool(u.get("definite", True)),
                )
            )
        return segments

    def _normalize_utterances(self, utterances: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Keep only final-like utterances and drop invalid/redundant incremental data."""
        by_start: dict[int, dict[str, Any]] = {}

        def score(item: dict[str, Any]) -> tuple[int, int, int]:
            return (
                1 if bool(item.get("definite", False)) else 0,
                int(item.get("end_time", -1)),
                len(str(item.get("text", ""))),
            )

        for u in utterances:
            start = int(u.get("start_time", -1))
            end = int(u.get("end_time", -1))
            text = str(u.get("text", "")).strip()
            if start < 0 or end <= start or not text:
                continue

            # Remove invalid word-level entries like -1 timestamps or blank placeholders.
            words = u.get("words") or []
            if isinstance(words, list):
                cleaned_words = []
                for w in words:
                    ws = int(w.get("start_time", -1))
                    we = int(w.get("end_time", -1))
                    wt = str(w.get("text", ""))
                    if ws >= 0 and we > ws and wt:
                        cleaned_words.append(w)
                if cleaned_words:
                    u = dict(u)
                    u["words"] = cleaned_words

            prev = by_start.get(start)
            if prev is None or score(u) > score(prev):
                by_start[start] = u

        return sorted(by_start.values(), key=lambda x: (int(x.get("start_time", 0)), int(x.get("end_time", 0))))

    async def recognize(self, audio_path: Path, video_index: int, options: ASROptions | None = None) -> ASRResult:
        self._validate_auth()

        request_id = str(uuid.uuid4())
        connect_id = str(uuid.uuid4())
        
        logger.info("[ASR] Start: video=%d file=%s", video_index, Path(audio_path).name)

        if not audio_path.exists():
            raise FileNotFoundError(f"Audio file not found: {audio_path}")

        content = audio_path.read_bytes()
        ch, sample_width, sample_rate, wave_data = self._read_wav_info(content)
        segment_size = self._segment_size(ch, sample_width, sample_rate)

        # IMPORTANT: for audio.format=wav we stream full WAV bytes (including RIFF header),
        # consistent with official demo behavior. Sending only PCM body can trigger 45000151.
        audio_stream_bytes = content
        audio_segments = [
            audio_stream_bytes[i : i + segment_size]
            for i in range(0, len(audio_stream_bytes), segment_size)
        ]

        logger.info(
            "volcano audio prepared: bytes=%d wave_bytes=%d segment_size=%d segments=%d stream_mode=full_wav",
            len(content),
            len(wave_data),
            segment_size,
            len(audio_segments),
        )

        ssl_opt: ssl.SSLContext | bool = True
        if not self.verify_ssl:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            ssl_opt = ctx

        # websocket returns many incremental utterance snapshots; keep best utterance per start_time.
        utterance_candidates: list[dict[str, Any]] = []

        async with aiohttp.ClientSession() as session:
            async with session.ws_connect(
                self.ws_url,
                headers=self._auth_headers(request_id=request_id, connect_id=connect_id),
                heartbeat=None,
                ssl=ssl_opt,
            ) as ws:
                # 记录握手日志ID，便于和火山侧排障
                try:
                    logid = ws._response.headers.get("X-Tt-Logid", "")  # pyright: ignore[reportPrivateUsage]
                    if logid:
                        logger.debug("volcano connected: logid=%s...", logid[:16] if logid else "")
                except Exception:
                    logger.debug("volcano connected")

                seq = 1
                await ws.send_bytes(self._build_full_client_request(seq=seq, options=options))
                pass
                seq += 1

                async def sender() -> None:
                    nonlocal seq
                    for i, seg in enumerate(audio_segments):
                        is_last = i == len(audio_segments) - 1
                        await ws.send_bytes(self._build_audio_request(seq=seq, segment=seg, is_last=is_last))
                        pass
                        if not is_last:
                            seq += 1
                        await asyncio.sleep(self.segment_duration_ms / 1000.0)

                sender_task = asyncio.create_task(sender())
                saw_error = None

                try:
                    async for msg in ws:
                        if msg.type == aiohttp.WSMsgType.BINARY:
                            parsed = self._parse_server_message(msg.data)
                            if parsed.get("code") and int(parsed["code"]) != 0:
                                saw_error = parsed
                                break

                            utterance_candidates.extend(parsed.get("result", {}).get("utterances", []) or [])

                            if parsed.get("_is_last"):
                                logger.debug("volcano received last package")
                                break

                        elif msg.type == aiohttp.WSMsgType.ERROR:
                            saw_error = {"code": -1, "error": str(msg.data)}
                            break
                        elif msg.type == aiohttp.WSMsgType.CLOSED:
                            break
                finally:
                    sender_task.cancel()
                    try:
                        await sender_task
                    except asyncio.CancelledError:
                        pass

                if saw_error:
                    code = saw_error.get("code")
                    err_text = saw_error.get("error", "")
                    raise VolcanoAsrError(f"volcano asr websocket error code={code} message={err_text}")

        final_utterances = self._normalize_utterances(utterance_candidates)
        # Keep raw response compact: only final utterances needed by downstream.
        final_payload = {"result": {"utterances": final_utterances}}
        segments = self._to_segments(final_utterances, video_index=video_index)

        # 计算音频时长
        total_duration_ms = sum(u.get("end_time", 0) - u.get("start_time", 0) for u in final_utterances)
        
        logger.info("[ASR] Completed: segments=%d duration=%.1fs", len(segments), total_duration_ms/1000)
        
        return ASRResult(
            video_index=video_index,
            provider=self.name,
            segments=segments,
            raw_response=final_payload,
        )
