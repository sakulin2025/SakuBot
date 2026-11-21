import unittest
from types import SimpleNamespace

from sakubot.plugin import Invocation, Registry, Tool


class ToolVisibilityTests(unittest.TestCase):
    def setUp(self):
        self.registry = Registry()
        self.registry.runtime = SimpleNamespace(agents=SimpleNamespace(
            source_of=lambda agent: agent, visible_plugins=lambda agent: [],
            is_main=lambda agent: agent == 'main',
        ))
        self.registry.plugins = [SimpleNamespace(id='demo')]
        self.registry.availability = lambda identifier: {'available': True}
        for name, audience in (('demo_public', 'all'), ('demo_main', 'main')):
            self.registry.add(Tool(name, '', {}, lambda *_: None, plugin_id='demo', audience=audience))

    def test_main_tool_does_not_grant_plugin_visibility(self):
        inv = Invocation('run', 'main')
        self.assertEqual(self.registry.visible_plugin_ids(inv), set())
        self.assertEqual([tool.name for tool in self.registry.model_tools(inv)], ['demo_main'])
        self.assertEqual(self.registry._tool_for_call('demo_main', inv).name, 'demo_main')
        with self.assertRaisesRegex(ValueError, '不可见'):
            self.registry._tool_for_call('demo_public', inv)

    def test_main_only_tool_is_not_available_to_other_callers(self):
        inv = Invocation('run', 'main', origin='script')
        self.assertEqual([tool.name for tool in self.registry.available(inv)], ['demo_public'])
        aux = Invocation('run', 'main', agent_id='demo:aux')
        self.assertEqual(self.registry.model_tools(aux), [])
