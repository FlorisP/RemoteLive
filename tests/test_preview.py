import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch,AsyncMock
from aiohttp.test_utils import TestClient,TestServer
from aiohttp import web
from previews import preview as p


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
                self.assertEqual(api.call_count,2)
                api.assert_called_with('demo','/commits/main')

    def test_same_inputs(self):
        old,new='a'*40,'b'*40
        doc=dict(filename='README.md',status='modified')
        for files,expected in [([doc],True),([dict(doc,filename='docs/setup.md')],True),
                ([doc,dict(doc,filename='lib/main.dart')],False),([dict(doc,status='renamed')],False),
                ([dict(doc,filename='test/unit.dart')],True),([dict(doc,filename='assets/logo.png')],False),
                ([dict(doc,filename='.github/workflows/preview.yml')],False),([doc]*300,False),([],False)]:
            with patch.object(p,'api',return_value=dict(status='ahead',files=files)):
                self.assertEqual(p.same_inputs('demo',old,new),expected)

    async def test_idle_limit_and_memory(self):
        with patch.object(p,'busy',p.aio.Lock()), patch.object(p,'ours',return_value=True), patch.object(p,'run') as run, patch.object(p,'available_ram') as ram:
            ram.return_value=4*1024**3
            with patch.object(p,'last',p.time.monotonic()-86395):
                await p.close_idle()
                run.assert_not_called()
                ram.return_value-=1
                async with p.busy:await p.close_idle()
                run.assert_not_called()
                await p.close_idle()
                run.assert_called_once_with('emu','kill')
            run.reset_mock()
            ram.return_value=None
            with patch.object(p,'last',p.time.monotonic()-86401):
                await p.close_idle()
                run.assert_called_once_with('emu','kill')

    async def test_leave_during_build(self):
        app=web.Application()
        app.router.add_get('/preview',p.live)
        entry=dict(id='example.app',name='Demo')
        release=p.aio.Event()
        async def prepare(job,b):
            await job.report('building','Building')
            await release.wait()
            await job.report('fetching','Downloading')
            return dict(id=b['id']+'.preview')
        with patch.dict(p.os.environ,PREVIEW_TOKEN='test'),patch.object(p,'entries',return_value=[entry]),patch.object(p,'preview',side_effect=prepare) as build,patch.object(p,'ready') as boot:
            async with TestClient(TestServer(app)) as client:
                for _ in range(2):
                    async with client.ws_connect('/preview',headers={'X-Preview':'test'}) as ws:
                        await ws.receive_json()
                        await ws.send_str('v2:main:'+entry['id'])
                        while (await ws.receive_json(timeout=2))['state']!='Building':pass
                    await p.aio.sleep(.03)
                job=p.jobs[entry['id']]
                release.set()
                await job.task
                self.assertEqual(job.state,'fetching')
                build.assert_awaited_once()
                boot.assert_not_called()
                self.assertNotIn(entry['id'],p.jobs)

    def test_menu_only_reads_current_main(self):
        sha='a'*40
        for status,conclusion,expected in [('queued',None,'queued'),('in_progress',None,'building'),
                ('completed','failure','failed'),('completed','success','download')]:
            run=dict(id=1,head_branch='main',path='.github/workflows/preview.yml',head_sha=sha,event='push',status=status,conclusion=conclusion,
                     created_at=p.datetime.now().astimezone().isoformat())
            with patch.object(p,'cached_preview',return_value=None),patch.object(p,'api',
                    side_effect=[{'sha':sha},{'workflow_runs':[dict(run,event='pull_request'),run]},{'artifacts':[dict(name='preview-'+sha,expired=False)]}]) as api:
                self.assertEqual(p.menu_status('demo'),expected)
                self.assertEqual([c.args[1] for c in api.call_args_list[:2]],['/commits/main',p.runs])
                self.assertFalse(any(c.args[1].endswith('/dispatches') for c in api.call_args_list))

    def test_skip_checks_only_push(self):
        old,new='a'*40,'b'*40
        run=dict(id=2,event='push',head_sha=new,head_branch='main',conclusion='success',
                 path='.github/workflows/preview.yml',created_at=p.datetime.now().astimezone().isoformat())
        prior=dict(run,id=1,head_sha=old)
        results=[dict(workflow_runs=[run,prior]),dict(artifacts=[]),
                 dict(status='ahead',files=[dict(status='modified',filename='test/demo.dart')]),
                 dict(artifacts=[dict(name='preview-'+old,expired=False)])]
        with patch.object(p,'api',side_effect=results):
            self.assertEqual(p.latest('demo',new),prior)
        for event in ('workflow_dispatch','push'):
            self.assertTrue(p.trusted_preview(dict(run,event=event),new))
        for change in (dict(event='pull_request'),dict(head_branch='other'),dict(path='android.yml'),dict(head_sha=old),dict(conclusion='failure')):
            self.assertFalse(p.trusted_preview(dict(run,**change),new))

    async def test_auto_download_never_dispatches(self):
        job=AsyncMock(automatic=True)
        github=AsyncMock()
        sha='a'*40
        with patch.object(p,'cached_preview',return_value=None),patch.object(p,'latest',return_value=None):
            with self.assertRaises(RuntimeError):
                await p.build_for_commit(job,{},'demo',github,sha)
        github.assert_not_called()
        run=dict(id=3,head_sha=sha,conclusion='success',created_at=p.datetime.now().astimezone().isoformat())
        with patch.object(p,'cached_preview',return_value=None),patch.object(p,'latest',return_value=run),patch.object(p,'prepare_preview') as prepare:
            await p.build_for_commit(job,{'id':'app'},'demo',github,sha)
            prepare.assert_called_once_with('demo','app',sha,3)
        github.assert_not_called()

    async def test_menu_status_without_launch(self):
        app=web.Application()
        app.router.add_get('/preview',p.live)
        with tempfile.TemporaryDirectory() as d,patch.dict(p.os.environ,PREVIEW_TOKEN='test'),patch.object(p,'root',Path(d)),patch.object(p,'statuses',{}),patch.object(p,'preview') as build:
            (p.root/'config.json').write_text('{"demo":{"id":"example.app","name":"Demo"}}')
            with patch.object(p,'api',side_effect=[{'sha':'a'*40},{'workflow_runs':[]}]) as api:
                async with TestClient(TestServer(app)) as client:
                    async with client.ws_connect('/preview?status=1',headers={'X-Preview':'test'}) as ws:
                        self.assertIn('apps',await ws.receive_json())
                        self.assertEqual(await ws.receive_json(timeout=3),{'id':'example.app','status':'new'})
                self.assertEqual(api.call_count,2)
                build.assert_not_called()

    async def test_green_launch_without_network_then_refresh(self):
        import hashlib
        app=web.Application()
        app[p.RECHECK]=p.aio.Queue()
        app.router.add_get('/preview',p.live)
        entry=dict(id='example.app',name='Demo')
        async def frame(ws):await ws.send_bytes(b'frame')
        with tempfile.TemporaryDirectory() as d,patch.dict(p.os.environ,PREVIEW_TOKEN='test'),patch.object(p,'root',Path(d)):
            (p.root/'config.json').write_text(json.dumps({'demo':entry}))
            apk=p.root/'demo-preview.apk'
            apk.write_bytes(b'local')
            info=dict(id='example.app.preview',path=str(apk),hash=hashlib.sha256(b'local').hexdigest(),sha='a'*40)
            (p.root/'demo-preview.json').write_text(json.dumps(info))
            with patch.object(p,'statuses',{'demo':(p.time.monotonic()+60,'ready')}),patch.object(p,'api',side_effect=AssertionError) as api, \
                    patch.object(p,'ready'),patch.object(p,'launch') as launch,patch.object(p,'frames',frame):
                async with TestClient(TestServer(app)) as client:
                    async with client.ws_connect('/preview?status=1',headers={'X-Preview':'test'}) as ws:
                        await ws.receive_json()
                        self.assertEqual((await ws.receive_json())['status'],'ready')
                        await ws.send_str('main:example.app')
                        self.assertEqual((await ws.receive_json(timeout=2))['state'],'Demo openen…')
                        self.assertEqual(await ws.receive_bytes(timeout=2),b'frame')
                        launch.assert_called_once_with(dict(entry,**info))
                        api.assert_not_called()
                        self.assertEqual(app[p.RECHECK].get_nowait(),'demo')
            apk.write_bytes(b'changed')
            self.assertIsNone(p.cached_preview('demo'))

    async def test_touch_lifecycle_and_bounded_frames(self):
        from previews.fast_preview import Stream
        from unittest.mock import Mock
        channel=Mock()
        channel.unary_unary.return_value=AsyncMock()
        channel.close=AsyncMock()
        pb=Mock()
        stream=Stream(channel,pb,None,'test')
        await stream.pointer(['move',12,10])
        stream.touch.assert_not_awaited()
        await stream.pointer(['down',100,200])
        await stream.pointer(['move',101,201])
        with self.assertRaises(ValueError):
            await stream.pointer(['up',540,201])
        await stream.close()
        self.assertEqual(stream.touch.await_count,3)
        pb.Touch.assert_called_with(x=101,y=201,pressure=0,identifier=1)
        for _ in range(3):
            await stream.credits.acquire()
            stream.pending+=1
        self.assertTrue(stream.credits.locked())
        for _ in range(6):
            stream.ack()
        self.assertEqual(stream.pending,0)
        for _ in range(3):
            await stream.credits.acquire()
        self.assertTrue(stream.credits.locked())

    async def test_main_moves_during_build(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            (root/'config.json').write_text('{"demo":{"id":"example.app","name":"Demo"}}')
            commits=[{'sha':letter*40} for letter in 'abb']
            with patch.object(p,'root',root),patch.object(p,'api',side_effect=commits),patch.object(p,'build_for_commit',side_effect=['first','second']) as build:
                self.assertEqual(await p.preview(AsyncMock(),p.entries()[0]),'second')
                self.assertEqual(build.await_args.args[-1],'b'*40)

    async def test_live_always_uses_preview_even_for_old_buttons(self):
        app=web.Application()
        app.router.add_get('/preview',p.live)
        entry=dict(id='example.app',name='Demo')
        with patch.dict(p.os.environ,PREVIEW_TOKEN='test'),patch.object(p,'entries',return_value=[entry]),patch.object(p,'preview',side_effect=RuntimeError('test failed')) as build,patch.object(p,'launch') as launch:
            async with TestClient(TestServer(app)) as client:
                for prefix in ('v2:main:','v2:','main:',''):
                    async with client.ws_connect('/preview',headers={'X-Preview':'test'}) as ws:
                        self.assertEqual(await ws.receive_json(),{'apps':[entry]})
                        await ws.send_str(prefix+entry['id'])
                        self.assertIn('state',await ws.receive_json())
                        self.assertIn('error',await ws.receive_json())
            self.assertEqual(build.await_count,4)
            launch.assert_not_called()

    def test_release_and_downgrade_blocked(self):
        with patch.object(p,'run',return_value=b'package:example.app.preview versionCode:5') as run:
            with self.assertRaises(ValueError):p.launch(dict(id='example.app',version=6))
            run.assert_not_called()
            with self.assertRaises(ValueError):p.launch(dict(id='example.app.preview',version=4))
            self.assertEqual(run.call_count,1)

    def test_background_tools_do_not_open_a_console(self):
        from previews import github_apps as github
        with patch.object(github.sp,'check_output',side_effect=[b'password=example\n',b'{}']) as call:
            github.api('Example','/releases/latest')
            self.assertEqual([c.args[0][0] for c in call.call_args_list],['git','curl.exe'])
            for c in call.call_args_list:
                self.assertEqual(c.kwargs['creationflags'],github.sp.CREATE_NO_WINDOW)
        with patch.object(github.sp,'run') as command:
            github.execute(['java.exe','-version'],check=True)
            self.assertEqual(command.call_args.kwargs['creationflags'],github.sp.CREATE_NO_WINDOW)
