"""Health check response models."""

from datetime import datetime

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """Liveness probe response."""

    status: str = Field(description="Service status")
    version: str = Field(description="Application version")
    environment: str = Field(description="Deployment environment")


class ReadinessResponse(BaseModel):
    """Readiness probe response; see `api/health.readiness`."""

    status: str = Field(description="'ready' or 'not_ready'")
    mesh: str = Field(description="'up' when the Zenoh router has a session, else 'down'")
    store: str = Field(description="'ok', 'error', or 'disabled' (persistence off)")
    version: str = Field(description="Application version")
    environment: str = Field(description="Deployment environment")
    uptime_seconds: float = Field(description="Seconds since service start")
    timestamp: datetime = Field(description="Current server timestamp")
