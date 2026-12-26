import base64
import io
import json
import unittest
import wave
from types import SimpleNamespace

import httpx
from fastapi import FastAPI

from tests.plugin_repositories import plugin
from sakubot.config import ModelConfig, ProviderConfig, Settings
from sakubot.speech import synthesize, transcribe
from sakubot.speech_api import register_speech_api


mimo = plugin('mimo_audio', 'transport')


def wav_sample():
    with io.BytesIO() as output:
        with wave.open(output, 'wb') as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(24000)
            audio.writeframes(b'\x00\x01' * 24)
        return output.getvalue()


def make_model(kind, api='mimo', **options):
    return ModelConfig(
        id='speech-' + kind, provider_id='speech-provider',
        model_id=f'mimo-v2.5-{kind}' if api == 'mimo' else 'compatible-' + kind,
        capabilities={'text': False, 'tools': False, kind: True},
        speech={'api': api, **options}, extra_body={'temperature': 0.2},
    )


def provider_response(**message):
    return httpx.Response(200, json={'choices': [
        {'message': message, 'finish_reason': 'stop'},
    ]})


class SpeechModelTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.provider = ProviderConfig(id='speech-provider', name='Mock speech',
                                       api_base='https://speech.invalid/v1', api_key='private-key')
        self.wav = wav_sample()
        self.encoded = base64.b64encode(self.wav).decode('ascii')
        self.requests = []
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(self.reply))
        self.addAsyncCleanup(self.client.aclose)

    def reply(self, request):
        self.requests.append(request)
        return self.response

    async def test_mimo_tts_uses_assistant_text_and_separate_style(self):
        self.response = provider_response(audio={'data': self.encoded})
        model = make_model('tts', voice='茉莉', instruction='用轻松的语气')
        result = await mimo.synthesize(self.client, self.provider, model.model_id, '语音试听',
                                       voice='茉莉', format='wav', instruction='用轻松的语气')
        self.assertEqual(result, self.wav)
        request, = self.requests
        self.assertEqual(request.url.path, '/v1/chat/completions')
        self.assertEqual(request.headers['Authorization'], 'Bearer private-key')
        self.assertEqual(json.loads(request.content), {
            'model': 'mimo-v2.5-tts',
            'messages': [{'role': 'user', 'content': '用轻松的语气'},
                         {'role': 'assistant', 'content': '语音试听'}],
            'audio': {'voice': '茉莉', 'format': 'wav'},
            'stream': False,
        })

    async def test_mimo_asr_sends_complete_audio_and_language_in_chat_request(self):
        self.response = provider_response(content='识别文本')
        model = make_model('asr', language='zh')
        result = await mimo.transcribe(self.client, self.provider, model.model_id, self.wav, 'zh')
        self.assertEqual(result, '识别文本')
        request, = self.requests
        self.assertEqual(request.url.path, '/v1/chat/completions')
        payload = json.loads(request.content)
        self.assertEqual(payload['model'], 'mimo-v2.5-asr')
        self.assertFalse(payload['stream'])
        self.assertEqual(payload['asr_options'], {'language': 'zh'})
        message, = payload['messages']
        self.assertEqual(message['role'], 'user')
        part, = message['content']
        self.assertEqual(part['type'], 'input_audio')
        self.assertEqual(part['input_audio']['data'], 'data:audio/wav;base64,' + self.encoded)

    async def test_openai_compatible_routes_use_speech_json_and_transcription_multipart(self):
        self.response = httpx.Response(200, content=self.wav)
        model = make_model('tts', api='openai', voice='nova', instruction='Gentle narration')
        await synthesize(self.client, self.provider, model, 'Preview')
        self.response = httpx.Response(200, json={'text': 'Transcript'})
        model = make_model('asr', api='openai', language='en')
        self.assertEqual(await transcribe(self.client, self.provider, model, self.wav, 'example.wav'),
                         'Transcript')
        speech_request, transcription_request = self.requests
        self.assertEqual(speech_request.url.path, '/v1/audio/speech')
        self.assertEqual(json.loads(speech_request.content), {
            'temperature': 0.2, 'model': 'compatible-tts', 'input': 'Preview',
            'voice': 'nova', 'response_format': 'wav', 'instructions': 'Gentle narration',
        })
        self.assertEqual(transcription_request.url.path, '/v1/audio/transcriptions')
        self.assertIn('multipart/form-data', transcription_request.headers['Content-Type'])
        self.assertIn(b'name="file"; filename="example.wav"', transcription_request.content)
        self.assertIn(b'name="language"\r\n\r\nen', transcription_request.content)
        self.assertIn(self.wav, transcription_request.content)

    async def test_rejects_invalid_input_and_malformed_provider_output(self):
        with self.assertRaises(ValueError):
            await mimo.transcribe(self.client, self.provider, 'mimo-v2.5-asr', b'invalid audio', 'auto')
        self.assertFalse(self.requests)
        self.response = provider_response(audio={'data': base64.b64encode(b'not audio').decode('ascii')})
        with self.assertRaisesRegex(RuntimeError, '有效的 WAV'):
            await mimo.synthesize(self.client, self.provider, 'mimo-v2.5-tts', 'Preview',
                                  voice='mimo_default', format='wav', instruction='')
        self.response = provider_response(audio={'data': base64.b64encode(self.wav[:-2]).decode('ascii')})
        with self.assertRaisesRegex(RuntimeError, 'WAV 音频不完整'):
            await mimo.synthesize(self.client, self.provider, 'mimo-v2.5-tts', 'Preview',
                                  voice='mimo_default', format='wav', instruction='')
        self.response = httpx.Response(200, json={'choices': []})
        with self.assertRaisesRegex(RuntimeError, '消息格式'):
            await mimo.transcribe(self.client, self.provider, 'mimo-v2.5-asr', self.wav, 'auto')
        self.response = provider_response(content='  ')
        with self.assertRaisesRegex(RuntimeError, '没有返回可识别的文字'):
            await mimo.transcribe(self.client, self.provider, 'mimo-v2.5-asr', self.wav, 'auto')

    async def test_provider_failure_omits_private_body_and_address(self):
        self.response = httpx.Response(401, text='private-key audio-text private-provider')
        with self.assertRaisesRegex(RuntimeError, 'HTTP 401') as error:
            await mimo.synthesize(self.client, self.provider, 'mimo-v2.5-tts', 'audio-text',
                                  voice='mimo_default', format='wav', instruction='')
        for private in ('private-key', 'audio-text', 'private-provider', 'speech.invalid'):
            self.assertNotIn(private, str(error.exception))

    async def test_status_matches_only_the_config_and_credentials_that_passed(self):
        app = FastAPI()
        records = {}
        store = SimpleNamespace(kv_get=records.get, kv_set=records.__setitem__)
        model = make_model('tts', api='openai')
        settings = Settings(providers=[self.provider], models=[model])
        config = SimpleNamespace(settings=settings, managed_owners={}, managed_models={})
        runtime = SimpleNamespace(model=SimpleNamespace(client=self.client), config=config)
        register_speech_api(app, lambda: None, config, store, runtime)

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://app.invalid') as api:
            async def state():
                response = await api.get('/api/models/speech/status')
                return response.json()['items'][model.id]['tts']['state']

            self.assertEqual(await state(), 'untested')
            self.response = httpx.Response(200, content=self.wav)
            draft = model.model_copy(deep=True)
            draft.speech.voice = 'Mia'
            response = await api.post('/api/models/speech/test', json={
                'kind': 'tts', 'model': draft.model_dump(), 'text': '试听文本',
            })
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['audio_base64'], self.encoded)
            self.assertEqual(await state(), 'untested')
            settings.models[0] = draft
            self.assertEqual(await state(), 'passed')
            settings.providers[0].api_key = 'changed-key'
            self.assertEqual(await state(), 'untested')
            self.assertNotIn('private-key', json.dumps(records))
            self.assertNotIn(self.encoded, json.dumps(records))
