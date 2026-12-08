"""Operator-selected model defaults, scoped to one application instance."""

from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator

from ..core.models import DEFAULT_BY_KIND, MODELS, ModelKind, ModelSpec, resolve_model


class ModelPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    chat: str = DEFAULT_BY_KIND["chat"]
    image: str = DEFAULT_BY_KIND["image"]
    video: str = DEFAULT_BY_KIND["video"]
    image_format: Literal["url", "b64_json"] = "url"

    @model_validator(mode="after")
    def validate_kinds(self) -> ModelPreferences:
        for kind in DEFAULT_BY_KIND:
            name = getattr(self, kind)
            if name not in MODELS or MODELS[name].kind != kind:
                raise ValueError(f"{kind} must name a model of the same kind")
        return self


class ModelPreferenceStore:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._current = ModelPreferences()
        self._lock = asyncio.Lock()

    @property
    def current(self) -> ModelPreferences:
        return self._current

    async def load(self) -> None:
        if self._path.is_file():
            value = await asyncio.to_thread(self._path.read_text, encoding="utf-8")
            self._current = ModelPreferences.model_validate_json(value)
        else:
            self._current = ModelPreferences()

    async def save(self, prefs: ModelPreferences) -> None:
        async with self._lock:
            await asyncio.to_thread(self._write, prefs.model_dump_json(indent=2))
            self._current = prefs

    def _write(self, payload: str) -> None:
        fd, name = tempfile.mkstemp(dir=self._path.parent, prefix=".models.", suffix=".tmp")
        path = Path(name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                file.write(payload)
            path.replace(self._path)
        finally:
            path.unlink(missing_ok=True)

    def resolve(self, name: str | None, kind: ModelKind) -> ModelSpec:
        return resolve_model(name, kind, default=getattr(self._current, kind))
