"""CLI process management for the existing desktop and loopback ASR deployment."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path


def processes():
    if os.name != 'nt': raise ValueError('后台进程管理只支持 Windows')
    query = ('[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new(); '
             'Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,Name,'
             'ExecutablePath,CommandLine,@{Name="Created";Expression={$_.CreationDate.ToUniversalTime().ToString("o")}}'
             ' | ConvertTo-Json -Compress')
    result = subprocess.run(['powershell.exe', '-NoProfile', '-Command', query],
                            capture_output=True, text=True, encoding='utf-8', errors='replace',
                            creationflags=subprocess.CREATE_NO_WINDOW, check=True)
    rows = json.loads(result.stdout or '[]')
    return rows if isinstance(rows, list) else [rows]


def same_path(a, b):
    return bool(a and b) and os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def tree(rows, root):
    ids = {root}
    while True:
        expanded = ids | {r['ProcessId'] for r in rows if r['ParentProcessId'] in ids}
        if expanded == ids: return [r for r in rows if r['ProcessId'] in ids]
        ids = expanded


def kill_owned(identity):
    rows = processes()
    current = next((r for r in rows if r['ProcessId'] == identity['ProcessId']), None)
    if current is None: return
    if current['Created'] != identity['Created'] or not same_path(current['ExecutablePath'], identity['ExecutablePath']):
        raise ValueError('PID 身份不匹配或不可读取，拒绝停止')
    result = subprocess.run(['taskkill.exe', '/PID', str(current['ProcessId']), '/T', '/F'],
                            capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise PermissionError('停止进程失败；管理员实例需使用 --elevated')
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if not any(r['ProcessId'] == current['ProcessId'] and r['Created'] == current['Created'] for r in processes()):
            return
        time.sleep(.2)
    raise TimeoutError('等待进程停止超时')


def probe_server():
    import httpx
    try:
        with httpx.Client(trust_env=False, timeout=2) as client:
            response = client.get('http://127.0.0.1:8080/health')
        return response.status_code == 200
    except httpx.HTTPError:
        return False


def server_command(args, data_root):
    state_path = data_root / 'cli-local-server.json'
    identity = json.loads(state_path.read_text(encoding='utf-8')) if state_path.exists() else None
    rows = processes()
    owned = bool(identity and any(r['ProcessId'] == identity['ProcessId'] and
                 r['Created'] == identity['Created'] and same_path(r['ExecutablePath'], identity['ExecutablePath']) for r in rows))
    if args.action == 'server-status':
        return {'ok':True, 'healthy':probe_server(), 'managed_running':owned,
                'model': identity.get('model') if owned else None,
                'pid':identity['ProcessId'] if owned else None, 'state_path':str(state_path)}
    if args.action == 'server-stop':
        if owned: kill_owned(identity)
        return {'ok':True, 'stopped':owned, 'healthy':probe_server()}
    if not 1 <= args.wait <= 60: raise ValueError('--wait 必须为 1–60 秒')
    model = args.model or '1.7b'
    if model not in ('0.6b', '1.7b'): raise ValueError('server-start --model 只接受 0.6b 或 1.7b')
    if owned:
        if identity['model'] != model: raise ValueError('先 server-stop 再切换服务模型')
        ready = probe_server()
        return {'ok':ready, 'healthy':ready, 'already_running':True, 'model':model, 'pid':identity['ProcessId']}
    import socket
    try:
        with socket.create_connection(('127.0.0.1', 8080), timeout=1):
            raise ValueError('8080 已有未托管服务；保留原服务，请先确认其模型')
    except OSError:
        pass
    root = Path(args.server_root or (Path.home() / 'qwen-asr')).resolve()
    python, proxy = root / '.venv/Scripts/python.exe', root / 'asr_proxy.py'
    if not python.is_file() or not proxy.is_file(): raise ValueError('找不到已有 Qwen Python/代理部署')
    logs = root / 'logs'
    logs.mkdir(exist_ok=True)
    stamp = str(time.time_ns())
    out_path, err_path = logs / f'cli-{stamp}.out.log', logs / f'cli-{stamp}.err.log'
    with out_path.open('xb') as out, err_path.open('xb') as err:
        process = subprocess.Popen([str(python), str(proxy), '--models', model, '--default-model', model,
                                    '--ws-port', '0'], cwd=root, stdin=subprocess.DEVNULL,
                                    stdout=out, stderr=err, creationflags=subprocess.CREATE_NO_WINDOW)
    identity = next((r for r in processes() if r['ProcessId'] == process.pid), None)
    if identity is None: raise RuntimeError('代理启动失败；查看日志 ' + str(err_path))
    identity.update(model=model, stdout=str(out_path), stderr=str(err_path))
    data_root.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(identity, ensure_ascii=False, indent=2), encoding='utf-8')
    deadline = time.monotonic() + args.wait
    while time.monotonic() < deadline:
        if probe_server():
            return {'ok':True, 'healthy':True, 'model':model, 'pid':process.pid,
                    'stdout':str(out_path), 'stderr':str(err_path)}
        if process.poll() is not None: break
        time.sleep(.3)
    return {'ok':False, 'healthy':False, 'pid':process.pid, 'pending':process.poll() is None,
            'stdout':str(out_path), 'stderr':str(err_path)}


def app_command(args, repo_root, data_root):
    app = Path(args.app).resolve()
    if app.name.lower() != 'speakmore.exe' or not app.is_file():
        raise ValueError('--app 须为已有 SpeakMore.exe')
    if args.result_file:
        output = Path(args.result_file)
        if args.elevated or output.exists() or not output.parent.is_dir():
            raise ValueError('--result-file 只用于非提权子命令，须为已有目录中的新文件')

    def respond(result):
        if args.result_file:
            with output.open('x', encoding='utf-8') as handle:
                json.dump(result, handle, ensure_ascii=False)
        return result

    if args.elevated:
        import ctypes
        from ctypes import wintypes
        data_root.mkdir(parents=True, exist_ok=True)
        result_file = data_root / ('cli-app-' + str(time.time_ns()) + '.json')
        argv = [str(repo_root/'sm.py'), 'app', args.action, '--app', str(app), '--result-file', str(result_file)]
        shell = ctypes.WinDLL('shell32', use_last_error=True)
        shell.ShellExecuteW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                       wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int]
        shell.ShellExecuteW.restype = ctypes.c_ssize_t
        result = shell.ShellExecuteW(None, 'runas', sys.executable, subprocess.list2cmdline(argv), str(repo_root), 0)
        if result <= 32: raise PermissionError('Windows UAC 启动未完成')
        deadline = time.monotonic() + 55
        while time.monotonic() < deadline:
            if result_file.exists():
                try: return json.loads(result_file.read_text(encoding='utf-8'))
                except json.JSONDecodeError: pass  # The child may still be writing.
            time.sleep(.3)
        raise TimeoutError('等待管理员后台操作结果超时：' + str(result_file))
    try:
        rows = processes()
        # Confirm executable path; inaccessible elevated paths are never guessed.
        matched = [r for r in rows if same_path(r['ExecutablePath'], app)]
        by_id = {r['ProcessId']:r for r in rows}
        roots = []
        for row in matched:
            current = row
            seen = {current['ProcessId']}
            while (parent := by_id.get(current['ParentProcessId'])) and parent['Name'].lower() == app.name.lower():
                if parent['ProcessId'] in seen or parent['Created'] > current['Created']:
                    raise ValueError('进程父子身份异常，拒绝操作')
                seen.add(parent['ProcessId'])
                if parent.get('ExecutablePath') and not same_path(parent['ExecutablePath'], app):
                    raise PermissionError('桌面父进程身份不可读取；使用 --elevated')
                current = parent
            if current not in roots: roots.append(current)
        if args.action == 'status':
            from .runtime_status import verified_receipt
            family = [r for root in roots for r in tree(rows, root['ProcessId'])]
            receipt = verified_receipt(data_root, family)
            unknown = [r for r in rows if r['Name'].lower() == app.name.lower() and not r.get('ExecutablePath')]
            result = {'ok':True, 'app':str(app), 'running':True if roots else (None if unknown else False), 'processes':matched,
                    'configured_engine':(json.loads((data_root/'config.json').read_text(encoding='utf-8')).get('engine')
                                         if (data_root/'config.json').exists() else None),
                    'runtime_config_verified':bool(receipt), 'runtime':receipt, 'health':(receipt or {}).get('health'),
                    'identity_paths_missing':len(unknown)}
            return respond(result)
        if not roots and any(r['Name'].lower() == app.name.lower() and not r.get('ExecutablePath') for r in rows):
            raise PermissionError('有身份不可读取的 SpeakMore 实例；使用 --elevated')
        if args.action in ('stop', 'restart'):
            app_data = Path(os.environ.get('APPDATA', Path.home() / 'AppData/Roaming')) / 'voicedict'
            marker = app_data / 'guardian.stop'
            app_data.mkdir(parents=True, exist_ok=True)
            reason = getattr(args, 'stop_reason', 'cli-' + args.action)
            event = {'at':time.time_ns() // 1_000_000, 'reason':reason, 'pid':os.getpid()}
            marker.write_text(json.dumps(event), encoding='ascii')
            try:
                log = app_data / 'lifecycle.jsonl'
                if log.exists() and log.stat().st_size >= 256 * 1024:
                    log.replace(app_data / 'lifecycle.jsonl.1')
                with log.open('a', encoding='utf-8') as stream:
                    stream.write(json.dumps(event) + '\n')
            except OSError:
                pass  # The stop marker remains authoritative.
            marker_text = str(marker).lower()
            guardians = [r for r in rows if r['Name'].lower() == 'powershell.exe' and
                         'guardian.ps1' in (r.get('CommandLine') or '').lower() and
                         str(app).lower() in (r.get('CommandLine') or '').lower() and
                         marker_text in (r.get('CommandLine') or '').lower()]
            for guardian in guardians:
                kill_owned(guardian)
        for root in roots: kill_owned(root)
        if args.action == 'stop': result = {'ok':True, 'stopped_pids':[r['ProcessId'] for r in roots]}
        else:
            env = dict(os.environ)
            env.pop('ELECTRON_RUN_AS_NODE', None)
            process = subprocess.Popen([str(app), '--silent', '--resume'], cwd=app.parent, env=env,
                                       creationflags=subprocess.CREATE_NO_WINDOW)
            deadline = time.monotonic() + 12
            core = []
            while time.monotonic() < deadline and process.poll() is None:
                family = tree(processes(), process.pid)
                core = [r for r in family if r['Name'].lower() == 'voicedict-core.exe']
                if core: break
                time.sleep(.3)
            result = {'ok':process.poll() is None and bool(core), 'pid':process.pid,
                      'core_pids':[r['ProcessId'] for r in core], 'background':True,
                      'configured_engine':json.loads((data_root/'config.json').read_text(encoding='utf-8')).get('engine'),
                      'runtime_config_verified':False}
    except Exception as exc:
        if not args.result_file: raise
        result = {'ok':False, 'error':type(exc).__name__ + ': ' + str(exc)}
    return respond(result)


def recovery_task(app, data_root, action):
    from .deployment import installation, installed_files
    if not same_path(app, installation()):
        raise ValueError('定时巡检只支持当前用户的统一安装路径')
    if action == 'enable':
        files = installed_files(installation(), data_root)
        if not files['ok'] or not files['files'].get('resources/recovery.ps1'):
            raise ValueError('请先安装含巡检脚本的版本并核对安装哈希')
    script = Path(__file__).resolve().parents[1] / 'desktop/recovery.ps1'
    result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-File', str(script),
                             '-Mode', action], capture_output=True, text=True, encoding='utf-8',
                            errors='replace', timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode: raise RuntimeError(result.stderr.strip() or '无法访问 SpeakMore 巡检任务')
    return json.loads(result.stdout)


def recovery_status(app, data_root, directory):
    from .deployment import installation
    if not same_path(app, installation()): return None
    try:
        result = recovery_task(app, data_root, 'status')
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        result = {'ok':False, 'error':str(exc)}
    try:
        last = json.loads((directory/'recovery.json').read_text(encoding='utf-8-sig'))
        result['last_check'] = last
        result['age_s'] = round(time.time() - last['at']/1000, 2)
    except (OSError, KeyError, TypeError, ValueError):
        result['last_check'] = None
    try:
        lines = (directory/'lifecycle.jsonl').read_text(encoding='utf-8').splitlines()
        result['recent_events'] = [json.loads(line) for line in lines[-6:]]
    except (OSError, ValueError):
        result['recent_events'] = []
    return result


def guardian_status(app, data_root):
    from .deployment import login_consistent, registry_reader_script
    app = Path(app).resolve()
    if app.name.lower() != 'speakmore.exe' or not app.is_file():
        raise ValueError('--app 须为已有 SpeakMore.exe')
    app_text = str(app).replace("'", "''")
    query = (registry_reader_script() + "[Console]::OutputEncoding=[Text.UTF8Encoding]::new(); $ErrorActionPreference='Stop'; "
             "$r=Get-ItemProperty 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run' -ErrorAction SilentlyContinue; "
             "$sid=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value; "
             "$sub=$sid+'\\Software\\Microsoft\\Windows\\CurrentVersion\\Run'; "
             "$real=ReadSystemLogin 'electron.app.SpeakMore'; $dev=ReadSystemLogin 'electron.app.Electron'; "
             "$stop=Join-Path $env:APPDATA 'voicedict\\guardian.stop'; "
             f"$g=Get-CimInstance Win32_Process -Filter \"Name='powershell.exe'\" | Where-Object {{$_.ProcessId -ne $PID -and $_.CommandLine -like '*guardian.ps1*' -and $_.CommandLine -like '*{app_text}*'}} | "
             "Select-Object ProcessId,ExecutablePath,CommandLine; "
             f"[pscustomobject]@{{guardians=@($g); stop_requested=(Test-Path -LiteralPath $stop); login_item=$r.'electron.app.SpeakMore'; login_service=$real; dev_direct=$r.'electron.app.Electron'; dev_service=$dev}} | ConvertTo-Json -Compress -Depth 3")
    result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', query],
                            capture_output=True, text=True, encoding='utf-8', errors='replace',
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError('读取 Windows 守护任务失败：' + (result.stderr.strip() or 'PowerShell error'))
    system = json.loads(result.stdout or '{}')
    process = app_command(type('Args', (), {'app':str(app), 'action':'status', 'elevated':False, 'result_file':None})(),
                          Path.cwd(), data_root)
    guardian_rows = system.get('guardians') or []
    if isinstance(guardian_rows, dict): guardian_rows = [guardian_rows]
    matched_guardians = [row for row in guardian_rows if str(app).lower() in (row.get('CommandLine') or '').lower() and
                         'guardian.ps1' in (row.get('CommandLine') or '').lower()]
    stop_requested = bool(system.get('stop_requested'))
    guardian_matches = len(matched_guardians) == 1 and not stop_requested
    expected_login = '"' + str(app) + '" --silent'
    login_matches = login_consistent(expected_login, system.get('login_item'), system.get('login_service'),
                                     system.get('dev_direct'), system.get('dev_service'))
    runtime = process.get('runtime') or {}
    health = runtime.get('health')
    if runtime.get('config', {}).get('autostart') is False:
        login_matches = not any(system.get(k) for k in ('login_item','login_service','dev_direct','dev_service'))
    marker = Path(os.environ.get('APPDATA', Path.home() / 'AppData/Roaming')) / 'voicedict' / 'guardian.stop'
    def age(suffix):
        try: return round(time.time() - Path(str(marker)+suffix).stat().st_mtime, 2)
        except OSError: return None
    desktop_age = age('.desktop')
    guard_age = age('.heartbeat')
    if health is not None:
        guardian_matches = guardian_matches and all(v is not None and v < 20 for v in (desktop_age, guard_age))
    runtime_ok = bool((health is None or health.get('healthy')) and process.get('running') and process.get('runtime_config_verified') and
                       process.get('runtime', {}).get('hotkey_ready'))
    return {'ok':bool(guardian_matches and login_matches and runtime_ok), 'app':str(app),
            'recovery':recovery_status(app, data_root, marker.parent),
            'desktop_heartbeat_s':desktop_age, 'guardian_heartbeat_s':guard_age,
            'guardian':{'running':guardian_matches, 'count':len(matched_guardians), 'stop_requested':stop_requested,
                        'pids':[row.get('ProcessId') for row in matched_guardians]},
            'autostart':{'registered':login_matches, 'command':system.get('login_item'),
                         'system_command':system.get('login_service')},
            'health':health,
            'desktop_running':process.get('running'), 'core_verified':process.get('runtime_config_verified'),
            'hotkey_ready':process.get('runtime', {}).get('hotkey_ready') if process.get('runtime') else None,
            'active_session':process.get('runtime', {}).get('active_session') if process.get('runtime') else None}
