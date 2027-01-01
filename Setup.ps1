param([string]$Go='go')
$ErrorActionPreference='Stop'
$runtime=Join-Path $env:LOCALAPPDATA 'RemoteLive'
python -m venv "$runtime/env"
if($LASTEXITCODE){throw 'Python environment failed'}
& "$runtime/env/Scripts/python.exe" -m pip install --only-binary=:all: aiortc==1.18.0 aiohttp==3.14.5 av==19.1.0
if($LASTEXITCODE){throw 'Python packages failed'}
$protoDir=Join-Path $env:LOCALAPPDATA 'Android/Sdk/emulator/lib'
if(Test-Path "$protoDir/emulator_controller.proto"){
    & "$runtime/env/Scripts/python.exe" -m pip install --only-binary=:all: grpcio==1.86.1 grpcio-tools==1.76.0 pillow==12.2.0
    if($LASTEXITCODE){throw 'Emulator stream packages failed'}
    New-Item -ItemType Directory -Force "$runtime/apps" | Out-Null
    & "$runtime/env/Scripts/python.exe" -m grpc_tools.protoc -I "$protoDir" --python_out="$runtime/apps" emulator_controller.proto
    if($LASTEXITCODE){throw 'Emulator protocol generation failed'}
}
& $Go build -C "$PSScriptRoot/gateway" -trimpath -o "$runtime/RemoteLive.exe" .
if($LASTEXITCODE){throw 'Go build failed'}
