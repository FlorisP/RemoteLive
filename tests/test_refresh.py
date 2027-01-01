"""Exercise the private restart loop with a disposable project and Unity stand-in."""
import asyncio
import _winapi
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch, Mock

from games.monitor import Monitor
from games.host import Host
from games.session import Session
from games.pool import Pool, MIN_AVAILABLE


class Refresh(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for folder in ('Assets', 'Packages', 'ProjectSettings', 'cache'):
            (root/folder).mkdir()
        self.scene = root/'Assets/Test.unity'
        self.scene.touch()
        (root/'ProjectSettings/EditorBuildSettings.asset').write_text(
            '- enabled: 1\n  path: Assets/Test.unity\n')
        cache = root/'cache'
        self.pool = Pool(cache, {'test': cache})
        self.host = Host('test', dict(project='.', copy='testLivePlayer', port=0), parent=root)
        self.host.cache = cache
        self.s = Session(self.host, self.pool)
        self.ram = self.enterContext(patch('games.pool.available_ram', return_value=MIN_AVAILABLE))

    def listen(self):
        self.s.monitor = Monitor()
        self.addCleanup(self.s.monitor.close)
        self.s.revision = self.host.snapshot(self.s.monitor)
        self.s.monitor.start()
        self.assertFalse(self.s.monitor.failed)

    async def wait_for_event(self):
        for _ in range(100):
            if self.s.monitor.changed != self.s.monitor.checked:
                return
            await asyncio.sleep(.01)
        self.fail('No Windows notification')

    async def test_quiet_and_burst(self):
        self.s.game = self.s.viewer = Mock()
        self.listen()
        (self.s.cache/'play.log').write_text('streaming')
        await asyncio.sleep(.05)
        self.assertIsNone(self.s.monitor.changed)
        with patch.object(self.host, 'snapshot', wraps=self.host.snapshot) as scan:
            for _ in range(10):
                await self.s.check_changes()
            scan.assert_not_called()
            self.scene.write_text('first')
            self.scene.write_text('second')
            await self.wait_for_event()
            await self.s.check_changes()
            scan.assert_not_called()
            await asyncio.sleep(2.1)
            await self.s.check_changes()
            await self.s.check_changes()
            scan.assert_called_once()
            self.assertTrue(self.s.dirty)

    async def test_shared_script_junction_and_cleanup(self):
        shared = self.host.root/'shared'
        shared.mkdir()
        _winapi.CreateJunction(str(shared), str(self.host.root/'Assets/+UnityScripts'))
        self.s.game = self.s.viewer = Mock()
        self.listen()
        self.assertIn((shared.resolve(), True), self.s.monitor.handles)
        (shared/'Shared.cs').write_text('class Shared {}')
        await self.wait_for_event()
        await asyncio.sleep(.05)
        with patch('games.monitor.QUIET', 0):
            await self.s.check_changes()
        self.assertTrue(self.s.dirty)

    async def test_saved_files_only_while_running(self):
        self.scene.write_text('first')
        await self.s.check_changes()
        self.assertEqual(self.pool.state('test'), 'offline')
        self.s.game = Mock()
        self.listen()
        self.pool.change('test', 'ready')
        (self.host.root/'Assets/.git').mkdir()
        (self.host.root/'Assets/.git/index').touch()
        self.assertEqual(self.host.snapshot(), self.s.revision)
        self.scene.with_suffix('.meta').touch()
        await self.s.check_changes()
        self.scene.write_text('second')
        await self.s.check_changes()
        self.assertFalse(self.s.dirty)
        self.ram.return_value = 0
        await self.wait_for_event()
        await asyncio.sleep(.05)
        with patch('games.monitor.QUIET', 0):
            await self.s.check_changes()
        self.assertTrue(self.s.dirty)
        self.assertFalse(self.s.restarting)
        self.ram.return_value = MIN_AVAILABLE
        self.s.grace_until = float('inf')
        self.s.refresh_idle()
        self.assertFalse(self.s.restarting)
        self.s.grace_until = 0
        self.s.refresh_idle()
        self.assertTrue(self.s.restarting)
        self.assertEqual(self.pool.state('test'), 'updating')

    async def test_wait_for_player_then_reuse_slot(self):
        first, stopped, second, finish = [asyncio.Event() for _ in range(4)]
        async def unity():
            if not first.is_set():
                self.s.game = Mock()
                self.pool.change('test','playing')
                first.set()
                await stopped.wait()
            else:
                self.assertEqual(self.s.revision, self.host.snapshot())
                self.assertFalse((self.s.cache/'idle').exists())
                second.set()
                await finish.wait()
            return 0
        with patch.object(self.host, 'run', side_effect=unity) as run:
            self.s.viewer = Mock()
            self.s.start_play()
            await asyncio.wait_for(first.wait(), 3)
            listener = self.s.monitor.thread
            self.scene.write_text('updated')
            await self.wait_for_event()
            await asyncio.sleep(.05)
            with patch('games.monitor.QUIET', 0):
                await self.s.check_changes()
            self.assertEqual(self.pool.state('test'), 'pending')
            self.assertFalse((self.s.cache/'idle').exists())
            self.s.viewer = None
            self.pool.change('test','ready')
            self.s.refresh_idle()
            self.assertTrue((self.s.cache/'idle').exists())
            self.s.viewer = Mock()
            self.s.start_play()
            self.assertIsNone(self.s.game)
            self.assertEqual(self.pool.state('test'),'updating')
            stopped.set()
            await asyncio.wait_for(second.wait(), 3)
            finish.set()
            await self.s.play_task
            self.assertFalse(listener.is_alive())
            self.assertIsNone(self.s.monitor)
            self.assertEqual(run.await_count, 2)
            self.assertEqual(self.pool.state('test'), 'cold')

    async def test_eviction_wins(self):
        self.pool.change('test','ready')
        self.pool.stop('test')
        self.assertFalse(self.pool.begin_update('test'))
        self.assertEqual(self.pool.state('test'),'stopping')

    async def test_failed_update_waits_for_real_change_without_viewer(self):
        from games.pool import OCCUPIED
        session = self.s
        session.last_seen = time.monotonic()
        session.play_task = None
        attempts = 0

        async def unity():
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                session.game = Mock()
                self.pool.change('test', 'ready')
                session.dirty = True
                session.refresh_idle()
                return 0
            if attempts == 2:
                return 1
            return 0

        with patch.object(self.host, 'run', side_effect=unity), patch('games.monitor.QUIET', 0):
            session.play_task = asyncio.create_task(session.launch(warm=True))
            await session.play_task
            self.addCleanup(session.stop_monitor)
            self.assertEqual(self.pool.state('test'), 'retry')
            self.assertNotIn('retry', OCCUPIED)
            (self.scene.parent/'ignored.tmp').touch()
            await self.wait_for_event()
            await asyncio.sleep(.05)
            await session.check_changes()
            self.assertEqual(attempts, 2)
            (self.scene.parent/'LevelStudio.cs').write_text('class LevelStudio {}')
            await self.wait_for_event()
            await asyncio.sleep(.05)
            self.ram.return_value = 0
            await session.check_changes()
            self.assertTrue(session.retry)
            self.ram.return_value = MIN_AVAILABLE
            await session.check_changes()
            await session.play_task
            self.assertEqual(attempts, 3)
            self.assertIsNone(session.monitor)
            self.assertEqual(self.pool.state('test'), 'cold')

    async def test_failed_start_expires_and_ai_never_retries(self):
        with patch.object(self.host, 'run', return_value=1):
            self.s.last_seen = time.monotonic()-86401
            await self.s.launch(warm=True)
            self.assertTrue(self.s.retry)
            await self.s.check_changes()
            self.assertIsNone(self.s.monitor)
            self.assertEqual(self.pool.state('test'), 'cold')
            self.host.ai = True
            with patch('games.session.read_games', return_value={}):
                await self.s.launch(warm=True)
            self.assertFalse(self.s.retry)
            self.assertEqual(self.pool.state('test'), 'failed')

    async def test_retry_while_connected_and_independent_routes(self):
        from aiohttp import ClientSession
        stop = asyncio.Event()
        session = self.s
        other = Host('other', dict(project='.', copy='otherLivePlayer', port=0), parent=self.host.root)
        other.cache = self.host.root/'second'
        self.pool.caches['other'] = other.cache
        second = Session(other, self.pool)
        attempts = 0

        async def unity():
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                # The missing file arrives while Unity still compiles the older copy.
                self.scene.write_text('fixed')
                return 1
            port = int((session.cache/'phone-session.txt').read_text().splitlines()[0])
            reader, writer = await asyncio.open_connection('127.0.0.1', port)
            writer.write(session.key.encode())
            await reader.readexactly(6)
            writer.write(bytes.fromhex('1000000002000000') + bytes(128))
            await stop.wait()
            writer.close()
            await writer.wait_closed()
            return 0

        with patch.object(self.host, 'run', side_effect=unity), patch('games.monitor.QUIET', .05):
            tasks = [asyncio.create_task(s.serve(stop)) for s in (session, second)]
            try:
                async with asyncio.timeout(8), ClientSession() as client:
                    while not (session.origin and second.origin):
                        await asyncio.sleep(.02)
                    async with client.ws_connect(second.origin+'/live', origin=second.origin) as wrong:
                        await wrong.send_str(session.token)
                        await wrong.receive()
                        self.assertEqual(wrong.close_code, 4001)
                    async with client.ws_connect(session.origin+'/live', origin=session.origin) as ws:
                        await ws.send_str(session.token)
                        self.assertTrue((await ws.receive_json())['ready'])
                        await ws.send_str('jpeg')
                        while not (await ws.receive_json()).get('retry'):
                            pass
                        self.assertTrue((await ws.receive_json())['launching'])
                        self.assertTrue((await ws.receive_bytes()).startswith(b'\xff\xd8'))
                        self.assertEqual(attempts, 2)
                        self.assertEqual(self.pool.state('other'), 'cold')
                        self.assertIsNone(second.viewer)
                        self.assertIsNone(second.monitor)
                        await ws.send_str('quit')
            finally:
                stop.set()
                await asyncio.wait_for(asyncio.gather(*tasks), 5)
