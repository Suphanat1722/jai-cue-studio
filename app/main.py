from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .api import health, jobs, profiles, settings
from .core.config import STATIC_DIR, ensure_directories
from .core.logging import configure_logging
from .repositories import database
from .services.inference import inference_service
from .services.worker import worker

APP_VERSION = "0.2.3"


@asynccontextmanager
async def lifespan(_: FastAPI):
    ensure_directories()
    database.init_db()
    inference_service.start()
    worker.start()
    yield
    worker.stop()
    inference_service.stop()


def create_app() -> FastAPI:
    configure_logging()
    application = FastAPI(title="JaiCue Studio", version=APP_VERSION, lifespan=lifespan)
    application.include_router(health.router)
    application.include_router(profiles.router)
    application.include_router(jobs.router)
    application.include_router(settings.router)
    application.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
    return application


app = create_app()
