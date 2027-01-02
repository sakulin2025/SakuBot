import hashlib
import json
import time

from fastapi import Depends, HTTPException, Request
from .management.body import read_body
from pydantic import ValidationError

from .catalog import Catalog
from .config import ModelConfig, ProviderConfig


def signature(provider):
    return hashlib.sha256(json.dumps([provider.api_base, provider.api_key]).encode()).hexdigest()


def register_model_api(app, authorize, config, store, runtime, config_lock, apply_config):
    dependencies = [Depends(authorize)]

    def provider_by_id(identifier):
        provider = next((item for item in config.settings.providers if item.id == identifier), None)
        if not provider:
            raise HTTPException(404, "供应商不存在")
        return provider

    def cached(provider):
        data = store.kv_get("provider-models:" + provider.id, {})
        return data if data.get("signature") == signature(provider) else {"items": [], "fetched_at": 0}

    async def save_catalog(draft):
        entries = [*draft["models"], *(item.model_dump() for item in config.managed_models.values())]
        valid_ids = {item["id"] for item in entries}
        for field in ("main_model_id", "lightweight_model_id"):
            if draft[field] not in valid_ids:
                draft[field] = ""
        selected = next((item for item in entries if item["id"] == draft["main_model_id"]), None)
        provider = next((item for item in draft["providers"] if selected and item["id"] == selected["provider_id"]), None)
        if not selected or not selected["enabled"] or not selected["capabilities"]["text"] or not provider or not provider["enabled"]:
            draft["main_model_id"] = ""
        from .config import Settings
        candidate = Settings.model_validate(draft)
        candidate._managed_models = config.managed_models
        if not candidate.model_ready():
            draft["enabled"] = False
        light = next((item for item in entries if item["id"] == draft["lightweight_model_id"]), None)
        light_provider = next((item for item in draft["providers"] if light and item["id"] == light["provider_id"]), None)
        if not light or not light["enabled"] or not light["capabilities"]["text"] or not light_provider or not light_provider["enabled"]:
            draft["lightweight_model_id"] = ""
        return await apply_config(draft)

    @app.get("/api/model-catalog", dependencies=dependencies)
    async def catalog():
        data = config.public()
        return {key: data[key] for key in ("providers", "models", "main_model_id", "lightweight_model_id")}

    @app.post("/api/providers", dependencies=dependencies)
    async def save_provider(request: Request):
        data = await read_body(request)
        if not isinstance(data, dict):
            raise ValueError("供应商配置不正确")
        identifier = data.get("id")
        old = provider_by_id(identifier) if identifier else None
        if old and not data.get("api_key"):
            data["api_key"] = old.api_key
        try:
            record = ProviderConfig.model_validate(data)
        except ValidationError:
            raise ValueError("供应商配置不正确") from None
        draft = config.settings.model_dump()
        draft["providers"] = [row for row in draft["providers"] if row["id"] != record.id] + [record.model_dump()]
        if record.enabled and old and (old.api_base != record.api_base or old.api_key != record.api_key or not old.enabled):
            for model in config.settings.models:
                if model.provider_id == record.id and model.enabled and model.capabilities.embedding:
                    dimensions = len((await runtime.model.embed(record, model, ['SakuBot embedding health check']))[0])
                    next(row for row in draft['models'] if row['id'] == model.id)['embedding_dimensions'] = dimensions
        await save_catalog(draft)
        return {"id": record.id}

    @app.delete("/api/providers/{identifier}", dependencies=dependencies)
    async def delete_provider(identifier: str):
        provider_by_id(identifier)
        if any(model.provider_id == identifier for model in config.managed_models.values()):
            raise ValueError('供应商仍被插件管控的模型使用，请先调整插件设置')
        draft = config.settings.model_dump()
        draft["providers"] = [row for row in draft["providers"] if row["id"] != identifier]
        draft["models"] = [row for row in draft["models"] if row["provider_id"] != identifier]
        return await save_catalog(draft)

    @app.get("/api/providers/{identifier}/models", dependencies=dependencies)
    async def available_models(identifier: str):
        data = cached(provider_by_id(identifier))
        return {"items": data["items"], "fetched_at": data["fetched_at"]}

    @app.post("/api/providers/{identifier}/models/fetch", dependencies=dependencies)
    async def fetch_models(identifier: str):
        provider = provider_by_id(identifier)
        original = signature(provider)
        items = await Catalog(config).fetch(provider)
        async with config_lock:
            if signature(provider_by_id(identifier)) != original:
                raise RuntimeError("供应商配置已变更")
            store.kv_set("provider-models:" + identifier, {"items": items, "fetched_at": time.time(), "signature": original})
            # Metadata refresh does not restart/cancel running conversations.
            metadata = {row["model_id"]: row["metadata"] for row in items}
            settings = config.settings.model_copy(deep=True)
            for model in settings.models:
                if model.provider_id == identifier and model.model_id in metadata:
                    model.metadata = type(model.metadata).model_validate(metadata[model.model_id])
            config.save(settings)
            if runtime.model:
                runtime.model.settings = settings
        return {"items": items, "fetched_at": time.time()}

    @app.post("/api/models", dependencies=dependencies)
    async def save_model(request: Request):
        data = await read_body(request)
        if not isinstance(data, dict):
            raise ValueError("模型配置不正确")
        identifier = data.get("id")
        if isinstance(identifier, str) and (identifier.startswith("managed-") or identifier in config.managed_owners):
            raise ValueError('该模型由插件管理')
        provider = provider_by_id(data.get("provider_id"))
        if any((item.provider_id, item.model_id) == (provider.id, data.get("model_id"))
               for item in config.managed_models.values()):
            raise ValueError('该供应商模型已由插件管理')
        old = next((item for item in config.settings.models if item.id == data.get("id")), None)
        if data.get("id") and not old:
            raise HTTPException(404, "模型不存在")
        capabilities = data.get("capabilities")
        if "speech" not in data and isinstance(capabilities, dict) and not {"tts", "asr"} & capabilities.keys():
            if old and old.provider_id == provider.id and old.model_id == data.get("model_id"):
                capabilities.update(tts=old.capabilities.tts, asr=old.capabilities.asr)
                data["speech"] = old.speech
        match = next((item for item in cached(provider)["items"] if item["model_id"] == data.get("model_id")), None)
        data["metadata"] = match["metadata"] if match else (old.metadata.model_dump() if old and old.model_id == data.get("model_id") and old.provider_id == provider.id else {})
        try:
            record = ModelConfig.model_validate(data)
        except ValidationError:
            raise ValueError("模型配置不正确") from None
        if record.capabilities.embedding and record.enabled:
            if not provider.enabled:
                raise ValueError('供应商未启用')
            vectors = await runtime.model.embed(provider, record, ['SakuBot embedding health check'])
            record.embedding_dimensions = len(vectors[0])
        elif not record.capabilities.embedding:
            record.embedding_dimensions = 0
        elif old and old.provider_id == record.provider_id and old.model_id == record.model_id:
            record.embedding_dimensions = old.embedding_dimensions
        draft = config.settings.model_dump()
        draft["models"] = [row for row in draft["models"] if row["id"] != record.id] + [record.model_dump()]
        await save_catalog(draft)
        return {"id": record.id}

    @app.post("/api/models/import", dependencies=dependencies)
    async def import_models(request: Request):
        data = await read_body(request)
        provider = provider_by_id(data.get("provider_id"))
        identifiers = data.get("model_ids")
        if not isinstance(identifiers, list) or len(identifiers) > 1000 or not all(isinstance(item, str) for item in identifiers):
            raise ValueError("模型列表不正确")
        available = {row["model_id"]: row for row in cached(provider)["items"]}
        draft = config.settings.model_dump()
        existing = {model.model_id for model in config.settings.model_entries() if model.provider_id == provider.id}
        added = []
        for identifier in dict.fromkeys(identifiers):
            if identifier in existing:
                continue
            row = available.get(identifier)
            if not row:
                raise ValueError("请重新拉取供应商模型列表")
            record = ModelConfig(provider_id=provider.id, model_id=identifier, name=row["name"],
                                 metadata=row["metadata"], capabilities=row["capabilities"])
            if record.capabilities.embedding and record.enabled:
                record.embedding_dimensions = len((await runtime.model.embed(provider, record, ['SakuBot embedding health check']))[0])
            draft["models"].append(record.model_dump())
            added.append(record.id)
        await save_catalog(draft)
        return {"added": added}

    @app.delete("/api/models/{identifier}", dependencies=dependencies)
    async def delete_model(identifier: str):
        if identifier in config.managed_owners or identifier.startswith("managed-"):
            raise ValueError('该模型由插件管理')
        draft = config.settings.model_dump()
        draft["models"] = [row for row in draft["models"] if row["id"] != identifier]
        return await save_catalog(draft)
