"""Index verified APKs for the private RemoteLive gateway. No GitHub credentials."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess as sp
import shutil
import tempfile
import logging

HOME = Path(os.environ['LOCALAPPDATA'])
RUNTIME = HOME/'RemoteLive'
ROOT = Path(__file__).resolve().parents[2]
SDK = HOME/'Android/Sdk'
TOOLS = SDK/'build-tools/35.0.0'
JAVA = Path('C:/Program Files/Android/Android Studio/jbr/bin/java.exe')
SIGNER = '1dec4df79deb29b1fb28945a8c677a636229aa1fbc0f606a26c65439a70b3859'
INDEX = RUNTIME/'updates.json'


def command(*args):
    return sp.check_output(args, stderr=sp.DEVNULL, timeout=100,
                           creationflags=sp.CREATE_NO_WINDOW).decode('utf8','replace')


def verify(path, package, signer=SIGNER):
    cert = command(JAVA, '-jar', TOOLS/'lib/apksigner.jar','verify','--print-certs',path)
    if re.findall(r'^Signer #\d+ certificate SHA-256 digest: (\w+)',cert,re.M) != [signer]:
        raise ValueError('Unexpected APK signer')
    info = command(TOOLS/'aapt.exe','dump','badging',path)
    match = re.match(r"package: name='([^']+)' versionCode='(\d+)'",info)
    if not match or match[1] != package or int(match[2]) < 1:
        raise ValueError('Unexpected Android package or version')
    return int(match[2])


def game_id(package):
    return package == 'com.TanoshiMobile.Wordfitt' or re.fullmatch(r'com\.tanoshimobile\.[a-z][a-z0-9]*', package)


def builds():
    configs = json.loads((HOME/'UnityAutoAndroid/projects.json').read_text(encoding='utf-8-sig'))
    games = json.loads((RUNTIME/'catalog.json').read_text(encoding='utf8'))
    for game in games.values():
        name = game['project']
        root = ROOT/name
        if root.resolve().parent != ROOT or root.is_symlink():
            continue
        folder = root/'Build/Android'
        if name == 'Party Bobs':
            files = [p for p in folder.glob('PartyBobs-*.apk') if re.fullmatch(r'PartyBobs-\d{18,20}\.apk',p.name)]
            if files:
                yield name,'com.tanoshimobile.partybobs',max(files,key=lambda p:int(p.stem.split('-')[1]))
            continue
        if not (RUNTIME/'allow-local-tests').is_file():
            continue
        for cfg in configs.values():
            if Path(cfg['root']) == root and game_id(cfg['id']) and cfg['cert']==SIGNER and re.fullmatch(r'[\w-]+',cfg['repo']):
                yield name,cfg['id'],folder/(cfg['repo']+'.apk')


def permitted(entry):
    if (RUNTIME/'allow-local-tests').is_file():
        return True
    # The Party Bobs publisher records the digest only after verifying the GitHub asset.
    if entry['id'] != 'com.tanoshimobile.partybobs':
        return False
    log = ROOT/'Party Bobs/Build/ApkAutomation/build.log'
    if not log.exists():
        return False
    tag = Path(entry['path']).stem.removeprefix('PartyBobs-')
    receipt = f"Ready https://github.com/FlorisP/PartyBobs/releases/tag/android-build-{tag} sha256:{entry['hash']}"
    return any(line.endswith(receipt) for line in log.read_text(errors='replace').splitlines())


def scan():
    old = {entry['id']:entry for entry in json.loads(INDEX.read_text())} if INDEX.exists() else {}
    # Retire existing APKs without renaming them or rechecking them every 30 seconds.
    retired = RUNTIME/'retired-games.json'
    skipped = json.loads(retired.read_text()) if retired.exists() else {}
    legacy = {b['path']: [b['stamp'], b['size']] for b in old.values() if not game_id(b['id'])}
    if legacy:
        skipped.update(legacy)
        retired.write_text(json.dumps(skipped))
    entries = []
    for name,package,path in builds():
        try:
            if not path.is_file() or path.resolve().parent != ROOT/name/'Build/Android':
                continue
            stat = path.stat()
            if skipped.get(str(path)) == [stat.st_mtime_ns, stat.st_size]:
                continue
            cached = old.get(package,{})
            if (cached.get('stamp'),cached.get('path'),cached.get('size')) == (stat.st_mtime_ns,str(path),stat.st_size):
                entries.append(cached)
                continue
            version = verify(path,package)
            with path.open('rb') as apk:
                digest = hashlib.file_digest(apk,'sha256').hexdigest()
            if stat.st_mtime_ns != path.stat().st_mtime_ns:
                continue
            entries.append(dict(id=package,name=name,version=version,size=stat.st_size,
                                hash=digest,stamp=stat.st_mtime_ns,path=str(path)))
        except (OSError,sp.SubprocessError,ValueError):
            logging.exception('Skipping %s',name)
    entries = [b for b in entries if permitted(b)]
    if entries != list(old.values()) or not INDEX.exists():
        tmp=INDEX.with_suffix('.tmp')
        tmp.write_text(json.dumps(entries))
        tmp.replace(INDEX)
    return entries


def adb_updates(entries):
    # Explicit, per-device opt-in. Never install a new package or replace a running game.
    pin=RUNTIME/'adb-device.txt'
    if not pin.exists():
        return
    adb=SDK/'platform-tools/adb.exe'
    serial=pin.read_text().strip()
    devices=[line.split()[0] for line in command(adb,'devices').splitlines() if line.endswith('\tdevice')]
    if devices != [serial] or serial.startswith('emulator-'):
        return
    def device(*args):
        return command(adb,'-s',serial,*args)
    if device('shell','getprop','ro.kernel.qemu').strip()=='1':
        return
    packages=device('shell','pm','list','packages','--show-versioncode')
    running=device('shell','ps','-A')
    for b in entries:
        pkg=b['id']
        version=re.search(r'^package:'+re.escape(pkg)+r'\s+versionCode:(\d+)',packages,re.M)
        if not version or int(version[1])>=b['version'] or pkg in running:
            continue
        try:
            with tempfile.TemporaryDirectory(dir=RUNTIME) as folder:
                apk=Path(folder)/'game.apk'
                shutil.copyfile(b['path'],apk)
                with apk.open('rb') as f:
                    if hashlib.file_digest(f,'sha256').hexdigest()!=b['hash']:
                        continue
                if verify(apk,pkg)==b['version']:
                    device('install','-r',apk)
        except (OSError,sp.SubprocessError,ValueError):
            logging.exception('ADB update failed for %s',pkg)


if __name__=='__main__':
    logging.basicConfig(filename=RUNTIME/'updates.log',level=logging.WARNING)
    try:
        adb_updates(scan())
    except Exception:
        logging.exception('Index failed')
        raise
