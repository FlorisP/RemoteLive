"""Launch only the saved project, in a separate Unity cache."""
import asyncio
from catalog import read_games, start_scene
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
GAMES = read_games()
AI = '--ai' in sys.argv
ID = sys.argv[sys.argv.index('--ai')+1] if AI else os.environ.get('REMOTELIVE_GAME','party')
GAME = GAMES[ID]
ROOT = BASE.parent/GAME['project']
BASE_CACHE = ROOT/'Library'
if AI:BASE_CACHE /= 'RemoteLiveAI'
COPY = BASE_CACHE/GAME['copy']
CACHE = BASE_CACHE/'BobLive'
IGNORE = {'.git', '.android', '.agents', '.BobLive', '.RemoteLive', 'HubForceResolve.cs', 'HubForceResolve.cs.meta'}


def snapshot(monitor=None):
    if monitor:
        monitor.add(BASE, recursive=False)
        monitor.add(ROOT, recursive=False, directories_only=True)
        for name in ('Assets', 'Packages', 'ProjectSettings'):
            monitor.add(ROOT/name)

    # Match the mirror's size/time check, including linked shared Unity scripts.
    def scan(folder):
        items = []
        with os.scandir(folder) as entries:
            for e in entries:
                if e.name in IGNORE or e.name.startswith('.') or e.name.endswith(('~', '.tmp')):
                    continue
                if e.is_dir():
                    if monitor and (e.is_junction() or e.is_symlink()):
                        monitor.add(Path(e.path))
                    items.append((e.name, scan(e.path)))
                else:
                    info = e.stat()
                    items.append((e.name, info.st_size, info.st_mtime_ns))
        return hash(tuple(sorted(items)))

    scripts = [BASE/'PlayHost.cs', BASE/'RemoteLiveAudio.cs']
    if GAME.get('adapter') == 'touch':
        scripts.append(BASE/'TouchStream.cs')
    scripts.extend(sorted(((ROOT/start_scene(ROOT)).parent/'.RemoteLive').glob('*.cs')))
    return (scan(ROOT/'Assets'), scan(ROOT/'Packages'), scan(ROOT/'ProjectSettings'),
            tuple((p, p.stat().st_mtime_ns) for p in scripts))


def remove(entry):
    if entry.is_dir():
        shutil.rmtree(entry.path)
    else:
        os.unlink(entry.path)


def changed(a, b):
    return a.st_size != b.st_size or a.st_mtime_ns != b.st_mtime_ns


def sync(src, dest):
    dest.mkdir(exist_ok=True)
    remaining = {e.name: e for e in os.scandir(dest)}
    for entry in remaining.values():
        if entry.stat(follow_symlinks=False).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise RuntimeError(f'Redirected cache entry: {entry.path}')
    copied = 0
    files = {e.name: e for e in os.scandir(src) if e.name not in IGNORE} if src else {}
    # Add the batch-only script to the mirror and keep its Unity-generated GUIDs.
    if dest == COPY/'Assets':
        files.setdefault('Editor', None)
        if 'RemoteLiveAudio.cs' in files:
            raise RuntimeError('RemoteLiveAudio.cs already exists in project Assets')
        files['RemoteLiveAudio.cs'] = BASE/'RemoteLiveAudio.cs'
        remaining.pop('RemoteLiveAudio.cs.meta', None)
        if 'Editor.meta' not in files:
            remaining.pop('Editor.meta', None)
    if dest == COPY/'Assets/Editor':
        files['BobLivePlayHost.cs'] = Path(__file__).with_name('PlayHost.cs')
        if GAME.get('adapter') == 'touch':
            files['TouchStream.cs'] = BASE/'TouchStream.cs'
            remaining.pop('TouchStream.cs.meta', None)
        adapter = ROOT/GAME['scene']
        for script in (adapter.parent/'.RemoteLive').glob('*.cs'):
            files[script.name] = script
            remaining.pop(script.name+'.meta', None)
        remaining.pop('BobLivePlayHost.cs.meta', None)
    for name, entry in files.items():
        old = remaining.pop(name, None)
        target = dest/name
        directory = entry is None or entry.is_dir()
        if old and directory != old.is_dir():
            remove(old)
            old = None
        if directory:
            copied += sync(entry, target)
        elif not old or changed(entry.stat(), old.stat()):
            shutil.copy2(entry, target)
            copied += 1
    for entry in remaining.values():
        remove(entry)
    return copied


