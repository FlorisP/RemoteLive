"""Private, single-user Android test device. No desktop or physical phone input."""
import asyncio as aio
from datetime import datetime
import hashlib, json, os, re, subprocess as sp, time
from pathlib import Path
from aiohttp import web, WSMsgType
from previews.github_apps import root, api, prepare_preview, trusted_preview
from previews.updates import SDK
from games.pool import available_ram, IDLE_SECONDS, MIN_AVAILABLE
from previews.fast_preview import connection

adb=SDK/'platform-tools/adb.exe'
device='emulator-5580'
avd='RemoteLiveTest'
busy=aio.Lock()
jobs={}
RECHECK=web.AppKey("recheck",aio.Queue)
last=time.monotonic()

def run(*args,timeout=12):
    command=[adb,'-s',device,*args]
    for attempt in range(4):
        try:
            return sp.check_output(command,timeout=timeout,stderr=sp.PIPE,creationflags=sp.CREATE_NO_WINDOW)
        except sp.CalledProcessError as e:
            if attempt==3 or args[0]=='emu' or not any(msg in e.stderr for msg in (b'not found',b'offline',b'daemon',b'no devices')):raise
            time.sleep(1)

def ours():
    try:
        return run('emu','avd','name',timeout=5).splitlines()[0]==avd.encode()
    except (OSError,sp.SubprocessError,IndexError):
        return False

def ready():
    running=ours()
    if not running:
        if available_ram()<6*1024**3: raise RuntimeError('Onvoldoende vrij geheugen')
        if device in sp.check_output([adb,'devices'],creationflags=sp.CREATE_NO_WINDOW).decode(): raise RuntimeError('Emulatorpoort bezet')
        sp.Popen([SDK/'emulator/emulator.exe','-avd',avd,'-no-window','-no-snapshot','-gpu','swiftshader_indirect',
                  '-no-boot-anim','-port','5580','-grpc','8556','-grpc-use-token','-no-metrics','-camera-back','none','-camera-front','none'],
                 creationflags=sp.CREATE_NO_WINDOW,stdout=sp.DEVNULL,stderr=sp.DEVNULL,stdin=sp.DEVNULL)
    for _ in range(120):
        try:
            if (running or ours()) and run('shell','getprop','sys.boot_completed').strip()==b'1':
                run('shell','input keyevent KEYCODE_WAKEUP && wm dismiss-keyguard && settings put system screen_off_timeout 86400000')
                return
        except sp.SubprocessError: pass
        running=False
        time.sleep(2)
    raise RuntimeError('Android start niet')

def entries():
    config=json.loads((root/'config.json').read_text())
    return [dict(id=c['id'],name=c['name']) for c in config.values()]

def launch(b):
    pkg=b['id']
    if not re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_.]+[.]preview',pkg):raise ValueError()
    installed=run('shell','pm','list','packages','--show-versioncode',pkg).decode()
    found=re.search(r'^package:'+re.escape(pkg)+r'\s+versionCode:(\d+)\s*$',installed,re.M)
    if found and int(found[1])>b['version']:
        raise ValueError('Refusing to downgrade the installed preview')
    if not found or int(found[1])!=b['version']:
        with open(b['path'],'rb') as f:
            if hashlib.file_digest(f,'sha256').hexdigest()!=b['hash']:raise ValueError()
        if b'Success' not in run('install','-r',b['path'],timeout=150):raise ValueError()
    component=run('shell','cmd','package','resolve-activity','--brief',pkg).decode().splitlines()[-1]
    if not re.fullmatch(re.escape(pkg)+r'/[\w.$]+',component): raise ValueError()
    run('shell','am','start','-W','-n',component,timeout=40)

def gesture(values):
    if values==['back']:return ['keyevent','4']
    if len(values)!=5 or any(type(n)!=int for n in values):raise ValueError()
    x,y,u,v,t=values
    if not (0<=x<540 and 0<=u<540 and 0<=y<1080 and 0<=v<1080 and 0<=t<=1500):raise ValueError()
    if abs(x-u)+abs(y-v)<9 and t<400:return ['tap',str(x),str(y)]
    return ['swipe',*map(str,values)]

