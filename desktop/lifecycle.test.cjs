const {test} = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const {execFileSync, spawnSync} = require('node:child_process')
const {lifecycle} = require('./lifecycle.cjs')

function isolated(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'speakmore-lifecycle-'))
  t.after(() => fs.rmSync(dir, {recursive:true, force:true}))
  return dir
}

test('complete exit blocks the login item and both recovery paths until manual launch', t => {
  const dir = isolated(t)
  const life = lifecycle(dir)
  const marker = path.join(dir, 'guardian.stop')
  life.stop('tray')
  for (const argv of [[], ['--guardian'], ['--recovery']]) {
    assert.equal(life.begin(true, argv), false)
    assert.equal(JSON.parse(fs.readFileSync(marker)).reason, 'user-exit')
  }
  assert.equal(life.begin(false, []), true)
  assert.equal(fs.existsSync(marker), false)
  life.stop('window')
  assert.equal(life.begin(true, ['--resume']), true)
  assert.equal(fs.existsSync(marker), false)
  fs.writeFileSync(marker, '1797239666343')
  assert.equal(life.begin(true, []), false)
})

test('unknown quit, session end and exceptions never request a permanent stop', t => {
  const dir = isolated(t)
  const life = lifecycle(dir)
  life.record('unclassified-quit')
  life.record('uncaught-exception')
  life.sessionEnd()
  assert.equal(fs.existsSync(path.join(dir, 'guardian.stop')), false)
  assert.equal(life.begin(true, ['--guardian']), true)
  assert.equal(fs.existsSync(path.join(dir, 'guardian.stop.session')), false)
  const events = fs.readFileSync(path.join(dir,'lifecycle.jsonl'),'utf8').trim().split('\n').map(JSON.parse)
  assert.deepEqual(events.map(e=>e.reason), ['unclassified-quit','uncaught-exception','session-end','start'])
  assert.equal(events.at(-1).source, 'guardian')
})

test('scheduled launcher has no console, propagates the check exit code and supports reinstall',
  {skip: process.platform !== 'win32'}, t => {
    const dir = path.join(isolated(t), '测试 profile')
    const launcher = path.join(dir, 'SpeakMore.Recovery.exe')
    const script = path.join(dir, 'Programs', 'SpeakMore', 'resources', 'recovery.ps1')
    const env = {...process.env, LOCALAPPDATA:dir, SM_TEST_LAUNCHER:launcher}
    const install = () => execFileSync('powershell.exe', ['-NoProfile','-NonInteractive','-Command',
      '. .\\recovery.ps1; Install-RecoveryLauncher $env:SM_TEST_LAUNCHER'],
      {cwd:__dirname, env, windowsHide:true})
    const check = () => spawnSync(launcher, [], {env, windowsHide:true, timeout:15000}).status
    install()
    assert.equal(check(), 2)
    install()
    const pe = fs.readFileSync(launcher)
    assert.equal(pe.readUInt16LE(pe.readUInt32LE(0x3c) + 24 + 68), 2) // IMAGE_SUBSYSTEM_WINDOWS_GUI
    fs.mkdirSync(path.dirname(script), {recursive:true})
    fs.writeFileSync(script, `param($Mode)
      $ErrorActionPreference = 'Stop'
      Add-Type -Name ConsoleProbe -Namespace Test -MemberDefinition '[System.Runtime.InteropServices.DllImport("kernel32.dll")] public static extern System.IntPtr GetConsoleWindow();'
      if ($Mode -ne 'Check' -or [Test.ConsoleProbe]::GetConsoleWindow() -ne [IntPtr]::Zero) { exit 9 }
      exit 37`)
    assert.equal(check(), 37)
  })

