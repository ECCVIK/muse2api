"""Operational settings that the console can inspect and update."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends

from ...accounts.proxies import ProxyPolicy
from ...core.models import ALIASES, MODELS
from ...errors import InvalidRequest
from ...services.container import Services
from ...services.model_preferences import ModelPreferences
from ..deps import get_services, require_admin_key

router = APIRouter(prefix="/admin/settings", tags=["admin"],
                   dependencies=[Depends(require_admin_key)])
Service = Annotated[Services, Depends(get_services)]


def _proxy_view(svc: Services) -> dict[str, Any]:
    return {
        "enabled": svc.settings.proxy_pool_enabled,
        "strict": svc.settings.proxy_require_binding,
        "policy": svc.proxies.policy.model_dump(),
        "last_sweep": svc.proxies.last_sweep,
        "pending": len(svc.pending_proxy_accounts()),
    }


@router.get("")
async def read_settings(svc: Service) -> dict[str, Any]:
    return {
        "proxy": _proxy_view(svc),
        "session": {
            "driver": svc.settings.driver,
            "browser_backend": svc.settings.browser_backend,
            "keepalive_enabled": svc.settings.keepalive_enabled,
            "keepalive_supported": svc.driver.capabilities.renew_session,
            "keepalive_interval": svc.settings.keepalive_interval,
            "login_timeout": svc.settings.login_timeout,
            "login_concurrency": svc.settings.login_concurrency,
        },
        "models": {
            "defaults": svc.models.current.model_dump(),
            "catalog": [{"id": model.id, "kind": model.kind, "description": model.description}
                        for model in MODELS.values()],
            "aliases": ALIASES,
        },
    }


def _require_proxy_pool(svc: Services) -> None:
    if not svc.settings.proxy_pool_enabled:
        raise InvalidRequest("the proxy pool is disabled", code="proxy_pool_disabled")


@router.put("/proxy")
async def save_proxy_policy(policy: ProxyPolicy, svc: Service) -> dict[str, Any]:
    _require_proxy_pool(svc)
    if policy.auto_pair and not policy.health_interval:
        raise InvalidRequest("automatic pairing requires scheduled proxy checks",
                             code="proxy_auto_pair_requires_probe")
    await svc.proxies.configure(policy)
    return {"proxy": _proxy_view(svc)}


@router.post("/proxy/probe")
async def probe_proxies(svc: Service) -> dict[str, Any]:
    _require_proxy_pool(svc)
    result = await svc.proxies.check(probe_ip=True)
    return {"checked": result, "proxy": _proxy_view(svc)}


@router.post("/proxy/pair")
async def pair_proxies(svc: Service) -> dict[str, Any]:
    _require_proxy_pool(svc)
    if svc.pending_proxy_accounts():
        await svc.proxies.check(probe_ip=True)
    pairs = await svc.pair_pending_proxies()
    return {"paired": len(pairs), "proxy": _proxy_view(svc)}


@router.put("/models")
async def save_models(value: ModelPreferences, svc: Service) -> dict[str, Any]:
    await svc.models.save(value)
    return {"defaults": svc.models.current.model_dump()}