async def frames(ws):
    prev=None
    ping=0
    while not ws.closed:
        if time.monotonic()>ping:
            await ws.ping()
            ping=time.monotonic()+15
        frame=await aio.to_thread(run,'exec-out','screencap','-p')
        if frame.startswith(b'\x89PNG') and frame!=prev:
            await ws.send_bytes(frame)
            prev=frame
        await aio.sleep(.045)

async def preview(job,b):
    config=json.loads((root/'config.json').read_text())
    repo,=[k for k,v in config.items() if v['id']==b['id']]
    async def github(path):return await aio.to_thread(api,repo,path)
    statuses.pop(repo,None)
    sha=(await github('/commits/main'))['sha']
    for _ in range(3):
        try:build=await build_for_commit(job,b,repo,github,sha)
        finally:statuses.pop(repo,None)
        newest=(await github('/commits/main'))['sha']
        if newest==sha and build is not None:return build
        await job.report('checking','Er is een nieuwere commit. Laatste versie ophalen…')
        sha=newest
    raise RuntimeError('Main changed repeatedly')

def same_inputs(repo,old,new):
    if not all(re.fullmatch('[a-f0-9]{40}',sha) for sha in (old,new)):return False
    diff=api(repo,f'/compare/{old}...{new}')
    files=diff['files']
    # GitHub caps compare responses at 300 files. Never trust a partial list.
    def relevant(path):
        return (path.startswith(('lib/','android/','assets/','fonts/','shaders/')) or
                path in ('pubspec.yaml','pubspec.lock','l10n.yaml','build.yaml','.github/workflows/preview.yml'))
    return (diff['status']=='ahead' and 0<len(files)<300 and
            all(f['status'] in ('modified','added','removed') and not relevant(f['filename']) for f in files))

def cached_preview(repo,sha=None):
    cache=root/(repo+'-preview.json')
    try:
        saved=json.loads(cache.read_text())
        if sha is None or saved['sha']==sha or same_inputs(repo,saved['sha'],sha):
            with open(saved['path'],'rb') as f:
                if hashlib.file_digest(f,'sha256').hexdigest()==saved['hash']:return saved
    except (OSError,ValueError,KeyError,TypeError):
        return None

workflow='/actions/workflows/preview.yml'
runs=workflow+'/runs?branch=main&per_page=20'

def reusable(current):
    return current and current['conclusion']=='success' and time.time()-datetime.fromisoformat(current['created_at']).timestamp()<250000

def latest(repo,sha):
    # A successful checks-only push has no APK. Look past it for equivalent inputs.
    if not re.fullmatch('[a-f0-9]{40}',sha):raise ValueError()
    for run in api(repo,runs)['workflow_runs']:
        if run['event'] not in ('push','workflow_dispatch') or run['head_branch']!='main':continue
        source=run['head_sha']
        if not reusable(run):
            if source==sha:return run
            continue
        if not trusted_preview(run,source):continue
        if source!=sha and not same_inputs(repo,source,sha):break
        artifacts=api(repo,f"/actions/runs/{run['id']}/artifacts")['artifacts']
        if any(a['name']=='preview-'+source and not a['expired'] for a in artifacts):return run
    return None

def menu_status(repo):
    sha=api(repo,'/commits/main')['sha']
    saved=cached_preview(repo,sha)
    if saved:
        config=json.loads((root/'config.json').read_text())
        if saved.get('id')==config[repo]['id']+'.preview':return 'ready'
    current=latest(repo,sha)
    if reusable(current):return 'download'
    if not current or current['conclusion']=='success':return 'new'
    if current['status']=='completed':return 'failed'
    return 'building' if current['status']=='in_progress' else 'queued'

statuses={}
async def refresh_status(repo):
    try:state=await aio.to_thread(menu_status,repo)
    except Exception:state='unknown'
    ttl=15 if state in ('building','queued','unknown') else 90
    statuses[repo]=(time.monotonic()+ttl,state)
    return state

