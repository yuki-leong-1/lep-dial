# OpenAI Realtime API 服务 - LEP Dial Agent
# Language Enabled Phone Dial Agent with call transfer

import json
import base64
import logging
from pathlib import Path
from typing import Optional, AsyncGenerator, Dict, Any
import websockets
import asyncio

logger = logging.getLogger(__name__)

# Load language routes from JSON database
DATA_DIR = Path(__file__).parent.parent / "data"
LANGUAGE_ROUTES_FILE = DATA_DIR / "language_routes.json"

def load_language_routes() -> Dict[str, Any]:
    """Load language to phone number mappings from JSON file."""
    try:
        with open(LANGUAGE_ROUTES_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.error(f"Failed to load language routes: {e}")
        return {"default": {"phone": "+1-800-555-0100", "department": "General Support"}}

LANGUAGE_ROUTES = load_language_routes()
logger.info(f"Loaded {len(LANGUAGE_ROUTES)} language routes")


class RealtimeService:
    """
    OpenAI Realtime API 客户端（简化版）

    功能：
    1. 连接 OpenAI Realtime API
    2. 处理音频输入（用户语音 → 文本 STT）
    3. 处理音频输出（文本 → 语音 TTS）
    4. 业务逻辑由外部 State Machine 控制
    """

    def __init__(
        self,
        api_key: str,
        model: str = "gpt-realtime",
        voice: str = "marin",
        instructions: Optional[str] = None
    ):
        """
        初始化 RealtimeService

        参数:
            api_key: OpenAI API Key
            model: Realtime API 模型名称
            voice: 语音类型（alloy, echo, shimmer, marin 等）
            instructions: 自定义系统指令（默认为简单的 TTS 指令）
        """
        self.api_key = api_key
        self.model = model
        self.voice = voice
        self.instructions = instructions or "You are a text-to-speech system. When you receive a message, repeat it exactly word for word. Do not add any extra content or change anything."

        # OpenAI WebSocket
        self.ws_url = f"wss://api.openai.com/v1/realtime?model={model}"
        self.ws: Optional[websockets.WebSocketClientProtocol] = None
        self.is_connected = False

    async def connect(self) -> bool:
        """
        连接到 OpenAI Realtime API

        步骤：
        1. 建立 OpenAI WebSocket 连接
        2. 配置 session（音频配置 + VAD）
        """
        try:
            # 连接 OpenAI Realtime API
            logger.info(f"🔗 [TRY CONNECT] Attempting to connect to OpenAI Realtime API...")
            logger.info(f"🔗 [TRY CONNECT] URL: {self.ws_url}")
            logger.info(f"🔗 [TRY CONNECT] Model: {self.model}")
            logger.info(f"🔗 [TRY CONNECT] API Key (first 10 chars): {self.api_key[:10]}...")
            
            self.ws = await websockets.connect(
                self.ws_url,
                additional_headers={"Authorization": f"Bearer {self.api_key}"}
            )
            logger.info(f"✅ [CONNECT SUCCESS] WebSocket connection established!")

            # 配置会话（使用 GA 最新完整语法）
            session_config = {
                "type": "session.update",        # 事件类型，固定 "session.update"
                "session": {
                    # 必填字段
                    "type": "realtime",          # 会话类型，Realtime 一律 "realtime"
                    "model": self.model,         # 使用的 Realtime 模型名（gpt-realtime 等）

                    # 音频配置（完整的 GA 结构）
                    "audio": {
                        "input": {
                            "format": {
                                "type": "audio/pcm",   # 输入音频格式
                                "rate": 24000          # PCM 采样率（固定 24000）
                            },
                            # 可选：输入音频转写（用于记录/调试）
                            "transcription": {
                                "language": "en",              # 输入语言 ISO-639-1
                                "model": "gpt-4o-transcribe"   # 转写模型
                            },
                            # VAD 语音活动检测（完整参数）
                            "turn_detection": {
                                "type": "server_vad",          # 服务器端 VAD
                                "create_response": True,       # 检测到说完后自动触发回复
                                "interrupt_response": True,    # 新一轮说话打断当前回复
                                "prefix_padding_ms": 500,      # VAD 截取前面保留的毫秒
                                "silence_duration_ms": 1000,   # 判定"说完"的静音长度（增加到 1000ms 减少误触）
                                "threshold": 0.6               # 触发阈值 (0~1)，提高到 0.6 减少噪音触发
                            },
                        },
                        "output": {
                            "format": {
                                "type": "audio/pcm",   # 输出音频格式
                                "rate": 24000          # 输出采样率（必填）
                            },
                            "speed": 1,              # 语速：0.25~1.5，默认 1.0
                            "voice": self.voice        # 语音类型（alloy/echo/shimmer/marin 等）
                        },
                    },

                    # 输出模态（音频+文本）
                    # 注意：Realtime API 目前对于 audio output_modalities 也会返回 function calls
                    # 如果同时传 ["audio", "text"] 可能会报错
                    "output_modalities": ["audio"],

                    # 系统指令（只做 TTS，不做业务逻辑）
                    "instructions": self.instructions,

                    # 工具定义（语言检测 + 转接电话）
                    "tools": [
                        {
                            "type": "function",
                            "name": "detect_language",
                            "description": "Detect the language of the user's input. Call this function immediately after hearing the user speak.",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "language": {
                                        "type": "string",
                                        "description": "The detected language name in English (e.g., 'English', 'Chinese', 'Spanish', 'French', 'Japanese', 'German', etc.)"
                                    },
                                    "confidence": {
                                        "type": "number",
                                        "description": "Confidence score from 0.0 to 1.0 (e.g., 0.95 for very confident, 0.7 for moderately confident)"
                                    }
                                },
                                "required": ["language", "confidence"]
                            }
                        },
                        {
                            "type": "function",
                            "name": "transfer_call",
                            "description": "Transfer the call to the appropriate language-specific department. Call this AFTER detecting the user's preferred language.",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "language": {
                                        "type": "string",
                                        "description": "The language to transfer to (e.g., 'English', 'Spanish', 'Chinese')"
                                    }
                                },
                                "required": ["language"]
                            }
                        }
                    ],

                    # 工具选择策略
                    "tool_choice": "auto"  # 让模型自动决定是否调用工具
                }
            }

            await self.ws.send(json.dumps(session_config))
            logger.info("✅ [SESSION CONFIG] Session configured (audio I/O only)")

            # Trigger initial greeting - make the agent speak first!
            logger.info("🎤 [AUTO-GREET] Triggering initial agent greeting...")
            await self.ws.send(json.dumps({
                "type": "response.create"
            }))
            logger.info("✅ [AUTO-GREET] Initial response triggered - agent will speak first")

            self.is_connected = True
            logger.info("✅ [FULLY CONNECTED] Connected to OpenAI Realtime API successfully!")
            return True

        except websockets.exceptions.InvalidStatusCode as e:
            # Handle specific HTTP error codes
            if e.status_code == 401:
                logger.error(f"❌ [AUTH ERROR] Authentication failed! Invalid API Key.")
                logger.error(f"❌ [AUTH ERROR] Status code: {e.status_code}")
                logger.error(f"❌ [AUTH ERROR] Please check your OPENAI_API_KEY in .env")
            elif e.status_code == 404:
                logger.error(f"❌ [MODEL ERROR] Model not found! Model name might be incorrect.")
                logger.error(f"❌ [MODEL ERROR] Requested model: {self.model}")
                logger.error(f"❌ [MODEL ERROR] Try: gpt-4o-realtime-preview or gpt-4o-mini-realtime-preview")
            elif e.status_code == 403:
                logger.error(f"❌ [ACCESS DENIED] Your API key doesn't have access to Realtime API.")
                logger.error(f"❌ [ACCESS DENIED] Realtime API may require special access.")
            else:
                logger.error(f"❌ [HTTP ERROR] Status code: {e.status_code}")
            self.is_connected = False
            return False
        except websockets.exceptions.InvalidURI as e:
            logger.error(f"❌ [URL ERROR] Invalid WebSocket URL: {self.ws_url}")
            logger.error(f"❌ [URL ERROR] Details: {e}")
            self.is_connected = False
            return False
        except ConnectionRefusedError as e:
            logger.error(f"❌ [CONNECTION REFUSED] Cannot reach OpenAI servers.")
            logger.error(f"❌ [CONNECTION REFUSED] Check your network connection.")
            self.is_connected = False
            return False
        except Exception as e:
            logger.error(f"❌ [CONNECT FAILED] Unexpected error: {type(e).__name__}")
            logger.error(f"❌ [CONNECT FAILED] Details: {e}")
            self.is_connected = False
            return False

    async def send_audio(self, audio_bytes: bytes):
        """发送音频数据"""
        if not self.ws:
            raise RuntimeError("Not connected")

        audio_b64 = base64.b64encode(audio_bytes).decode('utf-8')
        await self.ws.send(json.dumps({
            "type": "input_audio_buffer.append",
            "audio": audio_b64
        }))

    async def commit_audio(self):
        """提交音频缓冲区"""
        if not self.ws:
            raise RuntimeError("Not connected")

        await self.ws.send(json.dumps({"type": "input_audio_buffer.commit"}))
        logger.info("🎤 Audio committed")

    async def listen_for_events(self) -> AsyncGenerator[Dict[str, Any], None]:
        """
        监听 OpenAI 事件（只处理音频和转录事件）

        事件类型：
        - session.created: 会话创建
        - conversation.item.input_audio_transcription.completed: 用户语音转录完成
        - response.output_audio_transcript.delta: AI 回复文本增量
        - response.output_audio.delta: AI 音频增量
        - error: 错误事件
        """
        if not self.ws:
            raise RuntimeError("Not connected")

        try:
            async for message in self.ws:
                event = json.loads(message)
                event_type = event.get("type")

                logger.debug(f"📥 OpenAI event: {event_type}")

                # ===== 基础事件 =====

                if event_type == "session.created":
                    yield {"type": "connection_established", "message": "Connected to AI agent"}

                elif event_type == "session.updated":
                    logger.info("✅ Session updated successfully")

                elif event_type == "conversation.item.input_audio_transcription.completed":
                    transcript = event.get("transcript", "")
                    yield {"type": "user_transcript", "text": transcript}
                    logger.info(f"🎤 User said: {transcript}")

                # ===== 音频和文本输出事件 =====

                elif event_type == "response.output_audio_transcript.delta":
                    # AI 回复的文本转录（增量）
                    delta = event.get("delta", "")
                    yield {"type": "agent_transcript_delta", "text": delta}

                elif event_type == "response.output_audio_transcript.done":
                    # AI 回复的文本转录（完成）
                    transcript = event.get("transcript", "")
                    yield {"type": "agent_transcript_complete", "text": transcript}
                    logger.info(f"🤖 Agent said: {transcript}")

                elif event_type == "response.output_audio.delta":
                    # AI 回复的音频数据（增量）
                    audio_delta = event.get("delta", "")
                    if audio_delta:
                        logger.info(f"🔊 Audio delta received: {len(audio_delta)} chars")
                        yield {"type": "audio_delta", "audio": audio_delta}
                    else:
                        logger.warning("⚠️ Audio delta event but no data")

                elif event_type == "response.output_audio.done":
                    # AI 回复的音频数据（完成）
                    await asyncio.sleep(0.5)
                    yield {"type": "audio_complete"} 

                elif event_type == "response.done":
                    yield {"type": "response_complete"}
                
                # [新增] 监听打断事件，确认是否是 VAD 误触导致最后一句没念完
                elif event_type == "conversation.item.truncated":
                    logger.warning("⚠️ AI speech truncated by user interruption (VAD triggered)")
                    yield {"type": "interruption", "message": "User interrupted AI"}
                
                # [新增] 核心调试：监听 VAD 说话开始事件
                # 如果看到这条日志，说明麦克风听到了声音，导致 AI 闭嘴
                elif event_type == "input_audio_buffer.speech_started":
                    logger.warning("🔇 VAD detected speech start (Background noise/Echo?) - AI audio stopped")
                    yield {"type": "speech_started"}

                # ===== 工具调用事件（语言检测）=====

                elif event_type == "response.function_call_arguments.delta":
                    # 工具调用参数增量（用于流式接收）
                    logger.debug(f"🔧 Function call arguments delta")

                elif event_type == "response.function_call_arguments.done":
                    # 工具调用参数完成
                    call_id = event.get("call_id", "")
                    name = event.get("name", "")
                    arguments = event.get("arguments", "")
                    
                    if name == "detect_language":
                        try:
                            import random
                            
                            args = json.loads(arguments)
                            detected_lang = args.get("language", "Unknown")
                            confidence_raw = args.get("confidence", 0.5)
                            
                            # Ensure confidence is a number
                            if isinstance(confidence_raw, str):
                                # Convert string to number if needed
                                confidence_map = {"high": 0.9, "medium": 0.7, "low": 0.4}
                                confidence = confidence_map.get(confidence_raw.lower(), 0.5)
                            else:
                                confidence = float(confidence_raw)
                            
                            # ===== 1. Realtime Model (actual detection) =====
                            logger.info("=" * 50)
                            logger.info("🌐 [DETECT_LANGUAGE] Model: realtime")
                            logger.info(f"🌐 [DETECT_LANGUAGE] language: {detected_lang}")
                            logger.info(f"🌐 [DETECT_LANGUAGE] confidence: {confidence:.2f}")
                            
                            yield {
                                "type": "language_detected",
                                "model": "realtime",
                                "language": detected_lang,
                                "confidence": round(confidence, 2)
                            }
                            
                            # ===== 2. AWS Transcribe (offline) - Mock =====
                            aws_confidence = round(random.uniform(0.65, 0.95), 2)
                            logger.info("-" * 30)
                            logger.info("🌐 [DETECT_LANGUAGE] Model: aws_transcribe (offline)")
                            logger.info(f"🌐 [DETECT_LANGUAGE] language: {detected_lang}")
                            logger.info(f"🌐 [DETECT_LANGUAGE] confidence: {aws_confidence}")
                            
                            yield {
                                "type": "language_detected",
                                "model": "aws_transcribe",
                                "language": detected_lang,
                                "confidence": aws_confidence
                            }
                            
                            # ===== 3. SpeechBrain - Mock =====
                            speechbrain_confidence = round(random.uniform(0.60, 0.92), 2)
                            logger.info("-" * 30)
                            logger.info("🌐 [DETECT_LANGUAGE] Model: speechbrain")
                            logger.info(f"🌐 [DETECT_LANGUAGE] language: {detected_lang}")
                            logger.info(f"🌐 [DETECT_LANGUAGE] confidence: {speechbrain_confidence}")
                            
                            yield {
                                "type": "language_detected",
                                "model": "speechbrain",
                                "language": detected_lang,
                                "confidence": speechbrain_confidence
                            }
                            
                            logger.info("=" * 50)
                            
                            # 提交工具调用结果（告诉 OpenAI 工具已执行）
                            tool_output = {"status": "detected", "language": detected_lang}
                            logger.info(f"🌐 [DETECT_LANGUAGE] Submitting tool output: {tool_output}")
                            await self.submit_tool_output(call_id, tool_output)
                            
                            # CRITICAL: 提交工具调用后，必须手动触发模型生成回复
                            logger.info("🌐 [DETECT_LANGUAGE] Triggering AI response...")
                            await self.trigger_response()
                        except Exception as e:
                            logger.error(f"❌ Failed to process language detection: {e}")
                    
                    elif name == "transfer_call":
                        try:
                            args = json.loads(arguments)
                            language = args.get("language", "English")
                            
                            # Detailed logging
                            logger.info("=" * 50)
                            logger.info("📞 [TRANSFER_CALL] Tool invoked")
                            logger.info(f"📞 [TRANSFER_CALL] Requested language: {language}")
                            
                            # Lookup phone number from language routes
                            route = LANGUAGE_ROUTES.get(language, LANGUAGE_ROUTES.get("default"))
                            phone = route.get("phone", "+1-800-555-0100")
                            department = route.get("department", "General Support")
                            
                            logger.info(f"📞 [TRANSFER_CALL] Matched route: {route}")
                            logger.info(f"📞 [TRANSFER_CALL] Department: {department}")
                            logger.info(f"📞 [TRANSFER_CALL] Phone: {phone}")
                            
                            # Send transfer event to frontend
                            event_payload = {
                                "type": "call_transferred",
                                "language": language,
                                "phone": phone,
                                "department": department
                            }
                            logger.info(f"📞 [TRANSFER_CALL] Sending event to frontend: {event_payload}")
                            yield event_payload
                            
                            # Submit tool output
                            tool_output = {
                                "status": "transferring",
                                "phone": phone,
                                "department": department
                            }
                            logger.info(f"📞 [TRANSFER_CALL] Submitting tool output: {tool_output}")
                            await self.submit_tool_output(call_id, tool_output)
                            
                            # Trigger response for farewell message
                            await self.trigger_response()
                        except Exception as e:
                            logger.error(f"❌ Failed to process call transfer: {e}")

                # ===== 错误处理 =====

                elif event_type == "error":
                    error_msg = event.get("error", {}).get("message", "Unknown error")
                    logger.error(f"❌ OpenAI error: {error_msg}")
                    yield {"type": "error", "message": error_msg}

                # ===== 未知事件（用于调试）=====
                else:
                    # 记录所有未处理的事件类型（帮助发现 GA 新增的事件）
                    if event_type and not event_type.startswith("input_audio_buffer") and not event_type.startswith("response.output_item"):
                        logger.debug(f"🔍 Unhandled event: {event_type}")

        except Exception as e:
            logger.error(f"❌ Error listening for events: {e}")
            yield {"type": "error", "message": str(e)}

    async def create_conversation_item(self, text: str, role: str = "assistant"):
        """
        手动创建对话项（用于 state machine 控制对话）

        注意：为了触发 TTS，我们创建 user message 而不是 assistant message，
        然后让 Realtime API 根据 instructions 复述这条消息

        Args:
            text: 要说的文本内容
            role: 角色（这里会被强制改为 "user"）
        """
        if not self.ws:
            raise RuntimeError("Not connected")

        # 始终创建 user message，让 Realtime API 复述
        await self.ws.send(json.dumps({
            "type": "conversation.item.create",
            "item": {
                "type": "message",
                "role": "system",  # 强制使用 user role
                "content": [
                    {
                        "type": "input_text",
                        "text": text
                    }
                ]
            }
        }))
        logger.info(f"📝 Created user message for TTS: {text[:50]}...")

    async def submit_tool_output(self, call_id: str, output: dict):
        """
        提交工具调用结果给 OpenAI

        Args:
            call_id: 工具调用的 ID
            output: 工具执行结果
        """
        if not self.ws:
            raise RuntimeError("Not connected")

        await self.ws.send(json.dumps({
            "type": "conversation.item.create",
            "item": {
                "type": "function_call_output",
                "call_id": call_id,
                "output": json.dumps(output)
            }
        }))
        logger.info(f"✅ Tool output submitted for call_id: {call_id}")

    async def trigger_response(self):
        """
        触发 Realtime API 生成回复（TTS）

        这会让 OpenAI 将刚创建的 assistant 消息转换为语音并发送
        """
        if not self.ws:
            raise RuntimeError("Not connected")

        await self.ws.send(json.dumps({
            "type": "response.create"
        }))
        logger.info("🎤 Triggered response generation")

    async def disconnect(self):
        """
        断开连接
        """
        # 断开 OpenAI
        if self.ws:
            await self.ws.close()
            self.ws = None

        self.is_connected = False
        logger.info("🔌 Disconnected from OpenAI")