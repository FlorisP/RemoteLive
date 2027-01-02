import os,subprocess as sp,json,re,hashlib,sys
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

# The gateway runs this script with Python's isolated mode (-I).
if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

root=Path(os.environ['LOCALAPPDATA'])/'RemoteLive/apps'
# pythonw has no console to inherit. Keep all Git, curl and signing tools windowless.
def output(args, **kwargs):
    return sp.check_output(args, creationflags=sp.CREATE_NO_WINDOW, **kwargs)

def execute(args, **kwargs):
    return sp.run(args, creationflags=sp.CREATE_NO_WINDOW, **kwargs)

def api(repo,url):
    if not re.fullmatch('[a-zA-Z0-9-]+',repo):raise ValueError('repository')
    base='https://api.github.com/repos/FlorisP/'+repo
    if not url.startswith(('/releases/','/actions/','/commits/','/compare/')):raise ValueError('route')
    cred=output(['git','credential','fill'],input=f'protocol=https\nhost=github.com\npath=FlorisP/{repo}.git\n\n'.encode(),env=dict(os.environ,GIT_TERMINAL_PROMPT='0',GCM_INTERACTIVE='never'))
    token=next(line[9:] for line in cred.splitlines() if line.startswith(b'password='))
    args=['curl.exe','-q','-fsS','--max-time','35','-H','@-']
    if url=='/actions/workflows/preview.yml/dispatches':
        return output(args+['-X','POST','-d','{"ref":"main"}',base+url],input=b'Authorization: Bearer '+token+b'\n')
    args.extend(['--retry','2'])
    if not (url.startswith('/releases/assets/') or url.endswith('/zip')):
        return json.loads(output(args+[base+url],input=b'Authorization: Bearer '+token+b'\n'))
    loc=output(args+['-H','Accept: application/vnd.github+json' if url.endswith('/zip') else 'Accept: application/octet-stream','-o','NUL','-w','%{redirect_url}',base+url],input=b'Authorization: Bearer '+token+b'\n')
    if not re.match(rb'https://(?:release-assets[.]githubusercontent[.]com|[a-z0-9-]+[.]blob[.]core[.]windows[.]net)/',loc) or b'"' in loc or b'\n' in loc: raise ValueError('redirect')
    return loc
def download(repo,asset,path,artifact=False):
    url=api(repo,('/actions/artifacts/%d/zip' if artifact else '/releases/assets/%d') % int(asset['id']))
    args=['curl.exe','-q','-fsS','--retry','2','--max-time','90']
    location=b'url = "'+url+b'"\n'
    if artifact:
        def block(start):
            end=min(start+4194304,asset['size'])-1
            data=output(args+['-r',f'{start}-{end}','--max-filesize','4194304','-K','-'],input=location)
            if len(data)!=end-start+1:raise ValueError('incomplete artifact')
            return data
        with ThreadPoolExecutor(4) as pool,path.open('wb') as f:
            for chunk in pool.map(block,range(0,asset['size'],4194304)):f.write(chunk)
    else:
        execute(args+['--max-filesize',str(asset['size']),'-o',path,'-K','-'],input=location,check=True)
    with path.open('rb') as f: digest=hashlib.file_digest(f,'sha256').hexdigest()
    if path.stat().st_size!=asset['size'] or asset['digest']!='sha256:'+digest: raise ValueError('digest')
    return digest

