param([ValidateSet('Check','Status','Enable','Disable')][string]$Mode = 'Check')
$ErrorActionPreference = 'Stop'

# One-shot check for the current interactive user. A running desktop and its
# guardian already supervise each other. Never replace a live or unknown core.
function Test-GuardianPresent {
    $mutex = $null
    if (-not [Threading.Mutex]::TryOpenExisting('Local\SpeakMoreGuardian',[ref]$mutex)) { return $false }
    $mutex.Dispose()
    return $true
}

function Get-RecoveryDecision($App, $Marker, $Recent) {
    if (Test-Path -LiteralPath $Marker) { return 'stopped' }
    if (-not (Test-Path -LiteralPath $App -PathType Leaf)) { return 'missing-install' }
    $session = Get-Item -LiteralPath ($Marker + '.session') -ErrorAction SilentlyContinue
    if ($session -and $session.LastWriteTimeUtc -gt [DateTime]::UtcNow.AddMinutes(-2)) { return 'session-end' }
    $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion'
    $login = (Get-ItemProperty -LiteralPath "$key\Run").'electron.app.SpeakMore'
    $approval = (Get-ItemProperty -LiteralPath "$key\Explorer\StartupApproved\Run" -ErrorAction SilentlyContinue).'electron.app.SpeakMore'
    if ($login -ne ('"' + $App + '" --silent') -or ($approval -and $approval[0] -notin 2,6)) { return 'autostart-off' }
    $sessionId = [Diagnostics.Process]::GetCurrentProcess().SessionId
    $live = @(Get-Process | Where-Object { $_.ProcessName -in 'SpeakMore','voicedict-core' -and $_.SessionId -eq $sessionId })
    if ($live.ProcessName -contains 'SpeakMore') { return 'desktop-present' }
    if ($live.Count) { return 'core-present' }
    if (Test-GuardianPresent) { return 'guardian-present' }
    if ($Recent.Count -ge 3) { return 'rate-limited' }
    return 'recover'
}

function Invoke-RecoveryCheck($App, $Directory) {
    $marker = Join-Path $Directory 'guardian.stop'
    $state = Join-Path $Directory 'recovery.json'
    $now = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
    $recent = @()
    if (Test-Path -LiteralPath $state) {
        $previous = Get-Content -LiteralPath $state -Raw -Encoding UTF8 | ConvertFrom-Json
        $recent = @($previous.attempts | Where-Object { $_ -gt ($now - 600000) })
    }
    $decision = Get-RecoveryDecision $App $marker $recent
    if ($decision -eq 'recover') { $recent += $now }
    $result = @{at=$now; decision=$decision; attempts=$recent}
    [IO.Directory]::CreateDirectory($Directory) | Out-Null
    $utf8 = [Text.UTF8Encoding]::new($false)
    [IO.File]::WriteAllText("$state.tmp", ($result | ConvertTo-Json -Compress), $utf8)
    if (Test-Path -LiteralPath $state) { [IO.File]::Replace("$state.tmp", $state, "$state.bak") }
    else { [IO.File]::Move("$state.tmp", $state) }
    if ($decision -eq 'recover' -and -not (Test-Path -LiteralPath $marker)) {
        $env:ELECTRON_RUN_AS_NODE = $null
        Start-Process -FilePath $App -WorkingDirectory (Split-Path $App) -ArgumentList '--silent','--recovery' -WindowStyle Hidden
    }
}

function Install-RecoveryLauncher($Path) {
    $directory = Split-Path $Path
    [IO.Directory]::CreateDirectory($directory) | Out-Null
    $temp = Join-Path $directory ([Guid]::NewGuid().ToString('N') + '.exe')
    try {
        $source = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'RecoveryLauncher.cs') -Raw -Encoding UTF8
        Add-Type -TypeDefinition $source -OutputAssembly $temp -OutputType WindowsApplication
        if (Test-Path -LiteralPath $Path) { [IO.File]::Replace($temp, $Path, [NullString]::Value) }
        else { [IO.File]::Move($temp, $Path) }
    } finally {
        if (Test-Path -LiteralPath $temp) { [IO.File]::Delete($temp) }
    }
}

