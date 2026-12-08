from fastapi import APIRouter

from . import (
    admin,
    admin_login,
    admin_proxies,
    admin_settings,
    chat,
    dashboard,
    health,
    images,
    media,
    models,
    responses,
    videos,
)


def build_router() -> APIRouter:
    router = APIRouter()
    for module in (health, models, chat, responses, images, videos, media, admin, admin_proxies,
                   admin_login, admin_settings, dashboard):
        router.include_router(module.router)
    return router
