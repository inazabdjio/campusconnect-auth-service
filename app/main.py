from contextlib import asynccontextmanager
import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from app.core.config import get_settings
from app.infrastructure.api.routes.auth_routes import router as auth_router
from app.infrastructure.api.routes.health_routes import router as health_router
from app.infrastructure.db.orm_models import Base
from app.infrastructure.db.session import engine
from app.infrastructure.discovery.eureka_client import EurekaClient

settings = get_settings()
eureka_host_name = (
    os.getenv("EUREKA_INSTANCE_HOSTNAME")
    or os.getenv("INSTANCE_HOST")
    or os.getenv("RENDER_EXTERNAL_HOSTNAME")
)
eureka_client = EurekaClient(
    enabled=settings.eureka_enabled,
    eureka_url=settings.eureka_server_url,
    app_name=settings.service_name,
    port=settings.service_port,
    host_name=eureka_host_name,
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    try:
        Base.metadata.create_all(bind=engine)
    except Exception:
        pass
    eureka_client.start()
    try:
        yield
    finally:
        eureka_client.stop()


app = FastAPI(title="CampusConnect Auth Service", version="1.0.0", lifespan=lifespan)

# Configuration CORS compatible local + Render
default_origins = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:5173",
]
extra_origins = [
    o.strip()
    for o in os.getenv("CORS_ORIGINS", "").split(",")
    if o.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=default_origins + extra_origins,
    allow_origin_regex=r"https://.*\.onrender\.com",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health_router)
app.include_router(auth_router)


@app.get("/mobile-test", include_in_schema=False)
def mobile_test_page():
    return FileResponse(Path(__file__).resolve().parent.parent / "mobile_test.html")