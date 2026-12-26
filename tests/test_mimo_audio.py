import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from tests.plugin_repositories import plugin
from sakubot.plugin import Invocation


mimo = plugin('mimo_audio')


class MimoVoiceResolutionTests(unittest.IsolatedAsyncioTestCase):
    async def test_dashboard_and_agent_resolve_the_same_saved_voice(self):
        # Current MiMo stores shared voice profiles in the plugin configuration.
        sample = 'voice-' + 'a' * 32
        extension = mimo.Extension.__new__(mimo.Extension)
        extension.config = {
            'tts_voice': 'mimo_default', 'tts_instruction': '', 'tts_format': 'mp3',
            'tts_model': 'tts', 'clone_model': 'clone',
            'voices': [{'id': 'preset'}, {'id': 'saved', 'voice_id': sample}],
        }
        extension.runtime = SimpleNamespace(model=SimpleNamespace(client=Mock()))
        extension.current_provider = Mock()
        extension.voices = Mock()
        extension.voices.read.return_value = b'sample'
        provider = Mock()
        dashboard = Invocation('dashboard:test', 'main', actor='owner', origin='dashboard')
        agent = Invocation('agent:test', 'main', origin='agent', agent_id='main')
        with patch.object(mimo.transport, 'audio_url', return_value='data:sample'), \
                patch.object(mimo.transport, 'synthesize', AsyncMock(return_value=b'audio')) as send:
            for invocation in (dashboard, agent):
                result = await extension.synthesize(invocation, provider, None, 'test', voice_id='saved')
                self.assertEqual(result['model'], 'clone')
                extension.voices.read.assert_called_with(sample)
                send.assert_awaited_with(extension.runtime.model.client, provider, 'clone', 'test',
                                         voice='data:sample', format='mp3', instruction='')
            self.assertEqual(send.await_count, 2)
