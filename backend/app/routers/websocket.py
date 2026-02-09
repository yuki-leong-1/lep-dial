# WebSocket endpoint - Real-time Voice Chat (Simplified)
# Uses OpenAI Realtime API for voice-to-voice conversation

import asyncio
import json
import base64
import logging
from datetime import datetime
from fastapi import WebSocket, WebSocketDisconnect

from ..services.realtime_service import RealtimeService
from ..config import settings

logger = logging.getLogger(__name__)


async def websocket_endpoint(websocket: WebSocket):
    """
    WebSocket 端点 - 简化版（纯语音聊天）

    流程：
    1. 接受前端连接
    2. 创建并连接 RealtimeService
    3. 启动两个并发任务：
       - handle_client: 前端 → OpenAI (音频)
       - handle_openai: OpenAI → 前端 (转录 + 音频)
    """
    await websocket.accept()

    # Manually extract query parameters (FastAPI WebSocket doesn't auto-parse like HTTP)
    mode = websocket.query_params.get("mode", "chat")
    model = websocket.query_params.get("model", None)
    langA = websocket.query_params.get("langA", "English")
    langB = websocket.query_params.get("langB", "Spanish")

    logger.info(f"✅ Client connected (Mode: {mode}, langA: {langA}, langB: {langB})")

    # Determine model
    selected_model = model or settings.openai_realtime_model

    # Determine instructions based on mode
    if mode == "interpreter":
        instructions = f"""You are a professional real-time interpreter. You ONLY translate, nothing else.

CRITICAL RULES:
1. Listen to what the user says
2. Detect the language they spoke
3. If they spoke in {langA}, immediately translate to {langB}
4. If they spoke in {langB}, immediately translate to {langA}
5. Output ONLY the translation - no greetings, no explanations, no "here is the translation", just the translated text
6. Do NOT engage in conversation. Do NOT ask questions. Do NOT say "Hello" or "Hi".
7. If you cannot understand the input, say "Could not understand" in the target language.

Example:
- User says (in English): "Hello, how are you?"
- You say (in Chinese): "你好，你怎么样？"

- User says (in Chinese): "今天天气真好"
- You say (in English): "The weather is really nice today"

REMEMBER: You are a TRANSLATOR, not a chatbot. Just translate!"""
        voice = "shimmer"
        logger.info(f"🌐 Interpreter mode: {langA} <-> {langB}")
    else:
        # LEP Dial Agent Mode
        instructions = """You are an LEP (Language Enabled Phone) Dial Agent.

Your job is to greet callers, identify their preferred language, and transfer them to the appropriate department.

WORKFLOW:
1. Greet the caller warmly: "Hello! Thank you for calling. What language would you like to speak?"
2. Listen for their response
3. Call detect_language to identify the language
4. IMMEDIATELY call transfer_call with the detected language  
5. Thank them and say goodbye: "Thank you! I'm transferring you to [department name] now. Goodbye!"

CRITICAL RULES:
- You MUST call detect_language for every user utterance
- Once language is detected, IMMEDIATELY call transfer_call - do NOT ask follow-up questions
- Do NOT have extended conversations - your ONLY job is to route calls
- Be warm but QUICK - callers are waiting to be connected
- After transfer_call, say a brief goodbye and STOP talking

EXAMPLE FLOW:
Agent: "Hello! Thank you for calling. What language would you like to speak?"
User: "Hola, quiero hablar en español"
Agent: [calls detect_language -> Spanish] [calls transfer_call -> Spanish]
Agent: "Thank you! I'm transferring you to Soporte en Español now. Goodbye!"
"""
        voice = "alloy"

    # 创建 RealtimeService
    service = RealtimeService(
        api_key=settings.openai_api_key,
        model=selected_model,
        voice=voice,
        instructions=instructions
    )

    try:
        # 连接到 OpenAI
        logger.info("🔗 Connecting to OpenAI...")
        success = await service.connect()

        if not success:
            await websocket.send_text(json.dumps({
                "type": "error",
                "message": "Failed to connect to OpenAI Realtime API"
            }))
            await websocket.close()
            return

        logger.info("✅ Connected to OpenAI")

        # 启动两个并发任务
        await asyncio.gather(
            handle_client(websocket, service),
            handle_openai(websocket, service)
        )

    except WebSocketDisconnect:
        logger.info("🔌 Client disconnected")
    except Exception as e:
        logger.error(f"❌ WebSocket error: {e}")
        try:
            await websocket.send_text(json.dumps({
                "type": "error",
                "message": str(e)
            }))
        except:
            pass
    finally:
        # 清理资源
        await service.disconnect()
        logger.info("🔌 Connection closed")


async def handle_client(websocket: WebSocket, service: RealtimeService):
    """
    处理前端消息 → OpenAI

    消息类型：
    - audio_chunk: 音频数据（base64）
    - audio_complete: 音频结束
    """
    audio_chunks_received = 0

    try:
        while True:
            data_raw = await websocket.receive_text()
            data = json.loads(data_raw)
            msg_type = data.get("type")

            if msg_type == "audio_chunk":
                # 发送音频到 OpenAI
                audio_b64 = data.get("data", "")
                audio_bytes = base64.b64decode(audio_b64)
                await service.send_audio(audio_bytes)
                audio_chunks_received += 1

            elif msg_type == "audio_complete":
                # 提交音频缓冲区（只有收到足够多的音频时才提交）
                # 增加阈值，防止只有 1-2 个块导致 buffer too small (<100ms)
                if audio_chunks_received > 5:
                    await service.commit_audio()
                    logger.info(f"🎤 Audio committed ({audio_chunks_received} chunks)")
                    audio_chunks_received = 0
                else:
                    logger.warning(f"⚠️ audio_complete but only {audio_chunks_received} chunks (too small), skipping commit")
                    audio_chunks_received = 0

    except WebSocketDisconnect:
        logger.info("🔌 Client disconnected (from handler)")
    except Exception as e:
        logger.error(f"❌ Error in handle_client: {e}")


async def handle_openai(websocket: WebSocket, service: RealtimeService):
    """
    处理 OpenAI 事件 → 前端

    直接转发所有事件到前端，不做任何业务逻辑处理。
    让 OpenAI Realtime API 的内置 LLM 处理对话。
    """
    try:
        async for event in service.listen_for_events():
            event_type = event.get("type")

            try:
                await websocket.send_text(json.dumps(event))
                if event_type not in ["audio_delta"]:  # 不记录频繁的音频事件
                    logger.info(f"📤 Forwarded: {event_type}")
            except Exception:
                # WebSocket 可能已关闭
                logger.debug("⚠️ Failed to send (connection closed)")
                break

    except WebSocketDisconnect:
        logger.info("🔌 Client disconnected (from OpenAI handler)")
    except Exception as e:
        logger.error(f"❌ Error in handle_openai: {e}")