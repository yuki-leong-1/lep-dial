"""
Pydantic Models / Schemas
"""
from pydantic import BaseModel


class HealthResponse(BaseModel):
    """Response model for health check."""
    status: str
