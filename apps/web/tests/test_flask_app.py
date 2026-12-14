import base64
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

# Add parent directory to sys.path so config and app can be imported
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app
import config


class TestFlaskWebApp(unittest.TestCase):
    def setUp(self):
        app.app.config['TESTING'] = True
        self.client = app.app.test_client()

    # ── Static File Tests ────────────────────────────────────────────────────
    def test_index_route(self):
        res = self.client.get('/')
        self.assertEqual(res.status_code, 200)
        self.assertIn(b'Legal Copilot BD', res.data)
        self.assertIn(b"API_BASE = 'api'", res.data)

    def test_index_html_route(self):
        res = self.client.get('/index.html')
        self.assertEqual(res.status_code, 200)
        self.assertIn(b'Legal Copilot BD', res.data)

    def test_scorces_css_route(self):
        res = self.client.get('/scorces/style.css')
        self.assertEqual(res.status_code, 200)
        self.assertIn(b'root', res.data)

    def test_live_scorces_css_route(self):
        res = self.client.get('/live/scorces/style.css')
        self.assertEqual(res.status_code, 200)

    def test_not_found_route(self):
        res = self.client.get('/scorces/non_existent.css')
        self.assertEqual(res.status_code, 404)

    # ── CORS & OPTIONS Tests ─────────────────────────────────────────────────
    def test_options_api_php(self):
        res = self.client.options('/api.php')
        self.assertEqual(res.status_code, 204)
        self.assertEqual(res.headers.get('Access-Control-Allow-Origin'), '*')
        self.assertIn('POST', res.headers.get('Access-Control-Allow-Methods', ''))

    def test_options_api(self):
        res = self.client.options('/api')
        self.assertEqual(res.status_code, 204)
        self.assertEqual(res.headers.get('Access-Control-Allow-Origin'), '*')

    # ── Validation Tests ─────────────────────────────────────────────────────
    def test_empty_question(self):
        res = self.client.post('/api.php', data={'question': ''})
        self.assertEqual(res.status_code, 400)
        data = res.get_json()
        self.assertEqual(data.get('error'), 'Question is required')

    def test_empty_question_api_route(self):
        res = self.client.post('/api', data={'question': ''})
        self.assertEqual(res.status_code, 400)
        data = res.get_json()
        self.assertEqual(data.get('error'), 'Question is required')

    def test_long_question(self):
        res = self.client.post('/api.php', data={'question': 'a' * 4001})
        self.assertEqual(res.status_code, 400)
        data = res.get_json()
        self.assertEqual(data.get('error'), 'Question too long (max 4000 chars)')

    # ── Notice Keyword Detection Tests ───────────────────────────────────────
    def test_is_notice_related(self):
        self.assertTrue(app.is_notice_related("What is the latest notice?"))
        self.assertTrue(app.is_notice_related("When is the next exam routine?"))
        self.assertTrue(app.is_notice_related("How to check semester result and cgpa?"))
        self.assertTrue(app.is_notice_related("Upcoming university seminar"))
        self.assertFalse(app.is_notice_related("How do I write a binary search in Python?"))
        self.assertFalse(app.is_notice_related("Tell me a funny joke"))

    # ── General Mode Mocked Test ─────────────────────────────────────────────
    @patch('app.call_groq')
    def test_general_chat_mode(self, mock_groq):
        mock_groq.return_value = {'answer': 'Daffodil International University is in Dhaka.'}
        res = self.client.post(
            '/api.php',
            data={
                'question': 'Tell me about DIU',
                'mode': 'general',
                'history': json.dumps([{'role': 'user', 'content': 'Hi'}, {'role': 'assistant', 'content': 'Hello!'}]),
            }
        )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data['mode'], 'general')
        self.assertIn('Daffodil International University', data['answer'])
        self.assertEqual(data['sources'], [])
        self.assertEqual(data['notices'], [])
        self.assertIsInstance(data['related'], list)

    # ── RAG Mode Mocked Tests ────────────────────────────────────────────────
    @patch('requests.post')
    @patch('app.call_groq')
    def test_rag_mode_offline_fallback(self, mock_groq, mock_post):
        mock_post.side_effect = Exception("Connection refused")
        mock_groq.return_value = {'answer': 'General knowledge answer'}

        res = self.client.post(
            '/api.php',
            data={
                'question': 'What are the rules of admission?',
                'mode': 'rag',
            }
        )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data['mode'], 'rag')
        self.assertIn('RAG server unavailable', data['answer'])
        self.assertIn('General knowledge answer', data['answer'])

    @patch('requests.post')
    def test_rag_mode_success(self, mock_post):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            'answer': 'According to the university policy, attendance must be 75%.',
            'sources': [{
                'source': 'Handbook.pdf',
                'page': 12,
                'url': 'http://diu.edu.bd/handbook.pdf',
                'snippet': 'Attendance requirement is 75%',
                'cited': True,
            }],
            'related': ['Can attendance be waived?'],
            'model_name': 'GPT-OSS 120B',
        }
        mock_post.return_value = mock_resp

        res = self.client.post(
            '/api.php',
            data={
                'question': 'What is the attendance requirement?',
                'mode': 'rag',
            }
        )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data['mode'], 'rag')
        self.assertIn('attendance must be 75%', data['answer'])
        self.assertEqual(len(data['sources']), 1)
        self.assertEqual(data['sources'][0]['title'], 'Handbook.pdf · p.12')

    # ── Web Mode Mocked Test ─────────────────────────────────────────────────
    @patch('app.search_via_ddg')
    @patch('app.call_groq')
    def test_web_mode(self, mock_groq, mock_ddg):
        mock_ddg.return_value = [{
            'title': 'DIU News',
            'url': 'https://diu.edu.bd/news/1',
            'snippet': 'Campus news updates',
        }]
        mock_groq.return_value = {'answer': 'Recent DIU news [1]'}

        res = self.client.post(
            '/api.php',
            data={
                'question': 'Latest sports news at DIU',
                'mode': 'web',
            }
        )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data['mode'], 'web')
        self.assertIn('Recent DIU news', data['answer'])
        self.assertEqual(len(data['sources']), 1)
        self.assertEqual(data['sources'][0]['favicon'], '🎓')


    # ── Notice Mode Mocked Test ──────────────────────────────────────────────
    @patch('app.scrape_notices')
    @patch('app.call_groq')
    def test_notice_mode(self, mock_groq, mock_scrape):
        mock_scrape.return_value = [{
            'title': 'Midterm Examination Routine Spring 2026',
            'url': 'https://noticeboard.diu.edu.bd/notice/123',
            'date': '2026-03-15',
            'category': 'Exam',
            'summary': 'Midterm exam starts from March 20',
        }]
        mock_groq.return_value = {'answer': 'Here is the **Midterm Examination Routine**.'}

        res = self.client.post(
            '/api.php',
            data={
                'question': 'When is the midterm exam schedule?',
                'mode': 'general',  # Notice detection should auto-switch to notice mode
            }
        )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data['mode'], 'notice')
        self.assertIn('Midterm Examination Routine', data['answer'])
        self.assertEqual(len(data['notices']), 1)
        self.assertEqual(data['sources'][0]['title'], 'DIU Notice Board')

    # ── TTS Endpoint Tests ───────────────────────────────────────────────────
    def test_tts_empty_text(self):
        res = self.client.post('/api/tts', json={'text': ''})
        self.assertEqual(res.status_code, 400)
        data = res.get_json()
        self.assertEqual(data.get('error'), 'Text is required')

    def test_tts_missing_gemini_key_fallback(self):
        with patch.object(config, 'GEMINI_API_KEY', ''):
            res = self.client.post('/api/tts', json={'text': 'Hello world'})
            self.assertEqual(res.status_code, 200)
            data = res.get_json()
            self.assertTrue(data.get('fallback'))
            self.assertIn('GEMINI_API_KEY', data.get('error', ''))

    @patch('requests.post')
    def test_tts_gemini_success(self, mock_post):
        mock_resp = MagicMock()
        mock_resp.ok = True
        mock_resp.status_code = 200
        # Dummy 16-bit PCM bytes
        dummy_pcm = b'\x00\x00' * 100
        mock_resp.json.return_value = {
            'candidates': [{
                'content': {
                    'parts': [{
                        'inlineData': {
                            'mimeType': 'audio/pcm;rate=24000',
                            'data': base64.b64encode(dummy_pcm).decode('ascii')
                        }
                    }]
                }
            }]
        }
        mock_post.return_value = mock_resp

        with patch.object(config, 'GEMINI_API_KEY', 'fake_gemini_key'):
            res = self.client.post('/api/tts', json={'text': 'The Penal Code of Bangladesh', 'gender': 'female'})
            self.assertEqual(res.status_code, 200)
            data = res.get_json()
            self.assertEqual(data.get('source'), 'gemini')
            self.assertEqual(data.get('mime_type'), 'audio/wav')
            self.assertTrue(len(data.get('audio_base64', '')) > 0)

    # ── Gemini Live Voice Tests ──────────────────────────────────────────────
    def test_index_contains_live_voice_ui(self):
        res = self.client.get('/')
        self.assertEqual(res.status_code, 200)
        self.assertIn(b'id="home-voice-btn"', res.data)
        self.assertIn(b'id="chat-voice-btn"', res.data)
        self.assertIn(b'id="live-voice-overlay"', res.data)
        self.assertIn(b'openLiveVoice()', res.data)

    def test_live_status_endpoint(self):
        with patch.object(config, 'GEMINI_API_KEY', ''):
            res = self.client.get('/api/live/status')
            self.assertEqual(res.status_code, 200)
            data = res.get_json()
            self.assertFalse(data['configured'])

        with patch.object(config, 'GEMINI_API_KEY', 'test_live_key'):
            res = self.client.get('/api/live/status')
            self.assertEqual(res.status_code, 200)
            data = res.get_json()
            self.assertTrue(data['configured'])
            self.assertTrue(data['websocket_available'])

    def test_build_live_setup_payload(self):
        payload = app.build_live_setup_payload(
            'gemini-3.1-flash-live-preview',
            gender='female',
            mode='rag',
            history=[{'role': 'user', 'content': 'What is Section 302 of Penal Code?'}],
        )
        setup = payload['setup']
        self.assertEqual(setup['model'], 'models/gemini-3.1-flash-live-preview')
        self.assertEqual(setup['generationConfig']['responseModalities'], ['AUDIO'])
        voice_cfg = setup['generationConfig']['speechConfig']['voiceConfig']['prebuiltVoiceConfig']
        self.assertEqual(voice_cfg['voiceName'], 'Kore')
        self.assertIn('inputAudioTranscription', setup)
        self.assertIn('outputAudioTranscription', setup)
        sys_txt = setup['systemInstruction']['parts'][0]['text']
        self.assertIn('Section 302', sys_txt)
        fn_names = [f['name'] for f in setup['tools'][0]['functionDeclarations']]
        self.assertIn('search_legal_documents', fn_names)
        self.assertIn('search_web_legal', fn_names)

    @patch('requests.get')
    def test_get_gemini_live_models_discovery(self, mock_get):
        app._live_models_cache['ts'] = 0.0
        app._live_models_cache['models'] = []

        mock_resp = MagicMock()
        mock_resp.ok = True
        mock_resp.json.return_value = {
            'models': [
                {
                    'name': 'models/gemini-2.0-flash-live-001',
                    'supportedGenerationMethods': ['bidiGenerateContent'],
                },
                {
                    'name': 'models/gemini-3.1-flash-live-preview',
                    'supportedGenerationMethods': ['bidiGenerateContent'],
                },
                {
                    'name': 'models/gemini-2.5-pro',
                    'supportedGenerationMethods': ['generateContent'],
                },
            ]
        }
        mock_get.return_value = mock_resp

        with patch.object(config, 'GEMINI_LIVE_MODEL', ''):
            models = app.get_gemini_live_models('fake_key')
            self.assertEqual(models[0], 'models/gemini-3.1-flash-live-preview')
            self.assertNotIn('models/gemini-2.5-pro', models)

    @patch('requests.post')
    def test_execute_live_tool_call_rag(self, mock_post):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            'answer': 'Section 497 CrPC governs bail in non-bailable cases.',
            'sources': [{'source': 'CrPC_1898.pdf', 'page': 142, 'cited': True}],
        }
        mock_post.return_value = mock_resp

        result, sources = app.execute_live_tool_call('search_legal_documents', {'query': 'bail CrPC 497'})
        self.assertIn('Section 497', result['answer'])
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]['title'], 'CrPC_1898.pdf · p.142')

    def test_ws_live_bridge_roundtrip(self):
        import queue
        import socket
        import threading
        from werkzeug.serving import make_server
        import websocket as ws_lib

        # Find an ephemeral free port
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(('127.0.0.1', 0))
            port = s.getsockname()[1]

        server = make_server('127.0.0.1', port, app.app, threaded=True)
        srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
        srv_thread.start()

        # Fake upstream Gemini WebSocket
        real_create_connection = ws_lib.create_connection
        upstream_sent = []
        incoming_q = queue.Queue()
        incoming_q.put(b'{"setupComplete": {}}')
        incoming_q.put(json.dumps({
            'serverContent': {
                'inputTranscription': {'text': 'What is bail?'},
                'modelTurn': {
                    'parts': [
                        {'thought': True, 'text': 'internal reasoning'},
                        {'inlineData': {'mimeType': 'audio/pcm;rate=24000', 'data': 'AAAA'}},
                    ]
                },
                'outputTranscription': {'text': 'Bail is temporary release.'},
                'turnComplete': True,
            }
        }).encode('utf-8'))

        class FakeUpstreamWS:
            def settimeout(self, t):
                pass

            def send(self, data):
                upstream_sent.append(json.loads(data))

            def recv(self):
                return incoming_q.get(timeout=5)

            def close(self):
                incoming_q.put('')

        try:
            # 1. Without API key -> returns NO_API_KEY error
            with patch.object(config, 'GEMINI_API_KEY', ''):
                c1 = real_create_connection(f'ws://127.0.0.1:{port}/ws/live', timeout=5)
                err_msg = json.loads(c1.recv())
                self.assertEqual(err_msg['type'], 'error')
                self.assertEqual(err_msg['code'], 'NO_API_KEY')
                c1.close()

            # 2. With API key & mocked Gemini upstream -> full audio & transcript roundtrip
            with patch.object(config, 'GEMINI_API_KEY', 'fake_live_key'), \
                 patch.object(app, 'get_gemini_live_models', return_value=['models/gemini-3.1-flash-live-preview']), \
                 patch('app.ws_client.create_connection', return_value=FakeUpstreamWS()):

                c2 = real_create_connection(f'ws://127.0.0.1:{port}/ws/live', timeout=5)
                c2.send(json.dumps({'type': 'init', 'gender': 'male', 'mode': 'general', 'history': []}))

                received_types = []
                for _ in range(5):
                    frame = json.loads(c2.recv())
                    received_types.append(frame['type'])
                    if frame['type'] == 'turn_complete':
                        break

                self.assertIn('ready', received_types)
                self.assertIn('input_transcript', received_types)
                self.assertIn('audio', received_types)
                self.assertIn('output_transcript', received_types)
                self.assertIn('turn_complete', received_types)

                # Send client audio chunk and ensure it maps to realtimeInput.audio
                c2.send(json.dumps({'type': 'audio', 'data': 'BBBB', 'mimeType': 'audio/pcm;rate=16000'}))
                c2.send(json.dumps({'type': 'stop'}))
                c2.close()

                # Wait briefly for server loop to flush
                srv_check_deadline = app.time.time() + 1.0
                while app.time.time() < srv_check_deadline and len(upstream_sent) < 2:
                    app.time.sleep(0.02)

                self.assertIn('setup', upstream_sent[0])
                self.assertEqual(upstream_sent[1]['realtimeInput']['audio']['data'], 'BBBB')
        finally:
            server.shutdown()


if __name__ == '__main__':
    unittest.main()
