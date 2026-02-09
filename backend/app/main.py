"""
FastAPI Backend Service for Direct Dial
Real-time voice communication via OpenAI Realtime API
"""
import logging
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI, Request, WebSocket
from fastapi.middleware.cors import CORSMiddleware

from .config import settings
from .models import HealthResponse
from .routers.websocket import websocket_endpoint
from .services.realtime_service import RealtimeService

# ============ Logging Configuration ============
logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

# Suppress noisy websockets library DEBUG logs
logging.getLogger("websockets").setLevel(logging.WARNING)
logging.getLogger("websockets.client").setLevel(logging.WARNING)


# ============ Lifespan Context Manager ============
@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """
    Modern Lifespan pattern for FastAPI.
    - Code before `yield` runs on startup
    - Code after `yield` runs on shutdown
    """
    logger.info("Starting up Direct Dial Service...")

    try:
        # ============ Test OpenAI Realtime API Connection ============
        logger.info("Testing OpenAI Realtime API connection...")
        test_service = RealtimeService(
            api_key=settings.openai_api_key,
            model=settings.openai_realtime_model,
            voice="alloy"
        )
        realtime_ok = await test_service.connect()
        if realtime_ok:
            logger.info("OpenAI Realtime API connection test PASSED!")
            await test_service.disconnect()
        else:
            logger.warning("OpenAI Realtime API connection test FAILED - check logs above for details")

    except Exception as e:
        logger.error(f"Failed to initialize: {e}", exc_info=True)
        raise

    yield  # Application is running

    # Cleanup on shutdown
    logger.info("Shutting down Direct Dial Service...")
    logger.info("Cleanup complete!")


# ============ FastAPI App ============
app = FastAPI(
    title=settings.APP_NAME,
    description=settings.APP_DESCRIPTION,
    version=settings.APP_VERSION,
    lifespan=lifespan
)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ============ Request Logging Middleware ============
@app.middleware("http")
async def log_requests(request: Request, call_next):
    logger.debug(f"Request: {request.method} {request.url.path}")
    response = await call_next(request)
    logger.debug(f"Response: {request.url.path} - Status: {response.status_code}")
    return response


# ============ Root Endpoints ============
@app.get("/")
async def root():
    """Root endpoint to check API status."""
    return {
        "status": "running",
        "service": settings.APP_NAME,
        "version": settings.APP_VERSION
    }


@app.get("/health", response_model=HealthResponse)
async def health_check():
    """Health check endpoint."""
    return HealthResponse(status="healthy")


# ============ WebSocket Route ============
@app.websocket("/ws")
async def websocket_route(websocket: WebSocket):
    """
    WebSocket endpoint for real-time voice communication.

    This endpoint connects the frontend to OpenAI Realtime API,
    acting as a bidirectional proxy for audio and event streaming.
    """
    logger.info("WebSocket connection initiated")
    await websocket_endpoint(websocket)


# ============ Run Server ============
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "backend.app.main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=settings.DEBUG
    )
