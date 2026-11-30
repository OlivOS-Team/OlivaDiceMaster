import io
import json
import os
import runpy
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

import requests


ROOT = Path(__file__).resolve().parents[1] / 'OlivaDiceMaster'
DATA = types.SimpleNamespace(**runpy.run_path(str(ROOT / 'data.py')))
MASTER = types.SimpleNamespace(data=DATA)
CORE = types.SimpleNamespace()
with patch.dict(sys.modules, OlivaDiceMaster=MASTER, OlivaDiceCore=CORE):
    MASTER.webTool = types.SimpleNamespace(**runpy.run_path(str(ROOT / 'webTool.py')))
    MODEL = types.SimpleNamespace(**runpy.run_path(str(ROOT / 'msgReplyModel.py')))
    API = types.SimpleNamespace(**runpy.run_path(str(ROOT / 'webAPI.py')))
WEB = MASTER.webTool
PRIMARY = DATA.OOPM_DEFAULT_INDEX
BACKUP = DATA.OOPM_BACKUP_INDEX
PACKAGE = 'https://api.dice.center/OlivaDiceVer/main/Demo.opk'
RELEASE = 'https://release.example/demo.opk'
ENTRY = {'command': 'Demo', 'svn': 2, 'version': '1.1'}


def index(main=PACKAGE, other=RELEASE, other_svn=2):
    return {'model': {'Demo': {
        'main': dict(ENTRY, opk_path=main),
        'github': dict(ENTRY, svn=other_svn, opk_path=other),
    }}}


def package(namespace='Demo', svn=2):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as archive:
        archive.writestr('app.json', json.dumps(dict(ENTRY, namespace=namespace, svn=svn)))
        archive.writestr('main.py', '')
        archive.writestr('__init__.py', '')
    return buf.getvalue()