test('only the expected current-user minute task qualifies for migration',
  {skip: process.platform !== 'win32'}, () => {
    execFileSync('powershell.exe', ['-NoProfile','-NonInteractive','-Command',`
      . .\\recovery.ps1
      $legacyExe = 'powershell.exe'
      $legacyArgs = 'expected'
      $launcher = 'SpeakMore.Recovery.exe'
      $sid = 'S-1-5-21-101'
      $principal = @{UserId=$sid; RunLevel=0; LogonType=3}
      $action = @{Type=0; Path=$legacyExe; Arguments=$legacyArgs}
      $trigger = @{Type=1; Enabled=$true; Repetition=@{Interval='PT1M'}}
      $task = @{Definition=@{Principal=$principal; Actions=@{1=$action}; Triggers=@{1=$trigger}}}
      function Assert-Kind($expected) {
        if ((Get-RecoveryTaskKind $task) -ne $expected) { throw "Expected $expected" }
      }
      Assert-Kind 'legacy-powershell'
      $action.Arguments = 'different'
      Assert-Kind 'foreign'
      $action.Path = $launcher
      Assert-Kind 'foreign'
      $action.Arguments = ''
      Assert-Kind 'windowless'
      $principal.RunLevel = 1
      Assert-Kind 'foreign'
      $principal.RunLevel = 0
      $trigger.Repetition.Interval = 'PT5M'
      Assert-Kind 'foreign'
      $trigger.Repetition.Interval = 'PT1M'
      $principal.UserId = 'S-1-5-21-102'
      Assert-Kind 'foreign'
    `], {cwd:__dirname, windowsHide:true})
  })

test('one-shot checker honors stop, startup, session, existing processes, mutex and retry limit',
  {skip: process.platform !== 'win32'}, t => {
    const dir = isolated(t)
    const output = execFileSync('powershell.exe', ['-NoProfile','-NonInteractive','-Command',`
      . .\\recovery.ps1
      $dir = $env:SM_TEST_DIR
      $app = Join-Path $dir 'SpeakMore.exe'
      $marker = Join-Path $dir 'guardian.stop'
      $login = '"' + $app + '" --silent'
      $script:starts = 0
      function Start-Process { $script:starts++ }
      function Test-GuardianPresent { return $guard }
      function Get-ItemProperty {
        param($LiteralPath)
        if ($LiteralPath -like '*StartupApproved*') { return @{'electron.app.SpeakMore'=$approved} }
        return @{'electron.app.SpeakMore'=$login}
      }
      function Get-Process {
        if ($processName) { [pscustomobject]@{ProcessName=$processName; SessionId=[Diagnostics.Process]::GetCurrentProcess().SessionId} }
      }
      function Check-Decision($expected) {
        Invoke-RecoveryCheck $app $dir
        $s = Get-Content (Join-Path $dir 'recovery.json') -Raw | ConvertFrom-Json
        if ($s.decision -ne $expected) { throw "$expected got $($s.decision)" }
      }
      Check-Decision 'missing-install'
      Set-Content -LiteralPath $app -Value 'fixture'
      Set-Content -LiteralPath $marker -Value 'stop'
      Check-Decision 'stopped'
      Remove-Item -LiteralPath $marker
      Set-Content -LiteralPath ($marker + '.session') -Value 'session'
      Check-Decision 'session-end'
      Remove-Item -LiteralPath ($marker + '.session')
      $approved = @(3,0)
      Check-Decision 'autostart-off'
      $approved = @(2,0)
      $processName = 'SpeakMore'
      Check-Decision 'desktop-present'
      $processName = 'voicedict-core'
      Check-Decision 'core-present'
      $processName = $null
      $guard = $true
      Check-Decision 'guardian-present'
      $guard = $false
      if ($script:starts) { throw 'Unexpected start' }
      1..3 | ForEach-Object { Check-Decision 'recover' }
      Check-Decision 'rate-limited'
      $script:starts
    `], {cwd:__dirname, env:{...process.env,SM_TEST_DIR:dir}, windowsHide:true, encoding:'utf8'})
    assert.equal(output.trim(), '3')
  })
