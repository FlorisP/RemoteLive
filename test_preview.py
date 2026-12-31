import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch,AsyncMock
from aiohttp.test_utils import TestClient,TestServer
from aiohttp import web
import preview as p


class PreviewTest(unittest.IsolatedAsyncioTestCase):
    def test_numeric_gestures_only(self):
        self.assertEqual(p.gesture([12,32,12,32,90]),['tap','12','32'])
        self.assertEqual(p.gesture([0,5,50,100,200])[0],'swipe')
        for bad in ([0,0,540,12,50],[-1,0,0,0,0],['shell'],[0,0,0,0,'12']):
            with self.assertRaises(ValueError):
                p.gesture(bad)

    async def test_no_access_without_gateway(self):
        app=web.Application()
        app.router.add_get('/preview',p.live)
        async with TestClient(TestServer(app)) as client:
            self.assertEqual((await client.get('/preview')).status,403)

    async def test_cache_exact_commit(self):
        import hashlib
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            (root/'config.json').write_text('{"demo":{"id":"example.app"}}')
            apk=root/'demo-preview.apk'
            apk.write_bytes(b'preview')
            sha='a'*40
            info=dict(path=str(apk),hash=hashlib.sha256(b'preview').hexdigest(),sha=sha)
            (root/'demo-preview.json').write_text(json.dumps(info))
            with patch.object(p,'root',root),patch.object(p,'api',return_value={'sha':sha}) as api:
                self.assertEqual(await p.preview(AsyncMock(),dict(id='example.app')),info)
                api.assert_called_once_with('demo','/commits/main')
