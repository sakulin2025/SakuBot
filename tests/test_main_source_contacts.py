import unittest
from types import SimpleNamespace

from sakubot.main_source_wakes import contacts


class MainSourceContactsTests(unittest.TestCase):
    def test_owner_requires_an_identified_sender(self):
        runtime = SimpleNamespace(conversation=SimpleNamespace(is_trusted=lambda source: source != 'qq.group_untrusted'))
        invocation = SimpleNamespace(metadata={})
        web = {'id': 1, 'kind': 'wake', 'source': 'web-chat', 'uid': 'web-chat:message',
               'actor': 'owner', 'meta': {'channel': 'web'}, 'target': 'main', 'at': 1, 'text': 'Hello'}
        builtin_web = {'id': 6, 'kind': 'wake', 'source': 'messaging',
                       'uid': 'main-source:messaging.web:web-chat:message', 'actor': 'owner',
                       'meta': {'conversation_source': 'messaging.web', 'source_trusted_at_receive': True,
                                'channel': 'web', 'role': 'user'}, 'target': 'main', 'at': 1, 'text': 'Hello'}
        forged_web = {'id': 7, 'kind': 'wake', 'source': 'messaging',
                      'uid': 'main-source:messaging.web:web-chat:forged', 'actor': 'owner',
                      'meta': {'conversation_source': 'messaging.web', 'source_trusted_at_receive': True,
                               'channel': 'group', 'role': 'user'}, 'target': 'main', 'at': 1, 'text': 'Hello'}

        def external(identifier, source, target, owner):
            key = source + '.' + target
            return {'id': identifier, 'kind': 'wake', 'source': source, 'uid': f'main-source:{key}:{identifier}',
                    'meta': {'conversation_source': key, 'source_trusted_at_receive': True, 'role': 'user',
                             'message': {'is_owner': owner}}, 'target': 'main', 'at': 1, 'text': 'Hello'}

        wakes = [web, external(2, 'qq', 'group_trusted', True), external(3, 'qq', 'group_trusted', False),
                 external(4, 'qq', 'group_untrusted', True), external(5, 'mattermost', 'room', True),
                 builtin_web, forged_web]
        observed = contacts(runtime, invocation, wakes)
        self.assertEqual([row['is_owner'] for row in observed], [True, True, False, False, False, True, False])
        self.assertEqual(observed[5]['source_id'], 'messaging.web')
        self.assertEqual(contacts(runtime, invocation, wakes), [])
