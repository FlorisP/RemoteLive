"""One isolated player, Unity process and refresh lifecycle per game."""
import asyncio
import secrets
import struct
import time

import av
from aiohttp import web, WSMsgType

from .catalog import BASE, read_games, session_caches
from .monitor import Monitor
from .pool import IDLE_SECONDS
from .stream import Player

HTML = BASE/'web/player.html'


class Session:
    def __init__(self, host, pool):
        self.host = host
        self.pool = pool
        self.id = ('ai:' if host.ai else '') + host.route
        self.cache = host.cache
        self.token = secrets.token_urlsafe(32)
        self.key = secrets.token_hex(32)
        self.origin = ''
        self.game = self.viewer = self.play_task = None
        self.last_seen = self.grace_until = 0
        self.revision = self.monitor = None
        self.closing = self.dirty = self.restarting = self.retry = False

    def log(self, *args):
        print(self.id, *args, flush=True)

    def stop_monitor(self):
        if self.monitor:
            self.monitor.close()
            self.monitor = None
        self.retry = self.dirty = False
        self.revision = None

    def refresh_idle(self):
        if (self.dirty and self.game and not self.viewer and not self.closing
                and time.monotonic() >= self.grace_until and self.pool.begin_update(self.id)):
            # Detach the old stream before another viewer can connect. Keep the slot.
            self.restarting = True
            self.game = None

    async def check_changes(self):
        source = self.monitor
        if not source or not (self.game or self.retry):
            return
        if self.retry and not self.viewer and time.monotonic() - self.last_seen >= IDLE_SECONDS:
            self.stop_monitor()
            self.pool.change(self.id, 'cold')
            return
        if source.due():
            stamp = source.changed
            try:
                current = await asyncio.to_thread(self.host.snapshot)
            except (OSError, ValueError):
                source.retry = time.monotonic() + 10
                return
            if source is not self.monitor or self.closing or source.changed != stamp:
                return
            source.checked = time.monotonic() if source.failed else stamp
            if self.dirty != (current != self.revision):
                self.dirty = current != self.revision
                if self.game and self.viewer:
                    self.pool.change(self.id, 'pending' if self.dirty else 'playing')
        elif not source.failed and source.changed != source.checked:
            return

        if self.retry and self.dirty and not self.closing:
            # Failed attempts occupy no slot. Never evict another game for a retry.
            if self.play_task and self.play_task.done() and self.pool.reserve(self.id, background=True):
                self.stop_monitor()
                self.play_task = asyncio.create_task(self.launch(reserved=True))
        else:
            self.refresh_idle()

    async def notify(self, **message):
        if self.viewer and not self.viewer.ws.closed:
            try:
                await self.viewer.ws.send_json(message)
            except ConnectionError:
                pass

    async def launch(self, warm=False, reserved=False):
        result = 'cold'
        try:
            queued = False
            if not reserved:
                while (self.viewer or warm) and not self.closing:
                    if self.host.ai:
                        self.pool.caches.update(session_caches(read_games()))
                    if self.pool.reserve(self.id, background=not self.viewer):
                        break
                    if not self.viewer:
                        return
                    if not queued:
                        await self.notify(queued=True)
                        queued = True
                    await asyncio.sleep(.5)
                if not self.viewer and not warm:
                    return
            if reserved or queued:
                await self.notify(launching=True)
            while not self.closing:
                if not self.host.ai:
                    self.monitor = Monitor()
                    self.revision = await asyncio.to_thread(self.host.snapshot, self.monitor)
                    self.monitor.start()
                code = await self.host.run()
                if code:
                    raise RuntimeError(f'Unity exited with code {code}')
                self.stop_monitor()
                if not self.restarting or self.closing:
                    break
                (self.cache/'idle').unlink(missing_ok=True)
                self.restarting = False
        except Exception as exc:
            self.log('Play Mode failed:', exc)
            # Keep the pre-launch snapshot so saves during compilation are also seen.
            self.retry = bool(self.monitor and self.revision is not None and not self.closing
                              and not (self.cache/'idle').exists())
            result = 'retry' if self.retry else 'failed'
            await self.notify(**{result: True})
        finally:
            self.restarting = False
            if not self.retry:
                self.stop_monitor()
            self.pool.change(self.id, result)

    def start_play(self):
        self.last_seen = time.monotonic()
        if self.game:
            self.pool.change(self.id, 'pending' if self.dirty else 'playing')
        elif not self.retry and (not self.play_task or self.play_task.done()):
            self.play_task = asyncio.create_task(self.launch())

    def signal(self, phase):
        if self.game:
            self.game.write(bytes([phase, 0, 0, 0, 0, 0]))

    async def audio(self, reader):
        # A separate authenticated stream prevents audio writes from corrupting video frames.
        while True:
            count, rate = struct.unpack('<II', await reader.readexactly(8))
            if not (0 < count <= 16384 and 8000 <= rate <= 96000):
                return
            pcm = await reader.readexactly(count * 2)
            p = self.viewer
            if p and p.audio and self.game and not p.ws.closed:
                await p.ws.send_bytes(struct.pack('<4sI', b'PCM1', rate) + pcm)

    async def editor(self, reader, writer):
        try:
            first = await asyncio.wait_for(reader.readexactly(1), 3)
            if first == b'A':
                if secrets.compare_digest(await asyncio.wait_for(reader.readexactly(64), 3), self.key.encode()):
                    await self.audio(reader)
                return
            if not secrets.compare_digest(first + await asyncio.wait_for(reader.readexactly(63), 3), self.key.encode()) or self.game or self.restarting:
                return
            self.game = writer
            self.pool.change(self.id,'playing' if self.viewer else 'ready')
            self.log('Unity connected')
            if self.viewer:
                self.signal(5)
            while True:
                w, h = struct.unpack('<II', await reader.readexactly(8))
                if not (0 < w <= 1280 and 0 < h <= 1280 and w % 16 == h % 2 == 0):
                    break
                raw = await reader.readexactly(w*h*4)
                if self.viewer:
                    frame = av.VideoFrame(w, h, 'rgba')
                    frame.planes[0].update(raw)
                    try:
                        await self.viewer.send(frame)
                    except ConnectionError:
                        pass
        except (asyncio.IncompleteReadError, ConnectionError, TimeoutError):
            pass
        finally:
            if self.game is writer:
                self.game = None
                if self.play_task and not self.play_task.done():
                    self.pool.change(self.id,"stopping")
                if self.viewer and not self.viewer.ws.closed:
                    await self.notify(waiting=True)
            writer.close()

    async def socket(self, request):
        quit_game = False
        if self.closing or request.headers.get('Origin') != self.origin:
            raise web.HTTPForbidden()
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=65536, compress=False)
        await ws.prepare(request)
        try:
            first = await ws.receive(timeout=15)
            if first.type != WSMsgType.TEXT or not secrets.compare_digest(first.data.encode(), self.token.encode()):
                return await reject(ws, 4001)
            if self.viewer:
                return await reject(ws, 4002)
            self.log('Player connected')
            p = self.viewer = Player(ws, self)
            self.start_play()
            self.signal(5)
            await ws.send_json({'ready': True, 'waiting': not self.game, 'launching': not self.game and not self.retry, 'retry': self.retry,
                                'updating': self.pool.state(self.id) == 'updating'})
            async for message in ws:
                if message.type != WSMsgType.TEXT:
                    break
                data = message.data
                if data == 'quit':
                    quit_game = True
                    break
                if data in ('audio:on', 'audio:off'):
                    p.audio = data == 'audio:on'
                elif data == 'ack':
                    p.outstanding = max(0, p.outstanding - 1)
                    if p.sent == 1 or p.sent % 150 == 0:
                        self.log('Video acknowledged', p.sent)
                elif data in ('h264', 'jpeg') and p.format is None:
                    p.format = data
                    p.relay_at = 0
                    self.log('Stream',data)
                elif data in ('direct', 'relay'):
                    p.direct = data == 'direct'
                    self.log('Video',data)
                elif data.startswith('offer:') and not p.answer:
                    p.answer = asyncio.create_task(p.negotiate(data[6:]))
                elif data == 'ping':
                    await ws.send_str('pong')
                else:
                    p.touch(data)
        except (TimeoutError, ConnectionError):
            pass
        finally:
            if self.viewer and self.viewer.ws is ws:
                if not quit_game and p.pc.connectionState == 'connected':
                    p.direct = True
                    await p.closed.wait()
                self.viewer = None
                self.last_seen = time.monotonic()
                if self.game:
                    self.pool.change(self.id,'ready')
                    self.grace_until = 0 if quit_game else self.last_seen + 8
                    self.refresh_idle()
                self.log('Player disconnected')
                self.signal(0)
                if p.answer:
                    p.answer.cancel()
                await p.pc.close()
        return ws

    async def serve(self, shutdown):
        self.cache.mkdir(parents=True, exist_ok=True)
        session = self.cache/'phone-session.txt'
        link = self.cache/'phone-link.txt'
        stop = self.cache/'phone-stop'
        stop.unlink(missing_ok=True)
        app = web.Application()
        app.add_routes([web.get('/', home), web.get('/live', self.socket)])
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        port = 0 if self.host.ai else self.host.config['port']
        site = web.TCPSite(runner, '127.0.0.1', port)
        await site.start()
        port = runner.addresses[0][1]
        bridge = await asyncio.start_server(self.editor, '127.0.0.1', 0)
        try:
            session.write_text(str(bridge.sockets[0].getsockname()[1])+'\n'+self.key)
            self.pool.change(self.id, 'cold')
            self.origin = f'http://127.0.0.1:{port}'
            link.write_text(self.origin+'/?auto#'+self.token)
            self.last_seen = time.monotonic()
            resume = self.cache/'resume-once'
            if self.host.ai:
                import sys
                print(port, flush=True)
                sys.stdout = (self.cache/'private.log').open('a', buffering=1)
            elif resume.exists():
                age = time.time() - resume.stat().st_mtime
                resume.unlink()
                if 0 <= age < 120:
                    self.play_task = asyncio.create_task(self.launch(warm=True))
            while not shutdown.is_set() and not stop.exists():
                if self.viewer:
                    self.last_seen = time.monotonic()
                elif self.host.ai:
                    if time.monotonic()-self.last_seen > (8 if self.play_task else 90):
                        break
                elif self.game:
                    self.pool.expire(self.id, time.monotonic() - self.last_seen)
                if self.monitor:
                    await self.check_changes()
                await asyncio.sleep(1)
        finally:
            self.closing = True
            if self.play_task and not self.play_task.done():
                (self.cache/'idle').touch()
                self.pool.change(self.id, 'stopping')
                await self.play_task
            self.stop_monitor()
            for file in (session, link):
                file.unlink(missing_ok=True)
            bridge.close()
            if self.game:
                self.game.close()
            current = self.viewer
            if current:
                await current.pc.close()
                await current.ws.close()
            await runner.cleanup()
            self.pool.change(self.id, 'offline')


async def reject(ws, code):
    await ws.close(code=code)
    return ws


async def home(request):
    return web.Response(text=HTML.read_text(encoding='utf8'), content_type='text/html',
                        headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer',
                                 'Content-Security-Policy': "frame-ancestors 'none'; base-uri 'none'"})
