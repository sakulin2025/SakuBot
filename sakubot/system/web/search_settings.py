"""Configuration and credentials for the built-in search services."""

from urllib.parse import urlsplit


class SearchSettings:
    def setup_search(self):
        self.api('config', self.read_search_config)
        self.api('config', self.save_search_config, methods=('POST',))

    def deepseek_providers(self):
        for provider in self.runtime.config.settings.providers:
            if not provider.enabled or not provider.api_key.strip():
                continue
            try:
                base = urlsplit(provider.api_base)
                if base.scheme == 'https' and base.hostname == 'api.deepseek.com' and base.port in (None, 443):
                    yield provider
            except ValueError:
                continue

    def deepseek_key(self, config):
        if config['deepseek_auth'] == 'provider':
            for provider in self.deepseek_providers():
                if provider.id == config['deepseek_provider_id']:
                    return provider.api_key.strip()
            raise ValueError('请选择已启用且已配置 API Key 的 DeepSeek 官方供应商')
        key = config['deepseek_api_key'].strip()
        if not key:
            raise ValueError('请填写 DeepSeek API Key')
        return key

    def search_config(self):
        settings = self.runtime.config.settings.web_search
        return {
            'provider': settings.provider,
            'api_key_configured': bool(settings.api_key.strip()),
            'deepseek_api_key_configured': bool(settings.deepseek_api_key.strip()),
            'deepseek_auth': settings.deepseek_auth,
            'deepseek_provider_id': settings.deepseek_provider_id,
            'providers': [{'id': provider.id, 'name': provider.name} for provider in self.deepseek_providers()],
            'legacy_searxng': bool(settings.searxng_url),
        }

    async def read_search_config(self, request):
        return self.search_config()

    async def save_search_config(self, request):
        payload = await request.json()
        fields = {'provider', 'api_key', 'deepseek_api_key', 'deepseek_auth', 'deepseek_provider_id'}
        if (not isinstance(payload, dict) or payload.keys() - fields
                or any(not isinstance(value, str) or len(value) > 4096 for value in payload.values())):
            raise ValueError('搜索配置无效')
        async with self.runtime.control.lock:
            settings = self.runtime.config.settings
            config = settings.web_search.model_dump()
            updates = self.search_updates(config, payload)
            if any(config[key] != value for key, value in updates.items()):
                self.runtime.control.configuration.save_managed(web_search=settings.web_search.model_copy(update=updates))
        return self.search_config()

    def search_updates(self, config, payload):
        provider = payload.get('provider')
        updates = {'provider': provider}
        if provider == 'tavily':
            key = payload.get('api_key', '').strip()
            if key:
                updates['api_key'] = key
            elif not config['api_key'].strip():
                raise ValueError('请填写 Tavily API Key')
        elif provider == 'deepseek':
            auth = payload.get('deepseek_auth', config['deepseek_auth'])
            if auth not in ('key', 'provider'):
                raise ValueError('请选择 DeepSeek 认证方式')
            updates['deepseek_auth'] = auth
            if auth == 'provider':
                updates['deepseek_provider_id'] = payload.get('deepseek_provider_id', config['deepseek_provider_id'])
            else:
                key = payload.get('deepseek_api_key', '').strip()
                if key:
                    updates['deepseek_api_key'] = key
            self.deepseek_key({**config, **updates})
        elif provider != 'searxng' or not config['searxng_url']:
            raise ValueError('请选择可用的搜索服务')
        return updates
