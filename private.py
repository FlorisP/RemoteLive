"""Supervise the gateway, shared game server and emulator service."""
import json
from games.catalog import discover, session_caches
from games.pool import Pool, available_ram
import os
from pathlib import Path
import subprocess as sp
import sys
import secrets
import time

base = Path(__file__).resolve().parent
runtime = Path(os.environ['LOCALAPPDATA'])/'RemoteLive'
stop = runtime/'stop'
os.chdir(base)
for name in ('TS_AUTHKEY','TS_CLIENT_ID','TS_CLIENT_SECRET'):
    os.environ.pop(name,None)
os.environ['TS_NO_LOGS_NO_SUPPORT'] = 'true'
games = {}
children = {}
catalog = runtime/'catalog.json'
os.environ['REMOTELIVE_CATALOG'] = str(catalog)

def ensure(name, cache, command):
    proc = children.get(name)
    if proc and proc.poll() is None:
        return
    cache.mkdir(parents=True,exist_ok=True)
    with (cache/'private.log').open('ab',buffering=0) as log:
        children[name] = sp.Popen(command,
            stdin=sp.DEVNULL,stdout=log,stderr=log,creationflags=sp.CREATE_NO_WINDOW)

if __name__ == '__main__':
    os.environ['PREVIEW_TOKEN']=secrets.token_hex(32)
    stop.unlink(missing_ok=True)
    try:
        pool = Pool(runtime, {})
        published = -1
        while not stop.exists():
            discover(games)
            if len(games)!=published:
                tmp = catalog.with_suffix('.tmp')
                tmp.write_text(json.dumps(games),encoding='utf-8')
                try:
                    tmp.replace(catalog)
                except PermissionError:
                    time.sleep(.1)
                    continue
                pool.caches.update(session_caches(games))
                published = len(games)
            ensure('games',runtime/'games',[sys.executable,'-u','server.py','--private'])
            if (runtime/'apps/config.json').is_file():
                ensure('preview',runtime/'apps',[sys.executable,'-u','-m','previews.preview'])
            ensure('gateway',runtime,[runtime/'RemoteLive.exe'])
            try:
                available = available_ram()
                stopped = pool.relieve_pressure(available)
                if stopped is not None:
                    print(f'Low memory ({available // 1024**2} MiB available), closing {stopped}', flush=True)
            except OSError as exc:
                print('Memory check skipped:', exc, flush=True)
            time.sleep(3)
    finally:
        for name,proc in children.items():
            if name in ('gateway','preview'):
                proc.terminate()
            else:
                stop.touch()
        for proc in children.values():
            proc.wait(timeout=90)
