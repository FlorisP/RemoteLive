"""Launch only the saved project, in a separate Unity cache."""
import asyncio
from .catalog import BASE, start_scene
import os
import re
import shutil
import stat
import subprocess
import time
from pathlib import Path

SCRIPTS = BASE/'unity'
IGNORE = {'.git', '.android', '.agents', '.BobLive', '.RemoteLive', 'HubForceResolve.cs', 'HubForceResolve.cs.meta'}


def remove(entry):
    if entry.is_dir():
        shutil.rmtree(entry.path)
    else:
        os.unlink(entry.path)


def changed(a, b):
    return a.st_size != b.st_size or a.st_mtime_ns != b.st_mtime_ns


def isolate_settings(path, route):
    # Unity uses company/product for both PlayerPrefs and persistentDataPath.
    data=path.read_bytes()
    for key,value in ((b'companyName',b'RemoteLiveAI'),(b'productName',b'AI-'+route.encode('ascii'))):
        data,count=re.subn(rb'(?m)^  '+key+rb':[^\r\n]*',b'  '+key+b': '+value,data)
        if count!=1:raise ValueError('Missing or ambiguous Unity storage identity')
    path.write_bytes(data)


class Host:
    def __init__(self, route, config, ai=False, parent=BASE.parent):
        self.route = route
        self.config = dict(config)
        self.ai = ai
        self.root = parent/config['project']
        library = self.root/'Library'
        if ai:
            library /= 'RemoteLiveAI'
        self.copy = library/config['copy']
        self.cache = library/'BobLive'

    def snapshot(self, monitor=None):
        if monitor:
            monitor.add(SCRIPTS, recursive=False)
            monitor.add(self.root, recursive=False, directories_only=True)
            for name in ('Assets', 'Packages', 'ProjectSettings'):
                monitor.add(self.root/name)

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

        scripts = [SCRIPTS/'PlayHost.cs', SCRIPTS/'RemoteLiveAudio.cs']
        if self.config.get('adapter') == 'touch':
            scripts.append(SCRIPTS/'TouchStream.cs')
        # Keep watching while a save temporarily removes the start scene.
        try:
            scene = start_scene(self.root)
        except (ValueError, FileNotFoundError):
            scene = None
        if scene:
            scripts.extend(sorted(((self.root/scene).parent/'.RemoteLive').glob('*.cs')))
        return (scan(self.root/'Assets'), scan(self.root/'Packages'), scan(self.root/'ProjectSettings'),
                tuple((p, p.stat().st_mtime_ns) for p in scripts))

    def sync(self, src, dest):
        dest.mkdir(exist_ok=True)
        remaining = {e.name: e for e in os.scandir(dest)}
        for entry in remaining.values():
            if entry.stat(follow_symlinks=False).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise RuntimeError(f'Redirected cache entry: {entry.path}')
        copied = 0
        files = {e.name: e for e in os.scandir(src) if e.name not in IGNORE} if src else {}
        # Add the batch-only script to the mirror and keep its Unity-generated GUIDs.
        if dest == self.copy/'Assets':
            files.setdefault('Editor', None)
            if 'RemoteLiveAudio.cs' in files:
                raise RuntimeError('RemoteLiveAudio.cs already exists in project Assets')
            files['RemoteLiveAudio.cs'] = SCRIPTS/'RemoteLiveAudio.cs'
            remaining.pop('RemoteLiveAudio.cs.meta', None)
            if 'Editor.meta' not in files:
                remaining.pop('Editor.meta', None)
        if dest == self.copy/'Assets/Editor':
            files['BobLivePlayHost.cs'] = SCRIPTS/'PlayHost.cs'
            if self.config.get('adapter') == 'touch':
                files['TouchStream.cs'] = SCRIPTS/'TouchStream.cs'
                remaining.pop('TouchStream.cs.meta', None)
            adapter = self.root/self.config['scene']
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
                copied += self.sync(entry, target)
            elif not old or changed(entry.stat(), old.stat()):
                shutil.copy2(entry, target)
                copied += 1
        for entry in remaining.values():
            remove(entry)
        return copied

    def prepare(self):
        self.config['scene'] = start_scene(self.root)
        if self.copy.resolve() != self.copy:
            raise RuntimeError('Playtest copy is redirected')
        self.copy.mkdir(exist_ok=True)
        marker = self.copy/'.bob-live'
        if any(self.copy.iterdir()) and not marker.exists():
            raise RuntimeError('Unknown playtest folder')
        marker.touch()
        lock = self.copy/'Temp/UnityLockfile'
        if lock.exists():
            if lock.resolve() != lock:
                raise RuntimeError('Unexpected Unity lock path')
            # A terminated batch process can leave its lock file behind.
            check = """$ErrorActionPreference='Stop'
            $editors = Get-CimInstance Win32_Process -Filter "Name='Unity.exe'"
            if ($editors | Where-Object { !$_.CommandLine -or $_.CommandLine.Replace('/','\\') -like '*SESSION_NAME*' }) { exit 1 }
            """
            check = check.replace("SESSION_NAME", str(self.copy).replace("'", "''"))
            result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', check],
                                    creationflags=subprocess.CREATE_NO_WINDOW, timeout=45)
            if result.returncode:
                raise RuntimeError('Playtest copy is busy or its status is unknown')
            lock.replace(self.cache/'previous-UnityLockfile')
        version = (self.root/'ProjectSettings/ProjectVersion.txt').read_text().splitlines()[0].split()[1]
        if not re.fullmatch(r'\d+\.\d+\.\d+f\d+', version):
            raise ValueError('Unknown Unity version')
        unity = Path('C:/Program Files/Unity/Hub/Editor')/version/'Editor/Unity.exe'
        if not unity.is_file():
            raise FileNotFoundError(unity)
        start = time.monotonic()
        copied = 0
        for name in ('Assets', 'Packages', 'ProjectSettings'):
            dest = self.copy/name
            if dest.exists():
                if dest.is_symlink() or dest.is_junction() or dest.resolve().parent != self.copy:
                    raise RuntimeError('Unexpected cache path')
            copied += self.sync(self.root/name, dest)
        if self.ai:isolate_settings(self.copy/'ProjectSettings/ProjectSettings.asset',self.route)
        print(f'{self.route} copied {copied} files in {time.monotonic()-start:.2f}s', flush=True)
        return unity

    async def run(self):
        unity = await asyncio.to_thread(self.prepare)
        proc = await asyncio.create_subprocess_exec(
            str(unity), '-batchmode', '-remoteLiveScene', self.config['scene'], '-projectPath', str(self.copy), '-executeMethod', 'BobLivePlayHost.Run',
            *(['-remoteLandscape'] if self.config.get('landscape') else []),
            '-logFile', str(self.cache/'play.log'), creationflags=subprocess.CREATE_NO_WINDOW)
        return await proc.wait()
