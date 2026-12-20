"""Install and verify one canonical per-user Windows deployment, without user history access."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

from . import __version__
from .config import startup_config
from .operations import app_command, guardian_status, processes
from .runtime_status import RECEIPT_CONFIG_KEYS, recent_receipt


def installation():
    return Path(os.environ['LOCALAPPDATA']) / 'Programs/SpeakMore/SpeakMore.exe'


def ps_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def ps_json(source):
    if os.name != 'nt': raise ValueError('部署管理只支持 Windows')
    source = "$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.UTF8Encoding]::new(); " + source
    result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', source],
                            capture_output=True, text=True, encoding='utf-8', errors='replace',
                            creationflags=subprocess.CREATE_NO_WINDOW, timeout=180)
    if result.returncode: raise RuntimeError(result.stderr.strip() or 'Windows deployment operation failed')
    return json.loads(result.stdout or '{}')


def login_consistent(expected, direct, service, direct_dev, service_dev):
    def normalized(value): return (value or '').strip().casefold()
    return (normalized(direct) == normalized(expected) == normalized(service) and
            not direct_dev and not service_dev)


def registry_reader_script():
    # Providers differ on the missing-value return code (1 or 2). Never treat a
    # failed read as absence without a successful enumeration of the same key.
    return r"""
function ReadSystemLogin([string]$Name) {
  $r=Invoke-CimMethod -Namespace root/default -ClassName StdRegProv -MethodName GetStringValue -Arguments @{hDefKey=[uint32]2147483651;sSubKeyName=$sub;sValueName=$Name}
  if($r.ReturnValue -eq 0){return $r.sValue}
  $names=Invoke-CimMethod -Namespace root/default -ClassName StdRegProv -MethodName EnumValues -Arguments @{hDefKey=[uint32]2147483651;sSubKeyName=$sub}
  if($names.ReturnValue -eq 0 -and $Name -notin @($names.sNames)){return $null}
  throw ('Cannot verify system login value '+$Name+'; read='+$r.ReturnValue+' enum='+$names.ReturnValue)
}
"""


def entry_status(app):
    app = Path(app)
    # Quote even when the path has no spaces; Electron writes this form on Windows.
    expected = '"' + str(app) + '" --silent'
    result = ps_json(registry_reader_script() + r"""