function Get-RecoveryTaskKind($Task) {
    if (-not $Task) { return 'absent' }
    $def = $Task.Definition
    $principal = $def.Principal
    $user = $principal.UserId
    if ($user -notlike 'S-1-*') {
        $user = ([Security.Principal.NTAccount]$user).Translate([Security.Principal.SecurityIdentifier]).Value
    }
    if ($def.Actions.Count -ne 1 -or $user -ne $sid -or
        $principal.LogonType -ne 3 -or $principal.RunLevel -ne 0 -or
        $def.Triggers.Count -ne 1 -or $def.Triggers.Item(1).Type -ne 1 -or
        $def.Triggers.Item(1).Repetition.Interval -ne 'PT1M' -or -not $def.Triggers.Item(1).Enabled) {
        return 'foreign'
    }
    $action = $def.Actions.Item(1)
    if ($action.Type -ne 0 -or $action.WorkingDirectory) { return 'foreign' }
    if ($action.Path -eq $launcher -and -not $action.Arguments) { return 'windowless' }
    if ($action.Path -eq $legacyExe -and $action.Arguments -eq $legacyArgs) { return 'legacy-powershell' }
    return 'foreign'
}

# Tests dot-source only the functions, using isolated state and mocked process queries.
if ($MyInvocation.InvocationName -eq '.') { return }
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$app = Join-Path $env:LOCALAPPDATA 'Programs\SpeakMore\SpeakMore.exe'
$scriptPath = Join-Path (Split-Path $app) 'resources\recovery.ps1'
if ($Mode -eq 'Check') {
    if ($PSCommandPath -ne $scriptPath) { throw 'Only the installed check can run.' }
    Invoke-RecoveryCheck $app (Join-Path $env:APPDATA 'voicedict')
    return
}

$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$name = "SpeakMore Recovery $sid"
$legacyExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$legacyArgs = '-NoProfile -NonInteractive -WindowStyle Hidden -File "' + $scriptPath + '" -Mode Check'
$launcher = Join-Path $env:LOCALAPPDATA 'Voicedict\recovery\SpeakMore.Recovery.exe'
$service = New-Object -ComObject Schedule.Service
$service.Connect()
$folder = $service.GetFolder('\')
function Get-RecoveryTask {
    try { return $folder.GetTask($name) }
    catch { if ($_.Exception.HResult -ne -2147024894) { throw } }
}
$task = Get-RecoveryTask
$kind = Get-RecoveryTaskKind $task
if ($Mode -ne 'Status' -and $kind -eq 'foreign') {
    throw 'Existing task has a different owner, action or schedule. Refusing to modify it.'
}
if ($Mode -eq 'Enable') {
    Install-RecoveryLauncher $launcher
    if (-not $task) {
        $definition = $service.NewTask(0)
        $definition.RegistrationInfo.Description = 'SpeakMore - check once a minute while signed in. Honors full exit and disabled login startup.'
        $definition.Principal.UserId = $sid
        $definition.Principal.LogonType = 3 # interactive token, no saved password
        $definition.Principal.RunLevel = 0
        $definition.Settings.DisallowStartIfOnBatteries = $false
        $definition.Settings.StopIfGoingOnBatteries = $false
        $definition.Settings.StartWhenAvailable = $true
        $definition.Settings.MultipleInstances = 2
        $definition.Settings.ExecutionTimeLimit = 'PT0S'
        $trigger = $definition.Triggers.Create(1)
        $trigger.StartBoundary = (Get-Date).AddSeconds(5).ToString('yyyy-MM-ddTHH:mm:ss')
        $trigger.Repetition.Interval = 'PT1M'
        $action = $definition.Actions.Create(0)
        $action.Path = $launcher
        $task = $folder.RegisterTaskDefinition($name, $definition, 2, $sid, $null, 3)
    } elseif ($kind -eq 'legacy-powershell') {
        # TASK_UPDATE preserves the original trigger and avoids a gap in coverage.
        $definition = $task.Definition
        $action = $definition.Actions.Item(1)
        $action.Path = $launcher
        $action.Arguments = ''
        $definition.Settings.Enabled = $true
        $task = $folder.RegisterTaskDefinition($name, $definition, 4, $sid, $null, 3)
    } else { $task.Enabled = $true }
} elseif ($Mode -eq 'Disable' -and $task) {
    $folder.DeleteTask($name, 0)
}
$task = Get-RecoveryTask
$kind = Get-RecoveryTaskKind $task
$matches = $kind -in 'windowless','legacy-powershell'
$enabled = [bool]($matches -and $task.Enabled)
$ready = $kind -eq 'windowless' -and (Test-Path -LiteralPath $launcher -PathType Leaf)
@{ok=if ($Mode -eq 'Disable') {-not $task} else {$enabled -and ($ready -or ($Mode -eq 'Status' -and $kind -eq 'legacy-powershell'))};
  name=$name; registered=[bool]$task; launch_mode=$kind; windowless_ready=$ready;
  enabled=$enabled; matches=$matches; last_result=if ($task) {$task.LastTaskResult} else {$null};
  next_run=if ($task) {$task.NextRunTime.ToString('s')} else {$null}} | ConvertTo-Json -Compress
