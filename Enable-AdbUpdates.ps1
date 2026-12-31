param([switch]$Disable)
$ErrorActionPreference='Stop'
$file=Join-Path $env:LOCALAPPDATA 'RemoteLive/adb-device.txt'
if($Disable){
    if(Test-Path -LiteralPath $file){Remove-Item -LiteralPath $file}
    return
}
$adb=Join-Path $env:LOCALAPPDATA 'Android/Sdk/platform-tools/adb.exe'
$devices=@(& $adb devices | ForEach-Object { if($_ -match '^(\S+)\s+device$'){$Matches[1]} })
if($devices.Count -ne 1 -or $devices[0] -match '^emulator-'){throw 'Sluit precies één geautoriseerde telefoon aan.'}
$device=$devices[0]
$physical=& $adb -s $device shell getprop ro.kernel.qemu
if($LASTEXITCODE -ne 0 -or $physical -eq '1'){throw 'Geen fysieke telefoon.'}
if((Test-Path -LiteralPath $file) -and (Get-Content -LiteralPath $file -Raw).Trim() -ne $device){
    throw 'Schakel de vorige koppeling eerst uit met -Disable.'
}
Set-Content -LiteralPath $file -Value $device -NoNewline -Encoding ascii
Write-Output 'ADB-updates gekoppeld voor dit toestel.'
