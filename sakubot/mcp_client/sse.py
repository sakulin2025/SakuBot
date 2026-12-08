"""Legacy HTTP+SSE using the official SDK and framework timeout settings."""
import json

import httpx2
from mcp.client.sse import sse_client


def sse_transport(row):
    async def request_timeout(request):
        if request.method == 'GET':
            # An idle notification stream is not an expired tool call.
            timeouts = dict(request.extensions.get('timeout', {}))
            timeouts['read'] = None
            request.extensions['timeout'] = timeouts

    def client_factory(headers=None, timeout=None, auth=None):
        return httpx2.AsyncClient(headers=headers, auth=auth, follow_redirects=False,
            timeout=httpx2.Timeout(row['connect_timeout'], read=row['call_timeout']),
            event_hooks={'request': [request_timeout]})

    return sse_client(row['url'], headers=json.loads(row['headers_json']),
                      timeout=row['connect_timeout'], httpx_client_factory=client_factory)