async def watch_menu(ws,green):
    config=json.loads((root/'config.json').read_text())
    async def update(repo):
        key=config[repo]['id']
        expires,state=statuses.get(repo,(0,None))
        if key not in jobs and time.monotonic()>=expires:
            state=await refresh_status(repo)
        if key in jobs:state=jobs[key].state
        if state=='ready':green[key]=repo
        else:green.pop(key,None)
        await ws.send_json({'id':key,'status':state})
    while not ws.closed:
        await aio.gather(*(update(repo) for repo in config))
        await aio.sleep(15)

async def build_for_commit(job,b,repo,github,sha):
    saved=await aio.to_thread(cached_preview,repo,sha)
    if saved:return saved
    dispatched=False
    for attempt in range(160):
        current=await aio.to_thread(latest,repo,sha)
        if reusable(current):
            await job.report('fetching','Testversie downloaden en controleren…')
            return await aio.to_thread(prepare_preview,repo,b['id'],current['head_sha'],current['id'])
        if job.automatic:raise RuntimeError('No completed preview')
        if not current or current['status']=='completed':
            if (await github('/commits/main'))['sha']!=sha:
                return None
            if not dispatched:
                previous=current and current['id']
                await github(workflow+'/dispatches')
                dispatched=True
            elif (current and current['id']!=previous) or attempt>6:
                raise RuntimeError('Preview failed')
        elif not dispatched:
            dispatched=True
            previous=None
        await job.report('building',f"Main {sha[:7]} testen en compileren… De pc haalt de testversie automatisch op. Je kunt later terugkomen.")
        await aio.sleep(15)
    raise TimeoutError()

class Preparation:
    """One shared job per app, independent of any viewing socket."""
    def __init__(self,b,automatic=False):
        self.automatic=automatic
        self.state='checking'
        self.message='Nieuwste commit op main zoeken…'
        self.changed=aio.Event()
        self.task=aio.create_task(preview(self,b))
        self.task.add_done_callback(lambda task:self.finish(b['id'],task))

    def finish(self,key,task):
        jobs.pop(key,None)
        self.changed.set()
        if not task.cancelled() and task.exception():
            print('Test main',type(task.exception()).__name__,flush=True)

    async def report(self,state,message):
        self.state,self.message=state,message
        self.changed.set()
        self.changed=aio.Event()

    async def follow(self,ws):
        disconnect=aio.create_task(ws.receive())
        try:
            while True:
                changed=self.changed
                await ws.send_json({'state':self.message})
                if self.task.done():return self.task.result()
                progress=aio.create_task(changed.wait())
                try:
                    await aio.wait({self.task,disconnect,progress},return_when=aio.FIRST_COMPLETED)
                    if disconnect.done():return None
                    if self.task.done():return self.task.result()
                finally:progress.cancel()
        finally:
            disconnect.cancel()
            await aio.gather(disconnect,return_exceptions=True)

