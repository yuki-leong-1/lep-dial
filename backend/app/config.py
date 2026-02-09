"""
Configuration Management
"""
import os
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()


class Settings:
    """Application settings."""

    # API Settings
    APP_NAME: str = "Direct Dial API"
    APP_VERSION: str = "1.0.0"
    APP_DESCRIPTION: str = "Real-time voice communication via OpenAI Realtime API"

    # Server Settings
    HOST: str = os.getenv("HOST", "0.0.0.0")
    PORT: int = int(os.getenv("PORT", "8000"))
    DEBUG: bool = os.getenv("DEBUG", "false").lower() == "true"

    # OpenAI Realtime API Settings
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
    openai_realtime_model: str = os.getenv("OPENAI_REALTIME_MODEL", "gpt-realtime")

    # CORS Settings
    CORS_ORIGINS: list = ["*"]


settings = Settings()
