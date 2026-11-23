import unittest
from types import SimpleNamespace

from extensions.mimo_audio import Extension
from sakubot.plugin import Invocation


class State:
    def __init__(self, values):
        self.values = values

    def get(self, key, default=None):
        return self.values.get(key, default)


class MimoVoiceResolutionTests(unittest.TestCase):
    def test_dashboard_and_agent_resolve_the_same_saved_voice(self):
        plugin = SimpleNamespace(
            config={'tts_voice': 'mimo_default', 'tts_instruction': '', 'tts_format': 'mp3'},
            state=State({'voice-default:main': {'voice_id': 'voice-' + 'a' * 32}}),
            runtime=SimpleNamespace(agents=SimpleNamespace(source_of=lambda identifier: identifier)),
            options=lambda invocation: {},
        )
        plugin.defaults = lambda kind: Extension.defaults(plugin, kind)
        plugin.owner = lambda invocation: Extension.owner(plugin, invocation)
        plugin.voice_key = lambda invocation: Extension.voice_key(plugin, invocation)

        dashboard = Invocation('dashboard:test', 'main', actor='owner', origin='dashboard')
        agent = Invocation('agent:test', 'main', origin='agent', agent_id='main')

        expected = {'voice': 'mimo_default', 'instruction': '', 'format': 'mp3',
                    'voice_id': 'voice-' + 'a' * 32}
        self.assertEqual(Extension.effective(plugin, dashboard, 'tts'), expected)
        self.assertEqual(Extension.effective(plugin, agent, 'tts'), expected)


if __name__ == '__main__':
    unittest.main()