def isolate_settings(path, route):
    # Unity uses company/product for both PlayerPrefs and persistentDataPath.
    data=path.read_bytes()
    for key,value in ((b'companyName',b'RemoteLiveAI'),(b'productName',b'AI-'+route.encode('ascii'))):
        data,count=re.subn(rb'(?m)^  '+key+rb':[^\r\n]*',b'  '+key+b': '+value,data)
        if count!=1:raise ValueError('Missing or ambiguous Unity storage identity')
    path.write_bytes(data)


def prepare():
    GAME['scene'] = start_scene(ROOT)
    if COPY.resolve() != COPY:
        raise RuntimeError('Playtest copy is redirected')
    COPY.mkdir(exist_ok=True)
    marker = COPY/'.bob-live'
    if any(COPY.iterdir()) and not marker.exists():
        raise RuntimeError('Unknown playtest folder')
    marker.touch()
    lock = COPY/'Temp/UnityLockfile'
    if lock.exists():
        if lock.resolve() != lock:
            raise RuntimeError('Unexpected Unity lock path')
        # A terminated batch process can leave its lock file behind.
        check = """$ErrorActionPreference='Stop'
        $editors = Get-CimInstance Win32_Process -Filter "Name='Unity.exe'"
        if ($editors | Where-Object { !$_.CommandLine -or $_.CommandLine.Replace('/','\\') -like '*SESSION_NAME*' }) { exit 1 }
        """
        check = check.replace("SESSION_NAME", str(COPY).replace("'", "''"))
        result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', check],
                                creationflags=subprocess.CREATE_NO_WINDOW, timeout=45)
        if result.returncode:
            raise RuntimeError('Playtest copy is busy or its status is unknown')
        lock.replace(CACHE/'previous-UnityLockfile')
    version = (ROOT/'ProjectSettings/ProjectVersion.txt').read_text().splitlines()[0].split()[1]
    if not re.fullmatch(r'\d+\.\d+\.\d+f\d+', version):
        raise ValueError('Unknown Unity version')
    unity = Path('C:/Program Files/Unity/Hub/Editor')/version/'Editor/Unity.exe'
    if not unity.is_file():
        raise FileNotFoundError(unity)
    start = time.monotonic()
    copied = 0
    for name in ('Assets', 'Packages', 'ProjectSettings'):
        dest = COPY/name
        if dest.exists():
            if dest.is_symlink() or dest.is_junction() or dest.resolve().parent != COPY:
                raise RuntimeError('Unexpected cache path')
        copied += sync(ROOT/name, dest)
    if AI:isolate_settings(COPY/'ProjectSettings/ProjectSettings.asset',ID)
    print(f'RemoteLive copied {copied} files in {time.monotonic()-start:.2f}s', flush=True)
    return unity


async def run():
    unity = await asyncio.to_thread(prepare)
    proc = await asyncio.create_subprocess_exec(
        str(unity), '-batchmode', '-remoteLiveScene', GAME['scene'], '-projectPath', str(COPY), '-executeMethod', 'BobLivePlayHost.Run',
        *(['-remoteLandscape'] if GAME.get('landscape') else []),
        '-logFile', str(CACHE/'play.log'), creationflags=subprocess.CREATE_NO_WINDOW)
    return await proc.wait()


if __name__ == '__main__':
    print(prepare())