def sync(online=True):
    from previews.updates import verify
    cfg=json.loads((root/'config.json').read_text())
    # Release only: the shared preview configuration must not launch RemoteLive inside itself.
    cfg['RemoteLive']=dict(id='nl.florisp.remotelive',name='RemoteLive',asset='RemoteLive.apk',
                           cert='5ab03e686a659a56bd885fb2a8732ab05bcb16c772c527b9b3de939f663e95c7')
    index=root/'index.json'
    old={e['id']:e for e in json.loads(index.read_text())} if index.exists() else {}
    def refresh(repo):
        c=cfg[repo]
        pkg=c['id']
        prev=old.get(pkg)
        try:
            if online:
                release=api(repo,'/releases/latest')
                a,=[item for item in release['assets'] if item['name']==c['asset']]
            else:
                a=json.loads((root/(repo+'.json')).read_text())
            digest=a['digest'].removeprefix('sha256:')
            if not re.fullmatch('[a-f0-9]{64}',digest) or not 0<a['size']<=1073741824: raise ValueError('invalid asset')
            path=root/(digest+'.apk')
            if not path.exists():
                tmp=root/(repo+'.part')
                seed=root/(repo+'.apk')
                if seed.exists() and not online:
                    tmp=seed
                else:
                    download(repo,a,tmp)
                with tmp.open('rb') as f:
                    if hashlib.file_digest(f,'sha256').hexdigest()!=digest:raise ValueError('hash')
                version=verify(tmp,pkg,c['cert'])
                if prev and version<=prev['version'] and prev['hash']!=digest:raise ValueError('version')
                tmp.replace(path)
            if path.stat().st_size!=a['size']:raise ValueError('size')
            if prev and prev['hash']==digest and prev['stamp']==path.stat().st_mtime_ns:return prev
            with path.open('rb') as f:
                if hashlib.file_digest(f,'sha256').hexdigest()!=digest:raise ValueError('hash')
            version=verify(path,pkg,c['cert'])
            if prev and (version<prev['version'] or version==prev['version'] and prev['hash']!=digest):raise ValueError('rollback')
            return dict(id=pkg,name=c['name'],version=version,size=a['size'],hash=digest,path=str(path),stamp=path.stat().st_mtime_ns)
        except Exception as e:
            print(repo,type(e).__name__,getattr(e,'returncode',''),flush=True)
            if prev and Path(prev['path']).is_file() and Path(prev['path']).stat().st_mtime_ns==prev['stamp']:return prev
    items=[x for x in map(refresh,cfg) if x]
    tmp=index.with_suffix('.tmp')
    tmp.write_text(json.dumps(items))
    tmp.replace(index)
    return items

def trusted_preview(run,sha):
    return (run['event'] in ('push','workflow_dispatch') and
            (run['head_sha'],run['head_branch'],run['conclusion'],run['path'])==
            (sha,'main','success','.github/workflows/preview.yml'))

def prepare_preview(repo,pkg,sha,run_id):
    import tempfile,zipfile,shutil
    from previews.updates import verify, JAVA,TOOLS
    run=api(repo,'/actions/runs/'+str(int(run_id)))
    if not trusted_preview(run,sha):
        raise ValueError('Unexpected workflow')
    artifacts=api(repo,'/actions/runs/'+str(int(run_id))+'/artifacts')['artifacts']
    artifact,=[a for a in artifacts if a['name']=='preview-'+sha and not a['expired']]
    if not 0<artifact['size_in_bytes']<512*1024**2:raise ValueError('size')
    dest=root/(repo+'-preview.apk')
    with tempfile.TemporaryDirectory(dir=root) as folder:
        folder=Path(folder)
        archive=folder/'apk.zip'
        download(repo,dict(artifact,size=artifact['size_in_bytes']),archive,True)
        unsigned=folder/'source.apk'
        signed=folder/'preview.apk'
        with zipfile.ZipFile(archive) as z:
            if z.namelist()!=['app-release.apk'] or z.infolist()[0].file_size>512*1024**2:raise ValueError('payload')
            with z.open('app-release.apk') as src, unsigned.open('wb') as out:shutil.copyfileobj(src,out)
        execute([JAVA,'-jar',TOOLS/'lib/apksigner.jar','sign','--ks',Path.home()/'.android/debug.keystore',
                '--ks-key-alias','androiddebugkey','--ks-pass','pass:android','--out',signed,unsigned],timeout=120,check=True)
        version=verify(signed,pkg+'.preview')
        with signed.open('rb') as f:digest=hashlib.file_digest(f,'sha256').hexdigest()
        signed.replace(dest)
        meta=dest.with_suffix('.json')
        info=dict(id=pkg+'.preview',version=version,sha=sha,path=str(dest),hash=digest)
        meta.with_suffix('.tmp').write_text(json.dumps(info))
        meta.with_suffix('.tmp').replace(meta)
        return info

if __name__=='__main__':
    sync()
