"""Configuration and credentials for the built-in search services."""

from urllib.parse import urlsplit


class SearchSettings:
    def setup_search(self):
        self.config = self.configure({
            'provider': 'tavily', 'api_key': '',
            'deepseek_auth': 'key', 'deepseek_api_key': '', 'deepseek_provider_id': '',
            'searxng_url': '', 'searxng_api_key': '',
        }, secrets=('api_key', 'deepseek_api_key', 'searxng_api_key'))
        if 'base_url' in self.config:
            address = self.config.pop('base_url')
            if self.config['provider'] == 'searxng':
                self.config.update(searxng_url=address, searxng_api_key=self.config['api_key'], api_key='')
            self.config.save()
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
        return {
            'provider': self.config['provider'],
            'api_key_configured': bool(self.config['api_key'].strip()),
            'deepseek_api_key_configured': bool(self.config['deepseek_api_key'].strip()),
            'deepseek_auth': self.config['deepseek_auth'],
            'deepseek_provider_id': self.config['deepseek_provider_id'],
            'providers': [{'id': provider.id, 'name': provider.name} for provider in self.deepseek_providers()],
            'legacy_searxng': bool(self.config['searxng_url']),
        }

    async def read_search_config(self, request):
        return self.search_config()

    async def save_search_config(self, request):
        payload = await request.json()
        fields = {'provider', 'api_key', 'deepseek_api_key', 'deepseek_auth', 'deepseek_provider_id'}
        if (not isinstance(payload, dict) or payload.keys() - fields
                or any(not isinstance(value, str) or len(value) > 4096 for value in payload.values())):
            raise ValueError('搜索配置无效')
        provider = payload.get('provider')
        updates = {'provider': provider}
        if provider == 'tavily':
            key = payload.get('api_key', '').strip()
            if key:
                updates['api_key'] = key
            elif not self.config['api_key'].strip():
                raise ValueError('请填写 Tavily API Key')
        elif provider == 'deepseek':
            auth = payload.get('deepseek_auth', self.config['deepseek_auth'])
            if auth not in ('key', 'provider'):
                raise ValueError('请选择 DeepSeek 认证方式')
            updates['deepseek_auth'] = auth
            if auth == 'provider':
                updates['deepseek_provider_id'] = payload.get('deepseek_provider_id', self.config['deepseek_provider_id'])
            else:
                key = payload.get('deepseek_api_key', '').strip()
                if key:
                    updates['deepseek_api_key'] = key
            self.deepseek_key({**self.config, **updates})
        elif provider != 'searxng' or not self.config['searxng_url']:
            raise ValueError('请选择可用的搜索服务')
        previous = dict(self.config)
        self.config.update(updates)
        try:
            self.config.save()
        except Exception:
            self.config.clear()
            self.config.update(previous)
            raise
        return self.search_config()