$sid=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$key='Software\Microsoft\Windows\CurrentVersion\Run'
$direct=Get-ItemProperty ('HKCU:\'+$key) -ErrorAction SilentlyContinue
$sub=$sid+'\'+$key
$real=ReadSystemLogin 'electron.app.SpeakMore'
$dev=ReadSystemLogin 'electron.app.Electron'
$shell=New-Object -ComObject WScript.Shell
$links=@()
foreach($folder in @([Environment]::GetFolderPath('Desktop'),([Environment]::GetFolderPath('StartMenu')+'\Programs'))){
  $path=Join-Path $folder 'SpeakMore.lnk'
  $link=$shell.CreateShortcut($path)
  $links+=@{path=$path;exists=(Test-Path -LiteralPath $path);target=$link.TargetPath;arguments=$link.Arguments}
}
$file=Get-Item -LiteralPath APP -ErrorAction SilentlyContinue
@{login_direct=$direct.'electron.app.SpeakMore';login_service=$real;dev_direct=$direct.'electron.app.Electron';dev_service=$dev;shortcuts=$links;installed_version=if($file){$file.VersionInfo.ProductVersion}else{$null}} | ConvertTo-Json -Depth 4
""".replace('APP -ErrorAction', ps_quote(app) + ' -ErrorAction'))
    result['login_consistent'] = login_consistent(expected, result.get('login_direct'), result.get('login_service'),
                                                 result.get('dev_direct'), result.get('dev_service'))
    result['shortcuts_consistent'] = (len(result.get('shortcuts', [])) == 2 and all(
        link.get('exists') and os.path.normcase(link.get('target') or '') == os.path.normcase(str(app)) and
        not link.get('arguments') for link in result.get('shortcuts', [])))
    result['consistent'] = bool(result['login_consistent'] and result['shortcuts_consistent'] and
                                result.get('installed_version') in (__version__, __version__ + '.0'))
    return result


def sync_entries(app, autostart=True):
    command = '"' + str(app) + '" --silent'
    return ps_json(registry_reader_script() + r"""
$sid=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$key='Software\Microsoft\Windows\CurrentVersion\Run'
$sub=$sid+'\'+$key
$command=COMMAND
New-Item -Path ('HKCU:\'+$key) -Force | Out-Null
if(AUTOSTART){
  Set-ItemProperty ('HKCU:\'+$key) -Name 'electron.app.SpeakMore' -Value $command
  $r=Invoke-CimMethod -Namespace root/default -ClassName StdRegProv -MethodName SetStringValue -Arguments @{hDefKey=[uint32]2147483651;sSubKeyName=$sub;sValueName='electron.app.SpeakMore';sValue=$command}
}else{
  Remove-ItemProperty ('HKCU:\'+$key) -Name 'electron.app.SpeakMore' -ErrorAction SilentlyContinue
  $r=Invoke-CimMethod -Namespace root/default -ClassName StdRegProv -MethodName DeleteValue -Arguments @{hDefKey=[uint32]2147483651;sSubKeyName=$sub;sValueName='electron.app.SpeakMore'}
}
if(AUTOSTART -and $r.ReturnValue -ne 0){throw 'Cannot update system login registry'}
if(-not AUTOSTART -and (ReadSystemLogin 'electron.app.SpeakMore')){throw 'Cannot remove system login registry'}
Remove-ItemProperty ('HKCU:\'+$key) -Name 'electron.app.Electron' -ErrorAction SilentlyContinue
$r=Invoke-CimMethod -Namespace root/default -ClassName StdRegProv -MethodName DeleteValue -Arguments @{hDefKey=[uint32]2147483651;sSubKeyName=$sub;sValueName='electron.app.Electron'}
if(ReadSystemLogin 'electron.app.Electron'){throw 'Cannot remove stale development login entry'}
$shell=New-Object -ComObject WScript.Shell
foreach($folder in @([Environment]::GetFolderPath('Desktop'),([Environment]::GetFolderPath('StartMenu')+'\Programs'))){
  [IO.Directory]::CreateDirectory($folder) | Out-Null
  $link=$shell.CreateShortcut((Join-Path $folder 'SpeakMore.lnk'))
  $link.TargetPath=APP
  $link.Arguments=''
  $link.WorkingDirectory=Split-Path APP
  $icon=Join-Path (Split-Path APP) 'resources\speakmore.ico'
  $link.IconLocation=if(Test-Path -LiteralPath $icon){$icon+',0'}else{APP+',0'}
  $link.Save()
}
@{updated=$true} | ConvertTo-Json
""".replace('COMMAND', ps_quote(command)).replace('AUTOSTART', '$true' if autostart else '$false')
         .replace('APP', ps_quote(app)))


def digest(path):
    with Path(path).open('rb') as stream: return hashlib.file_digest(stream, 'sha256').hexdigest()


def checked_package(root):
    root = Path(root).resolve()
    manifest = root / 'SHA256SUMS.txt'
    installers = list(root.glob('SpeakMore-*-setup-x64.exe'))
    if not manifest.is_file() or len(installers) != 1:
        raise ValueError('构建目录必须有唯一 setup-x64.exe 和 SHA256SUMS.txt')
    entries = {}
    for line in manifest.read_text(encoding='utf-8-sig').splitlines():
        if not line.strip(): continue
        sha, name = line.split(None, 1)
        entries[name.strip().replace('\\', '/')] = sha
    names = ['SpeakMore.exe', 'resources/app.asar', 'resources/core/voicedict-core.exe', 'resources/recovery.ps1']
    required = [installers[0].name] + ['win-unpacked/' + name for name in names]
    for name in required:
        p = root / name
        if not p.is_file() or entries.get(name) != digest(p):
            raise ValueError('构建文件缺失或 SHA-256 不匹配：' + name)
    return installers[0], {name:entries['win-unpacked/' + name] for name in names}


def installed_files(app, data_root):
    receipt = Path(data_root) / 'deployment.json'
    if not receipt.is_file(): return {'ok':False, 'error':'尚无安装回执'}
    data = json.loads(receipt.read_text(encoding='utf-8'))
    checks = {name:bool((app.parent / name).is_file() and digest(app.parent / name) == sha)
              for name, sha in data.get('files', {}).items()}
    required = {'SpeakMore.exe', 'resources/app.asar', 'resources/core/voicedict-core.exe'}
    if (app.parent / 'resources/recovery.ps1').exists(): required.add('resources/recovery.ps1')
    return {'ok':set(checks) == required and all(checks.values()) and data.get('app') == str(app),
            'files':checks, 'package_dir':data.get('package_dir'), 'installed_at':data.get('installed_at')}


def config_differences(runtime, saved):
    config = runtime.get('config') or {}
    expected = startup_config(saved)
    return [key for key in RECEIPT_CONFIG_KEYS
            if key not in config or key not in expected or config[key] != expected[key]]


def runtime_matches(observed, saved):
    runtime = observed.get('runtime') or {}
    return bool(observed.get('runtime_config_verified') and recent_receipt(runtime) and
                runtime.get('version') == __version__ and
                runtime.get('hotkey_version') == 'space-hold-v2' and runtime.get('hotkey_ready') and
                (runtime.get('hotkey_diagnostics') or {}).get('thread_alive') and
                not config_differences(runtime, saved))


def configured_entries(entries, saved):
    if not saved.get('autostart', True) and not any(entries.get(k) for k in
            ('login_direct', 'login_service', 'dev_direct', 'dev_service')):
        entries['login_consistent'] = True
        entries['consistent'] = bool(entries.get('shortcuts_consistent') and
                                     entries.get('installed_version') in (__version__, __version__+'.0'))
    return entries


def check(data_root):
    from .config import validate
    app = installation()
    entries = entry_status(app)
    files = installed_files(app, data_root)
    if not app.is_file():
        return {'ok':False, 'app':str(app), 'entries':entries, 'files':files}
    observed = app_command(SimpleNamespace(app=str(app), action='status', elevated=False, result_file=None), Path.cwd(), data_root)
    guard = guardian_status(app, data_root)
    config_path = Path(data_root) / 'config.json'
    saved = validate(json.loads(config_path.read_text(encoding='utf-8')) if config_path.exists() else {})
    configured_entries(entries, saved)
    expected = startup_config(saved)
    runtime_ok = runtime_matches(observed, saved)
    runtime = observed.get('runtime') or {}
    history_ok=(runtime.get('history_status') or {}).get('state') == 'ok'
    return {'ok':bool(entries['consistent'] and files['ok'] and guard['ok'] and runtime_ok and history_ok),
            'app':str(app), 'entries':entries, 'files':files, 'guard':guard,
            'runtime_matches_config':runtime_ok, 'config_differences':config_differences(runtime, saved),
            'startup_adjustments': [k for k in RECEIPT_CONFIG_KEYS if expected[k] != saved[k]],
            'receipt_recent':recent_receipt(runtime), 'history_healthy':history_ok, 'runtime':runtime}


def elevated(pid):
    import ctypes
    from ctypes import wintypes as w
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    advapi = ctypes.WinDLL('advapi32', use_last_error=True)
    kernel.OpenProcess.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    advapi.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
    handle = kernel.OpenProcess(0x1000, False, pid)
    token = w.HANDLE()
    value, size = w.DWORD(), w.DWORD()
    try:
        if not handle or not advapi.OpenProcessToken(handle, 8, ctypes.byref(token)):
            raise PermissionError('无法核实进程权限，请使用相同权限运行安装命令')
        if not advapi.GetTokenInformation(token, 20, ctypes.byref(value), 4, ctypes.byref(size)):
            raise PermissionError('无法读取进程提升状态')
        return bool(value.value)
    finally:
        if token: kernel.CloseHandle(token)
        if handle: kernel.CloseHandle(handle)


def install(package_dir, repo_root, data_root):
    app = installation()
    installer, hashes = checked_package(package_dir)
    before = entry_status(app)
    rows = processes()
    if any(r['Name'].lower() in ('speakmore.exe','voicedict-core.exe') and not r.get('ExecutablePath') for r in rows):
        raise PermissionError('现有进程身份不可读取；拒绝安装')
    from .runtime_status import verified_receipt
    runtime = verified_receipt(data_root, rows)
    if runtime and runtime.get('active_session'): raise ValueError('正在听写；待空闲后安装')
    running = any(r['Name'].lower() == 'speakmore.exe' for r in rows)
    if running and (not runtime or 'active_session' not in runtime or
                    'mic_warm' not in runtime.get('config', {})):
        raise ValueError('无法确认核心身份、空闲状态或热麦配置，拒绝安装')
    if not running and any(r['Name'].lower() == 'voicedict-core.exe' for r in rows):
        raise ValueError('存在独立核心，拒绝安装')
    previous = {'running': running}
    if running:
        from .operations import tree
        roots = [r for r in rows if r['Name'].lower() == 'speakmore.exe'
                 and '--type=' not in (r.get('CommandLine') or '')]
        if len(roots) != 1 or runtime['pid'] not in {
                r['ProcessId'] for r in tree(rows, roots[0]['ProcessId'])}:
            raise ValueError('无法唯一确认桌面与核心的父子关系')
        if elevated(runtime['pid']) != elevated(os.getpid()):
            raise PermissionError('请以与运行实例相同的权限重新执行安装，提升权限须通过 Windows UAC')
        previous.update(pid=runtime['pid'], birth=runtime['process_birth'], idle=True,
                        elevated=elevated(runtime['pid']),
                        mic_warm=runtime['config']['mic_warm'])
        from .config import validate
        cfg = Path(data_root) / 'config.json'
        if validate(json.loads(cfg.read_text('utf8')) if cfg.exists() else {})['mic_warm'] != previous['mic_warm']:
            raise ValueError('磁盘热麦设置与运行状态不同，拒绝自动恢复')
    backup = Path(data_root) / 'backups' / ('deployment-' + str(time.time_ns()))
    backup.mkdir(parents=True)
    (backup / 'runtime.json').write_text(json.dumps(previous), encoding='utf8')
    (backup / 'entries.json').write_text(json.dumps(before, ensure_ascii=False, indent=2), encoding='utf-8')
    for path in sorted({r['ExecutablePath'] for r in rows if r['Name'].lower() == 'speakmore.exe'}):
        from .control import request
        live = request(data_root, 'status', timeout=2)
        if not live.get('ok') or live['result'].get('state') != 'idle':
            raise ValueError('实时控制通道未确认空闲，停止安装')
        app_command(SimpleNamespace(app=path, action='stop', stop_reason='upgrade', elevated=False, result_file=None), repo_root, data_root)
    if app.parent.is_dir(): shutil.copytree(app.parent, backup / 'program')
    env = dict(os.environ)
    env.pop('ELECTRON_RUN_AS_NODE', None)
    result = subprocess.run([str(installer), '/S', '/currentuser', '/D=' + str(app.parent)],
                            cwd=installer.parent, env=env, creationflags=subprocess.CREATE_NO_WINDOW, timeout=180)
    if result.returncode: raise RuntimeError(f'安装程序失败 {result.returncode}；旧程序保全于 {backup}')
    for name, sha in hashes.items():
        if not (app.parent / name).is_file() or digest(app.parent / name) != sha:
            raise RuntimeError(f'安装文件不匹配：{name}；旧程序保全于 {backup}')
    from .config import validate
    config_path = Path(data_root) / 'config.json'
    config = validate(json.loads(config_path.read_text(encoding='utf-8')) if config_path.exists() else {})
    sync_entries(app, config['autostart'])
    receipt = {'app':str(app), 'package_dir':str(Path(package_dir).resolve()), 'installed_at':time.time(),
               'installer':str(installer), 'installer_sha256':digest(installer), 'files':hashes, 'backup':str(backup)}
    (Path(data_root) / 'deployment.json').write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding='utf-8')
    after = configured_entries(entry_status(app), config)
    result = {'ok':after['consistent'], **receipt, 'entries':after, 'previous':previous}
    if running:
        result.update(ok=False, restored=False, error='安装成功，服务未恢复')
        if config['mic_warm'] != previous['mic_warm']:
            return result
        deadline = time.monotonic() + 60
        import threading
        try:
            subprocess.Popen([str(app), '--silent', '--resume'], cwd=app.parent, env=env,
                             creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as exc:
            result['error'] += '：' + type(exc).__name__
            return result
        # A blocked CIM query must not extend the installation deadline.
        while time.monotonic() < deadline:
            time.sleep(1)
            sample = []
            def probe():
                try: sample.append(check(data_root))
                except (OSError, RuntimeError, ValueError, subprocess.SubprocessError): pass
            worker = threading.Thread(target=probe, daemon=True)
            worker.start()
            worker.join(max(0, deadline-time.monotonic()))
            if worker.is_alive(): break
            if not sample: continue
            status = sample[0]
            result['check'] = status
            live = status.get('runtime') or {}
            health = live.get('health') or {}
            if (status['ok'] and live.get('hotkey_ready') and health.get('healthy')
                    and elevated(live['pid']) == previous['elevated']
                    and live.get('config', {}).get('mic_warm') == previous['mic_warm']
                    and health.get('mic_open') == previous['mic_warm']):
                result.update(ok=True, restored=True)
                result.pop('error')
                break
    return result


def launch(entry, data_root):
    app = installation()
    entries = entry_status(app)
    if not entries['consistent']: raise ValueError('安装/快捷方式/登录项不一致；先 deploy install')
    if entry == 'login':
        command = entries['login_service']
        source = "$env:ELECTRON_RUN_AS_NODE=$null; $p=Start-Process -FilePath " + ps_quote(app) + " -ArgumentList '--silent','--resume' -WindowStyle Hidden -PassThru; @{requested_pid=$p.Id}|ConvertTo-Json"
        # Parse the service's command, not a guessed current executable.
        if command.strip().casefold() != ('"' + str(app) + '" --silent').casefold(): raise ValueError('登录命令不匹配')
    else:
        link = entries['shortcuts'][0 if entry == 'desktop' else 1]['path']
        source = "$env:ELECTRON_RUN_AS_NODE=$null; Start-Process -FilePath " + ps_quote(link) + "; @{shortcut=" + ps_quote(link) + "}|ConvertTo-Json"
    dispatched = ps_json(source)
    observed = None
    for _ in range(20):
        observed = check(data_root)
        if observed['ok']: break
        time.sleep(.5)
    return {'ok':bool(observed and observed['ok']), 'entry':entry, 'dispatched':dispatched, 'check':observed}