async def live(request):
    global last
    if not os.environ.get('PREVIEW_TOKEN') or request.headers.get('X-Preview')!=os.environ['PREVIEW_TOKEN']:raise web.HTTPForbidden()
    ws=web.WebSocketResponse(max_msg_size=1024,autoping=True,compress=False)
    await ws.prepare(request)
    apps=entries()
    await ws.send_json({'apps':apps})
    green={}
    watcher=aio.create_task(watch_menu(ws,green)) if request.query.get('status')=='1' else None
    try:
        msg=await ws.receive()
    finally:
        if watcher:
            watcher.cancel()
            await aio.gather(watcher,return_exceptions=True)
    if msg.type!=WSMsgType.TEXT:return ws
    modern=msg.data.startswith('v2:')
    choice=msg.data.removeprefix('v2:')
    b=next((x for x in apps if x['id']==choice.removeprefix('main:')),None)
    if not b:return ws
    try:
        key=b['id']
        # Only trust readiness reported by this server on this connection.
        repo=green.get(key)
        build=await aio.to_thread(cached_preview,repo) if repo else None
        if not build:
            if key not in jobs:jobs[key]=Preparation(b)
            build=await jobs[key].follow(ws)
            if build is None:return ws
        if build['id']!=key+'.preview':raise ValueError('Wrong preview package')
        b=dict(b,**build)
    except Exception:
        if not ws.closed:await ws.send_json({'error':'Testversie niet beschikbaar. Controleer GitHub Actions of probeer het later opnieuw.'})
        return ws
    if ws.closed:return ws
    if busy.locked():
        await ws.send_json({'error':'De testtelefoon is al in gebruik.'})
        return ws
    async with busy:
        try:
            await ws.send_json({'state':b['name']+' openen…'})
            await aio.to_thread(ready)
            await aio.to_thread(launch,b)
            if repo and RECHECK in request.app:request.app[RECHECK].put_nowait(repo)
            stream=None
            if modern:
                try:
                    stream=connection(root)
                except (ImportError,OSError):
                    pass
            async def display():
                nonlocal stream
                if stream:
                    try:
                        await ws.send_json({'direct':True})
                        return await stream.send(ws)
                    except Exception as e:
                        print('Stream fallback',type(e).__name__,flush=True)
                        await stream.close()
                        stream=None
                        if ws.closed:return
                        await ws.send_json({'direct':False})
                await frames(ws)
            task=aio.create_task(display())
            task.add_done_callback(lambda _:aio.create_task(ws.close()))
            try:
                async for msg in ws:
                    if msg.type!=WSMsgType.TEXT:break
                    event=json.loads(msg.data)
                    if event==['ack']:
                        if stream:stream.ack()
                        continue
                    if isinstance(event,list) and len(event)==3:
                        if stream:await stream.pointer(event)
                        continue
                    args=gesture(event)
                    await aio.to_thread(run,'shell','input',*args)
            finally:
                task.cancel()
                await aio.gather(task,return_exceptions=True)
                if stream:await stream.close()
        except ConnectionError:
            pass
        except Exception as e:
            print('Preview',type(e).__name__,flush=True)
            if not ws.closed:await ws.send_json({'error':'Starten mislukt. Probeer opnieuw.'})
        finally:last=time.monotonic()
    return ws

async def close_idle():
    global last
    if busy.locked() or last is None:return
    ram=available_ram()
    if time.monotonic()-last<IDLE_SECONDS and (ram is None or ram>=MIN_AVAILABLE):return
    checked=last
    running=await aio.to_thread(ours)
    if busy.locked() or checked!=last:return
    async with busy:
        if running:await aio.to_thread(run,'emu','kill')
        last=None

async def collect_previews(recheck):
    # Download only. Keep the periodic scan independent of individual app launches.
    next_scan=0
    while True:
        try:
            config=json.loads((root/'config.json').read_text())
            try:
                selected=[await aio.wait_for(recheck.get(),max(0,next_scan-time.monotonic()))]
            except TimeoutError:
                selected=config
                next_scan=time.monotonic()+120
            for repo in selected:
                b=config[repo]
                key=b['id']
                if key in jobs:continue
                try:
                    state=await refresh_status(repo)
                    if state=='download' and key not in jobs:
                        jobs[key]=Preparation(b,automatic=True)
                except Exception as e:print('Preview scan',repo,type(e).__name__,flush=True)
        except Exception as e:
            print('Preview config',type(e).__name__,flush=True)
            await aio.sleep(120)

async def background(app):
    async def work():
        while True:
            try:await close_idle()
            except Exception as e:print('App scan',type(e).__name__,flush=True)
            await aio.sleep(3)
    app[RECHECK]=aio.Queue()
    workers=[aio.create_task(work()),aio.create_task(collect_previews(app[RECHECK]))]
    yield
    for worker in workers:worker.cancel()
    await aio.gather(*workers,return_exceptions=True)

if __name__=='__main__':
    app=web.Application()
    app.cleanup_ctx.append(background)
    app.router.add_get('/preview',live)
    web.run_app(app,host='127.0.0.1',port=18694)
