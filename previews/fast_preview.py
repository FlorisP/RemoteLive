"""Low-latency path for the dedicated local Android emulator."""
import asyncio
import importlib.util
import io
import os
from pathlib import Path


def connection(root):
    import grpc
    from PIL import Image
    directory = Path(os.environ['LOCALAPPDATA'])/'Temp/avd/running'
    for ini in directory.glob('pid_*.ini'):
        config = dict(line.split('=', 1) for line in ini.read_text(encoding='utf8').splitlines() if '=' in line)
        if (config.get('avd.id'), config.get('port.serial'), config.get('grpc.port')) == ('RemoteLiveTest','5580','8556') and config.get('grpc.token'):
            break
    else:
        raise FileNotFoundError('Emulator stream unavailable')
    spec = importlib.util.spec_from_file_location('emulator_controller_pb2',root/'emulator_controller_pb2.py')
    pb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pb)
    channel = grpc.aio.insecure_channel('127.0.0.1:8556', options=[('grpc.enable_http_proxy',0)])
    return Stream(channel, pb, Image, config['grpc.token'])


class Stream:
    def __init__(self, channel, pb, image, token):
        self.channel, self.pb, self.image = channel, pb, image
        self.auth = (('authorization','Bearer '+token),)
        prefix = '/android.emulation.control.EmulatorController/'
        self.touch = channel.unary_unary(prefix+'sendTouch', request_serializer=pb.TouchEvent.SerializeToString)
        self.capture = channel.unary_stream(prefix+'streamScreenshot',
            request_serializer=pb.ImageFormat.SerializeToString, response_deserializer=pb.Image.FromString)
        self.contact = None
        self.available = asyncio.Event()
        self.latest = None
        self.credits = asyncio.Semaphore(3)
        self.pending = 0

    async def pointer(self, event):
        phase, x, y = event
        if phase not in ('down','move','up') or type(x)!=int or type(y)!=int or not (0<=x<540 and 0<=y<1080):
            raise ValueError('Invalid pointer')
        if phase != 'down' and self.contact is None:
            return
        touch = self.pb.Touch(x=x,y=y,identifier=1,pressure=0 if phase=='up' else 512)
        self.contact = (x,y)
        await self.touch(self.pb.TouchEvent(touches=[touch]), metadata=self.auth, timeout=1)
        if phase=='up':
            self.contact = None

    async def close(self):
        try:
            if self.contact:
                await self.pointer(['up',*self.contact])
        finally:
            await self.channel.close()

    def ack(self):
        if self.pending:
            self.pending -= 1
            self.credits.release()

    def encode(self, pixels):
        out = io.BytesIO()
        self.image.frombytes('RGB',(540,1080),pixels).save(out,'JPEG',quality=83)
        return out.getvalue()

    async def read_frames(self):
        source = self.capture(self.pb.ImageFormat(format=self.pb.ImageFormat.RGB888),metadata=self.auth)
        try:
            async for frame in source:
                if frame.format.width==540 and frame.format.height==1080 and len(frame.image)==540*1080*3:
                    self.latest = frame.image
                    self.available.set()
        finally:
            source.cancel()
            self.available.set()

    async def send(self, ws):
        reader = asyncio.create_task(self.read_frames())
        previous = None
        try:
            while not ws.closed:
                try:
                    await asyncio.wait_for(self.available.wait(), 12 if previous else 5)
                except asyncio.TimeoutError:
                    if previous is None:
                        raise
                    await ws.ping()
                    continue
                if reader.done():
                    await reader
                    raise ConnectionError('Emulator stopped streaming')
                await asyncio.wait_for(self.credits.acquire(),10)
                self.available.clear()
                pixels = self.latest
                if pixels == previous:
                    self.credits.release()
                    continue
                previous = pixels
                data = await asyncio.to_thread(self.encode,pixels)
                self.pending += 1
                await ws.send_bytes(data)
                await asyncio.sleep(.029)
        finally:
            reader.cancel()
            await asyncio.gather(reader,return_exceptions=True)
