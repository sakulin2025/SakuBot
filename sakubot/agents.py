"""Live plugin agent declarations with persistent user overrides."""
import asyncio
import copy
import re
import uuid


class Agents:
    def __init__(self, runtime):
        self.runtime = runtime
        self.declarations = {}
        self.instances = {}
        self.revision = uuid.uuid4().hex

    def get(self, identifier, owner=None):
        if identifier != "main" and identifier not in self.declarations:
            self.raw(identifier)
        if identifier not in self.instances:
            from .agent_instance import AgentInstance
            self.instances[identifier] = AgentInstance(self, identifier)
        instance = self.instances[identifier]
        return instance.bind(owner or self.raw(identifier)["plugin_id"]) if owner else instance

    def reset(self):
        for instance in self.instances.values():
            instance.dispose()
        self.instances.clear()
        self.declarations.clear()
        self.changed()

    def changed(self):
        self.revision = uuid.uuid4().hex

    def definition(self, plugin, record):
        identifier = record.get("id", "")
        if not isinstance(identifier, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", identifier):
            raise ValueError("Agent ID 无效")
        name, description = record.get("name"), record.get("description", "")
        if not isinstance(name, str) or not name.strip() or len(name) > 100:
            raise ValueError("Agent 名称无效")
        if not isinstance(description, str) or len(description) > 10000:
            raise ValueError("Agent 描述无效")
        persona_id, model_id = record.get("persona_id", ""), record.get("model_id", "")
        if not isinstance(persona_id, str) or not isinstance(model_id, str):
            raise ValueError("Agent 默认配置无效")
        persona_mode = record.get('persona_mode') or ('library' if persona_id else 'default')
        if persona_mode not in ('default', 'library', 'managed'):
            raise ValueError('人格模式无效')
        if record.get('persona') is not None:
            raise ValueError('自管理人格需通过 Agent 实例设置')
        if persona_mode == 'library' and not persona_id:
            raise ValueError('请选择人格')
        if persona_mode != 'library':
            persona_id = ''
        return {"id": plugin + ":" + identifier, "local_id": identifier, "plugin_id": plugin,
            "name": name.strip(), "description": description, "persona_id": persona_id, "model_id": model_id,
            "persona_mode": persona_mode}

    def replace(self, plugin, records):
        # Validate the complete replacement before publishing any declaration.
        if not isinstance(records, list) or len(records) > 500:
            raise ValueError("Agent 声明列表无效")
        definitions = [self.definition(plugin, record) for record in records]
        if len({row["id"] for row in definitions}) != len(definitions):
            raise ValueError("Agent ID 重复")
        removed = {key for key, row in self.declarations.items() if row["plugin_id"] == plugin} - {row["id"] for row in definitions}
        self.cancel(removed)
        self._purge_ephemeral(removed)
        self.declarations = {key: row for key, row in self.declarations.items() if row["plugin_id"] != plugin}
        self.declarations.update({row["id"]: row for row in definitions})
        self.changed()
        self.runtime.store.log("info", plugin, "agents.updated", data={"agent_ids": [row["id"] for row in definitions]})

    def declare(self, plugin, identifier, name, description="", *, persona_id="", model_id="", persona_mode=""):
        row = self.definition(plugin, {"id": identifier, "name": name, "description": description,
            "persona_id": persona_id, "model_id": model_id, "persona_mode": persona_mode})
        self.declarations[row["id"]] = row
        self.changed()
        self.runtime.store.log("info", plugin, "agent.declared", data={"agent_id": row["id"]})
        return row["id"]

    def cancel(self, identifiers, *, preserve_leases=False):
        for identifier in identifiers:
            if not preserve_leases:
                self.runtime.tool_leases.clear_agent(identifier)
            instance = self.instances.pop(identifier, None)
            if instance:
                instance.dispose()
            for task in list(self.runtime.agent_jobs.get(identifier, set())):
                task.cancel()

    def remove(self, plugin, identifier=None, *, preserve_leases=False):
        if identifier is None:
            for instance in self.instances.values():
                instance.remove_owner(plugin)
        removed = {key for key, row in self.declarations.items()
            if row["plugin_id"] == plugin and (identifier is None or row["local_id"] == identifier)}
        self.cancel(removed, preserve_leases=preserve_leases)
        self._purge_ephemeral(removed)
        self.declarations = {key: row for key, row in self.declarations.items() if key not in removed}
        self.changed()

    def _purge_ephemeral(self, identifiers):
        for key,row in list(self.declarations.items()):
            if row.get("ephemeral") and row.get("source") in identifiers:
                self.remove_fork(key)
        for key in identifiers:
            if self.declarations.get(key, {}).get('ephemeral'):
                self.runtime.compression.clear_agent(key)
                for kv_key in ('agent:history:' + key, 'agent:pending:' + key):
                    self.runtime.store.execute('DELETE FROM kv WHERE key=?', (kv_key,))

    def raw(self, identifier):
        if identifier == "main":
            return {"id": "main", "local_id": "main", "plugin_id": "", "name": "主 Agent",
                "description": "", "persona_id": "", "model_id": "", "persona_mode": "default"}
        row = self.declarations.get(identifier)
        if row is None or (not row.get('ephemeral') and not self.runtime.registry.loaded(row["plugin_id"])):
            raise ValueError("Agent 未声明或所属插件未启用")
        return row

    def is_main(self, identifier):
        return identifier == "main" or self.declarations.get(identifier, {}).get("source") == "main"

    def source_of(self, identifier):
        return self.declarations.get(identifier, {}).get("source") or identifier

    def fork(self, source, owner, *, visible=False):
        origin = self.raw(source)
        if origin.get('persona_mode') == 'fork':
            raise ValueError('不能创建副本的副本')
        source_instance = self.get(source)
        identifier = 'fork:' + uuid.uuid4().hex[:12]
        self.declarations[identifier] = {'id': identifier, 'local_id': identifier, 'plugin_id': owner,
            'name': origin['name'], 'description': origin['description'], 'persona_id': '', 'model_id': '',
            'persona_mode': 'fork', 'source': source, 'ephemeral': True, 'visible': bool(visible)}
        instance = self.get(identifier, owner).instance
        instance.fork_source = source
        instance.ephemeral = True
        instance.tools_enabled = source_instance.tools_enabled
        instance.tool_loading = source_instance.tool_loading
        instance.plugin_context_enabled = source_instance.plugin_context_enabled
        instance.history = copy.deepcopy(source_instance.history)
        if source == 'main':
            memo,candidates=self.runtime.main_history(0)
            from .context_archive import working_summary
            instance.history = copy.deepcopy(([working_summary(memo['text'])] if memo['text'] else []) + candidates)
        instance.managed_prompt = source_instance.managed_prompt
        instance.managed_plugins = copy.deepcopy(source_instance.managed_plugins)
        instance.managed_mcp = copy.deepcopy(source_instance.managed_mcp)
        checkpoint = self.runtime.store.kv_get('compression:checkpoint:' + source)
        if checkpoint is not None:
            self.runtime.store.kv_set('compression:checkpoint:' + identifier, checkpoint)
        self.changed()
        self.runtime.store.log('info', owner or 'console', 'agent.forked', data={'agent_id': identifier, 'source': source})
        return self.get(identifier, owner)

    def remove_fork(self, identifier):
        row = self.declarations.get(identifier)
        if not row or not row.get('ephemeral'):
            return
        self.runtime.tool_leases.clear_agent(identifier)
        del self.declarations[identifier]
        instance = self.instances.pop(identifier, None)
        if instance:
            instance.active = False
            instance.tools.clear()
            instance.callbacks.clear()
            current = asyncio.current_task()
            for task in list(instance.tasks):
                if task is not current:
                    task.cancel()
        self.runtime.compression.clear_agent(identifier)
        for key in ('agent:history:' + identifier, 'agent:pending:' + identifier):
            self.runtime.store.execute('DELETE FROM kv WHERE key=?', (key,))
        self.changed()
        self.runtime.store.log('info', row['plugin_id'] or 'console', 'agent.fork.removed', data={'agent_id': identifier})

    def profile(self, identifier):
        row = self.raw(identifier)
        if row.get('persona_mode') == 'fork':
            base = self.profile(row['source'])
            instance = self.instances.get(identifier)
            return {**base, 'id': identifier, 'local_id': identifier, 'plugin_id': row['plugin_id'],
                'name': row['name'], 'description': row['description'], 'persona_mode': 'fork',
                'source': row['source'], 'ephemeral': True, 'visible': bool(row.get('visible')),
                'busy': instance.busy if instance else False, 'resetting': instance.resetting if instance else False,
                'ready': base['ready'] and bool(instance)}
        settings = self.runtime.config.settings
        override = settings.agent_settings.get(identifier)
        chosen_persona = override.persona_id if override else ""
        chosen_model = override.model_id if override else ""
        managed = row.get('persona_mode') == 'managed'
        if managed:
            chosen_persona = ''
        persona_id = ('managed:' + identifier) if managed else chosen_persona or row["persona_id"] or settings.main_persona_id
        model_id = chosen_model or row["model_id"] or settings.main_model_id
        _, model = settings.selected_model(model_id=model_id)
        personas = {item["id"]: item for item in self.runtime.personas.list()}
        instance = self.instances.get(identifier)
        persona = {'name': '自管理'} if managed else personas.get(persona_id)
        return {**row, "persona_id": chosen_persona, "model_id": chosen_model,
            "plugin_persona_id": row["persona_id"], "plugin_model_id": row["model_id"],
            "effective_persona_id": persona_id, "effective_model_id": model_id,
            "persona_source": "override" if chosen_persona else "managed" if managed else "plugin" if row["persona_id"] else "default",
            "model_source": "override" if chosen_model else "plugin" if row["model_id"] else "default",
            "persona_name": persona["name"] if persona else "人格不可用",
            "model_name": (model.name or model.model_id) if model else "模型不可用",
            "busy": self.instances[identifier].busy if identifier in self.instances else False,
            "resetting": self.instances[identifier].resetting if identifier in self.instances else False,
            "ready": bool(model and persona and (not managed or (instance and instance.managed_prompt))), "enabled": settings.enabled if identifier == "main" else True}

    def list(self):
        result = [self.profile("main")]
        for key, row in self.declarations.items():
            if row.get('ephemeral'):
                if row.get('visible') and key in self.instances and self.instances[key].active:
                    result.append(self.profile(key))
            elif self.runtime.registry.loaded(row["plugin_id"]):
                result.append(self.profile(key))
        return result

    def visible_plugins(self, identifier):
        row = self.profile(identifier)
        if row['persona_mode'] == 'fork':
            if self.raw(row['source']).get('persona_mode') == 'managed':
                instance = self.instances.get(identifier)
                return copy.deepcopy(instance.managed_plugins) if instance else []
            return self.visible_plugins(row['source'])
        if row['persona_mode'] == 'managed':
            instance = self.instances.get(identifier)
            return copy.deepcopy(instance.managed_plugins) if instance else []
        return copy.deepcopy(self.runtime.personas.get(row['effective_persona_id']).get('visible_plugins'))

    def visible_mcp(self, identifier):
        row = self.raw(identifier)
        if row['persona_mode'] in ('managed', 'fork'):
            instance = self.instances.get(identifier)
            return copy.deepcopy(instance.managed_mcp) if instance else []
        return None

    def snapshot(self, identifier):
        row = copy.deepcopy(self.profile(identifier))
        if not row['ready']:
            raise ValueError('Agent 的人格或模型不可用，自管理人格由插件设置')
        if row['persona_mode'] == 'fork' and self.raw(row['source']).get('persona_mode') == 'managed':
            row['prompt'] = self.instances[identifier].managed_prompt
        else:
            row['prompt'] = self.instances[identifier].managed_prompt if row['persona_mode'] == 'managed' else self.runtime.personas.get(row['effective_persona_id'])['prompt']
        row['_visible_plugins'] = self.visible_plugins(identifier)
        row['_visible_mcp'] = self.visible_mcp(identifier)
        row['_tool_loading'] = self.get(identifier).tool_loading
        return row

    def persona_in_use(self, identifier):
        settings = self.runtime.config.settings
        return (any(value.persona_id == identifier and self.declarations.get(key, {}).get("persona_mode") != "managed"
                 for key, value in settings.agent_settings.items())
            or any(row["persona_id"] == identifier for row in self.declarations.values()))