class OopmHttpsTests(unittest.TestCase):
    def setUp(self):
        self.routes = {}
        self.calls = []
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.target = Path(self.temp.name) / 'Demo.opk'
        self.target.write_bytes(b'old')

        def send(adapter, request, **kwargs):
            self.calls.append((request.url, kwargs))
            result = self.routes[request.url]
            if isinstance(result, Exception):
                raise result
            status, body, location = result
            response = requests.Response()
            response.status_code = status
            response.url = request.url
            response.request = request
            if location:
                response.headers['Location'] = location
            if not isinstance(body, bytes):
                body = json.dumps(body).encode()
            response.raw = io.BytesIO(body)
            return response

        adapter = patch.object(requests.adapters.HTTPAdapter, 'send', send)
        adapter.start()
        self.addCleanup(adapter.stop)
        env = patch.dict(os.environ, {'NO_PROXY': '*', 'REQUESTS_CA_BUNDLE': 'admin-ca.pem'})
        env.start()
        self.addCleanup(env.stop)

    def unchanged(self):
        self.assertEqual(self.target.read_bytes(), b'old')
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])

    def test_default_mirror_and_relative_download(self):
        self.routes[PRIMARY] = (200, index(main='main/Demo.opk'), None)
        self.routes[PACKAGE] = (200, package(), None)
        model = WEB.get_index()['Demo']
        WEB.install_opk(model, 'Demo', self.target)
        self.assertTrue(zipfile.is_zipfile(self.target))
        self.assertEqual([url for url, kw in self.calls], [PRIMARY, PACKAGE])
        self.assertTrue(all(kw['verify'] == 'admin-ca.pem' for url, kw in self.calls))

    def test_proxy_and_proxy_bypass_are_respected(self):
        proxy = 'http://proxy.example:3128'
        self.routes[PRIMARY] = (200, index(), None)
        with patch.dict(os.environ, {'HTTPS_PROXY': proxy, 'NO_PROXY': 'other.example'}, clear=True):
            WEB.get_index()
            self.assertEqual(self.calls[-1][1]['proxies']['https'], proxy)
            os.environ['NO_PROXY'] = 'api.dice.center'
            WEB.get_index()
            self.assertNotIn('https', self.calls[-1][1]['proxies'])

    def test_official_backup_and_matched_release(self):
        self.routes[PRIMARY] = requests.exceptions.SSLError('private diagnostic')
        self.routes[BACKUP] = (200, index(main=PACKAGE.replace('https:', 'http:')), None)
        self.routes[PACKAGE] = requests.ConnectionError()
        self.routes[RELEASE] = (302, b'', 'https://cdn.example/package')
        self.routes['https://cdn.example/package'] = (200, package(), None)
        WEB.install_opk(WEB.get_index()['Demo'], 'Demo', self.target)
        self.assertTrue(zipfile.is_zipfile(self.target))
        expected = [PRIMARY, BACKUP, PACKAGE, RELEASE, 'https://cdn.example/package']
        self.assertEqual([url for url, kw in self.calls], expected)

    def test_unknown_http_and_downgrade_on_second_hop(self):
        for model in (index(main='http://other.example/f'), index()):
            with self.subTest(model=model):
                self.routes[PACKAGE] = (302, b'', 'https://cdn.example/r')
                self.routes['https://cdn.example/r'] = (307, b'', 'http://cdn.example/final?token=secret')
                with self.assertRaisesRegex(WEB.UpdateError, 'HTTPS') as caught:
                    WEB.install_opk(model['model']['Demo'], 'Demo', self.target)
                self.assertNotIn('secret', str(caught.exception))
                self.assertTrue(all(url.startswith('https://') for url, kw in self.calls))
                self.unchanged()

    def test_checkout_never_follows_redirect(self):
        url = 'https://api.oliva.icu/checkout/?hash=synthetic&version=test'
        self.routes[url] = (302, b'', 'https://cdn.example/?hash=synthetic')
        with self.assertRaisesRegex(WEB.UpdateError, 'HTTP 302') as caught:
            WEB.checkout_svn('synthetic', 'test')
        self.assertNotIn('synthetic', str(caught.exception))
        self.assertEqual([r[0] for r in self.calls], [url])
        self.routes[url] = (200, {'code': 0, 'data': {'svn': 42}}, None)
        self.assertEqual(WEB.checkout_svn('synthetic', 'test'), 42)

    def test_distinct_errors_and_custom_source_no_fallback(self):
        url = 'https://custom.example/root/index?token=secret'
        cases = [
            (requests.exceptions.SSLError('secret'), 'TLS'), (requests.Timeout('secret'), '网络'),
            ((403, b'secret', None), 'HTTP 403'), ((200, b'<html>', None), 'JSON'),
            ((200, {'model': []}, None), '格式'),
            ((200, {'model': {'Bad': {'main': {'command': '../Bad'}}}}, None), '插件名'),
        ]
        with patch.object(DATA, 'OlivaDiceMaster_oopm_host', url):
            for response, marker in cases:
                self.routes[url] = response
                with self.subTest(marker=marker), self.assertRaisesRegex(WEB.UpdateError, marker) as caught:
                    WEB.get_index()
                self.assertNotIn('secret', str(caught.exception))
        self.assertEqual([r[0] for r in self.calls], [url] * len(cases))

    def test_no_invalid_replacement_or_version_mismatch_fallback(self):
        model = index(other_svn=1)['model']['Demo']

        def broken_stream(self, chunk_size):
            yield b'PK'
            raise requests.exceptions.ChunkedEncodingError('private diagnostic')

        self.routes[PACKAGE] = (200, package(), None)
        with patch.object(requests.Response, 'iter_content', broken_stream), self.assertRaisesRegex(
            WEB.UpdateError, '网络'
        ):
            WEB.install_opk(model, 'Demo', self.target)
        self.unchanged()
        for status, body, diagnostic in (
            (206, package(), 'HTTP 206'), (300, package(), 'HTTP 300'), (404, b'', 'HTTP 404'),
            (200, b'<html>', 'OPK'), (200, package()[:-10], 'OPK'), (200, package('Other'), '插件名'),
            (200, package(svn=1), '版本'),
        ):
            self.routes[PACKAGE] = (status, body, None)
            with self.subTest(status=status, diagnostic=diagnostic), self.assertRaisesRegex(
                WEB.UpdateError, diagnostic
            ):
                WEB.install_opk(model, 'Demo', self.target)
            self.unchanged()
        self.routes[PACKAGE] = (200, package(), None)
        with patch('os.replace', side_effect=PermissionError), self.assertRaisesRegex(WEB.UpdateError, '本地'):
            WEB.install_opk(model, 'Demo', self.target)
        self.unchanged()

    def test_stale_index_and_source_plugins_cannot_trigger_install(self):
        core = types.SimpleNamespace(crossHook=types.SimpleNamespace(dictHookList={'model': [('Demo', '2.0(3)')]}))
        self.routes[PRIMARY] = (200, index(), None)
        proc = Mock()
        globals_ = MODEL.replyOOPM_ShowUpdate_command.__globals__
        with patch.dict(globals_, OlivaDiceCore=core), patch.object(DATA, 'pluginAppDir', self.temp.name), \
                patch.object(DATA, 'globalProc', proc):
            def update():
                MODEL.replyOOPM_ShowUpdate_command(
                    None, proc, 'update', {}, {}, str.lstrip, lambda s, p: s[len(p):], str.startswith, None, False
                )

            update()
            self.unchanged()
            self.target.unlink()
            (self.target.parent / 'Demo').mkdir()
            (self.target.parent / 'Demo/app.json').write_text('{}')
            core.crossHook.dictHookList['model'] = [('Demo', '1.0(1)')]
            update()
            self.assertFalse(self.target.exists())
            self.assertEqual([r[0] for r in self.calls], [PRIMARY, PRIMARY])
            proc.set_restart.assert_not_called()

    def test_disabled_account_does_not_probe_or_update(self):
        core = types.SimpleNamespace(console=types.SimpleNamespace(getConsoleSwitchByHash=lambda _, bot: bot == 'on'))
        with patch.dict(API.getCheckAPI.__globals__, OlivaDiceCore=core), \
                patch('time.sleep', side_effect=StopIteration):
            with self.assertRaises(StopIteration):
                API.getCheckAPI({'on': None, 'off': None})
        self.assertEqual(self.calls, [])
