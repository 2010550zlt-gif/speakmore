const {app, BrowserWindow, Tray, Menu, ipcMain, nativeImage, screen, dialog} = require('electron')
const {spawn} = require('node:child_process')
const path = require('node:path')
if (process.platform === 'win32') app.setAppUserModelId('com.voicedict.speakmore')
const windowIcon = app.isPackaged ? path.join(process.resourcesPath,'speakmore.ico') : path.join(__dirname,'assets','icon.ico')
const readline = require('node:readline')
let win, hud, hudReady = false, tray, child, seq = 0, requests = new Map(), isQuiting = false, coreError = ''
let hotkeyStatus = { installed: false, reserved: false, warning: null }
const dev = !app.isPackaged
const silentStart = process.argv.includes('--silent') || process.argv.includes('--background')
const showStart = process.argv.includes('--show') || process.argv.includes('--open')
const silent = silentStart && !showStart
const guardianScript = path.join(app.getPath('userData'), 'guardian.ps1')
const guardianStop = path.join(app.getPath('userData'), 'guardian.stop')
const life = app.isPackaged ? require('./lifecycle.cjs').lifecycle(app.getPath('userData')) : null
let exitReason = 'unclassified-quit'
let hotkeyHint = '按住 Ctrl+Shift+V 说话'
function syncGuardian() {
  if (!app.isPackaged) return
  const appPath = process.execPath
  const script = `param([string]$AppPath,[string]$StopMarker)
$mutex = New-Object Threading.Mutex($false, 'Local\\SpeakMoreGuardian')
if (-not $mutex.WaitOne(0)) { exit 0 }
try {
  $starts = @()
  while ($true) {
    if (Test-Path -LiteralPath $StopMarker) { exit 0 }
    if (Test-Path -LiteralPath ($StopMarker + '.session')) { exit 0 }
    $running = Get-CimInstance Win32_Process -Filter "Name='SpeakMore.exe'" -ErrorAction SilentlyContinue | Where-Object { $_.ExecutablePath -ieq $AppPath -and $_.CommandLine -notmatch '--type=' }
    Set-Content -LiteralPath ($StopMarker + '.heartbeat') -Value $PID
    $starts = @($starts | Where-Object { $_ -gt (Get-Date).AddMinutes(-10) })
    if (-not $running -and $starts.Count -lt 3 -and -not (Test-Path -LiteralPath $StopMarker)) {
      Start-Sleep -Seconds ([math]::Pow(2,$starts.Count))
      if ((Test-Path -LiteralPath $StopMarker) -or (Test-Path -LiteralPath ($StopMarker + '.session'))) { exit 0 }
      $starts += Get-Date
      Start-Process -FilePath $AppPath -ArgumentList '--silent','--guardian' -WindowStyle Hidden
    }
    Start-Sleep -Seconds 5
  }
} finally { $mutex.ReleaseMutex(); $mutex.Dispose() }`
  require('node:fs').mkdirSync(path.dirname(guardianScript), { recursive: true })
  require('node:fs').writeFileSync(guardianScript, script, 'utf8')
  const quotePs = value => `'${String(value).replace(/'/g, "''")}'`
  const args = `-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "${guardianScript}" -AppPath "${appPath}" -StopMarker "${guardianStop}"`
  const bootstrap = `Start-Process -FilePath 'powershell.exe' -WindowStyle Hidden -ArgumentList ${quotePs(args)}`
  spawn('powershell.exe', ['-NoProfile', '-NonInteractive', '-WindowStyle', 'Hidden', '-Command', bootstrap], { windowsHide: true, stdio: 'ignore' })
}
function quitByUser(source) {
  if (isQuiting) return
  try { life?.stop(source) } catch {
    dialog.showErrorBox('无法完全退出', '无法保存停止标记，请检查用户目录的写入权限。')
    return
  }
  exitReason = 'user-exit'
  isQuiting = true
  app.quit()
}
function updateHotkeyHint(config) {
  const hk = config.hotkey
  const key = hk.vk === 32 ? '空格' : hk.vk >= 65 && hk.vk <= 90 ? String.fromCharCode(hk.vk) : `VK${hk.vk}`
  const combo = [hk.ctrl && 'Ctrl', hk.alt && 'Alt', hk.shift && 'Shift', key].filter(Boolean).join('+')
  hotkeyHint = config.trigger === 'toggle' ? `按 ${combo} 开始或结束` : `长按 ${combo} 说话，松开投递`
  tray?.setToolTip(`SpeakMore · ${hotkeyHint}`)
}
ipcMain.on('hud:rendered', (event, session_id) => {
  if (hud && !hud.isDestroyed() && event.sender === hud.webContents)
    request('hud.rendered', {session_id}).catch(()=>{})
})
function sendHud(event) {
  if (!hud || hud.isDestroyed()) return
  if (event.type === 'recording') {
    const area = screen.getPrimaryDisplay().workArea
    const [w, h] = hud.getSize()
    hud.setPosition(area.x + Math.round((area.width - w) / 2), area.y + area.height - h - 16)
    hud.showInactive()
  }
  if (hudReady) hud.webContents.send('hud:event', event)
}
function send(event) {
  if (event.type==='health-restart' && !isQuiting && child) {
    if (coreRestarts.filter(t=>Date.now()-t<600000).length < 3)
      request('health.restart').catch(()=>{})
    else send({type:'error',message:'核心多次故障，已暂停自动重启'})
    return
  }
  if (win && !win.isDestroyed()) win.webContents.send('core:event', event); sendHud(event) }
function startCore() {
  coreError = ''
  const exe = app.isPackaged ? path.join(process.resourcesPath,'core','voicedict-core.exe') : 'python'
  child = spawn(exe, app.isPackaged ? ['--stdio'] : ['-m','vdict.service','--stdio'], {stdio:['pipe','pipe','pipe'], windowsHide:true, cwd:app.isPackaged ? process.resourcesPath : path.resolve(__dirname,'..')})
  const coreProcess = child
  readline.createInterface({input:child.stdout}).on('line', line => {
    try { const msg=JSON.parse(line); if (msg.id && requests.has(msg.id)) { requests.get(msg.id)(msg); requests.delete(msg.id) } else send(msg) } catch {}
  })
  coreProcess.stderr.on('data', data => {const text = data.toString(); coreError = (coreError + text).slice(-800); console.error(text)})
  coreProcess.stdin.on('error', () => {})
  coreProcess.on('error', error => { coreError = error.message })
  coreProcess.on('close', code => {
    if (!isQuiting) life?.record('core-exit', {code})
    if (child === coreProcess) child = null
    for (const settle of requests.values()) settle({ok:false,error:{message:'听写服务已退出，请重新连接。'}})
    requests.clear()
    send({type:'core-exit', code, message: coreError.split('\n').map(line=>line.trim()).filter(Boolean).slice(-2).join(' ')})
    if (!isQuiting) {
      coreRestarts = coreRestarts.filter(t => Date.now()-t < 600000)
      if (coreRestarts.length >= 3) {
        send({type:'error', message:'核心反复退出，已暂停自动重启'})
        return
      }
      coreRestarts.push(Date.now())
      const delay = 1000 * 2 ** (coreRestarts.length - 1)
      setTimeout(async () => {
        if (isQuiting || child) return
        try { await restartCore() }
        catch { if (!isQuiting && !child) startCore() }
      }, delay)
    }
  })
}
let coreRestarts = []
function monitorDesktop() {
  const fs = require('node:fs')
  let missed = 0, attempts = []
  function tick() {
    if (isQuiting || !app.isPackaged || fs.existsSync(guardianStop)) return
    try {
      fs.writeFileSync(guardianStop+'.desktop', String(Date.now()))
      if (Date.now()-fs.statSync(guardianStop+'.heartbeat').mtimeMs < 12000) { missed=0; return }
    } catch {}
    if (++missed >= 3) {
      attempts = attempts.filter(t=>Date.now()-t < 600000)
      if (attempts.length >= 3) {
        if (missed === 3) send({type:'error',message:'守护多次失联，已暂停重建'})
        return
      }
      missed=0
      attempts.push(Date.now())
      syncGuardian()
    }
  }
  setInterval(tick, 5000).unref()
  for (const event of ['resume','unlock-screen']) require('electron').powerMonitor.on(event, () => {
    tick()
    if (!isQuiting) request('health.wake').catch(()=>{})
  })
}
function request(action,args={}) { return new Promise((resolve,reject)=>{ if (!child || !child.stdin.writable) { reject(new Error('听写服务未运行，请重新连接。')); return } const id=String(++seq); requests.set(id,m=>m.ok?resolve(m.result):reject(new Error(m.error.message))); child.stdin.write(JSON.stringify({protocol:1,id,action,args})+'\n') }) }
async function restartCore() {
  if (!child) startCore()
  await request('status')
  hotkeyStatus = await request('hotkey.install')
  send({type:'hotkey-status', ...hotkeyStatus})
}
function createHud() {
  const area = screen.getPrimaryDisplay().workArea
  const width = Math.min(520, area.width - 48)
  // 紧贴内容区分配窗口高度，减少透明空白区域。
  const height = 180
  hud = new BrowserWindow({width, height, x: area.x + Math.round((area.width - width) / 2), y: area.y + area.height - height - 16,
    frame: false, transparent: true, alwaysOnTop: true, skipTaskbar: true, focusable: false, resizable: false,
    hasShadow: false, show: false, webPreferences: {preload: path.join(__dirname, 'hud-preload.cjs'), contextIsolation: true, nodeIntegration: false, sandbox: true}})
  hud.setAlwaysOnTop(true, 'screen-saver')
  hud.setIgnoreMouseEvents(true)
  hud.webContents.on('did-finish-load', () => { hudReady = true })
  hud.loadFile(path.join(__dirname, 'hud.html'))
}
function create() {
 win=new BrowserWindow({icon:windowIcon,width:1040,height:740,minWidth:760,minHeight:560,show:false,backgroundColor:'#f4f6f7',webPreferences:{preload:path.join(__dirname,'preload.cjs'),contextIsolation:true,nodeIntegration:false,sandbox:true}})
 win.once('ready-to-show',()=>{if(!silent)win.show()})
 if(dev) win.loadURL('http://127.0.0.1:5173'); else win.loadFile(path.join(__dirname,'dist/index.html'))
 win.on('close',e=>{ if(!isQuiting){e.preventDefault();win.hide()} })
 win.on('query-session-end',()=>life?.record('query-session-end'))
 win.on('session-end',()=>{exitReason='session-end';isQuiting=true;life?.sessionEnd()})
 tray=new Tray(nativeImage.createFromPath(path.join(__dirname,'assets','icon.png')).resize({width:32,height:32}))
 tray.setToolTip(`SpeakMore · ${hotkeyHint}`)
 tray.setContextMenu(Menu.buildFromTemplate([
   {label:'打开',click:()=>win.show()},
   {label:'完全退出…',click:async()=>{
     const {response}=await dialog.showMessageBox({type:'question',buttons:['取消','完全退出'],defaultId:0,cancelId:0,
       message:'完全退出 SpeakMore？',detail:'热键、麦克风和自动恢复将停止，直到手动打开 SpeakMore。'})
     if (response===1) quitByUser('tray')
   }}
 ]))
 tray.on('click',()=>win.show())
 if(silent) setTimeout(()=>{try{tray.displayBalloon({title:'SpeakMore 已在后台运行',content:hotkeyHint})}catch{}},1200)
}
const hasLock=app.requestSingleInstanceLock()
if(!hasLock) app.quit()
else app.on('second-instance',(_,argv)=>{const quiet=argv.includes('--silent')||argv.includes('--background');if(!quiet&&win){if(win.isMinimized())win.restore();win.show();win.focus()}})
process.on('uncaughtExceptionMonitor',()=>{if(hasLock) life?.record('uncaught-exception')})
app.on('render-process-gone',(_event,_contents,details)=>{
  if(hasLock&&!isQuiting) life?.record('renderer-exit',{reasonCode:details.reason,code:details.exitCode})
})
app.whenReady().then(()=>{
  if(!hasLock)return
  if(life && !life.begin(silent, process.argv)){
    exitReason='stopped'
    app.quit()
    return
  }
  if(life) Menu.setApplicationMenu(null)
  syncGuardian();monitorDesktop();startCore();create();createHud();setTimeout(()=>{request('hotkey.install').then(status=>{hotkeyStatus=status;send({type:'hotkey-status',...status})}).catch(e=>{hotkeyStatus={installed:false,reserved:false,warning:e.message};send({type:'hotkey-status',...hotkeyStatus});send({type:'error',message:e.message})});request('config.get').then(c=>{updateHotkeyHint(c);app.setLoginItemSettings({openAtLogin:c.autostart,args:['--silent']})}).catch(()=>{})},800)})
ipcMain.handle('hotkey:status',()=>hotkeyStatus)
ipcMain.handle('core:request',async(_,action,args)=>{const result=await request(action,args);if(action==='config.set'){if(Object.hasOwn(args,'autostart'))app.setLoginItemSettings({openAtLogin:args.autostart,args:['--silent']});updateHotkeyHint(await request('config.get'))}return result})
ipcMain.handle('core:restart',restartCore)
ipcMain.on('window:minimize',()=>win.hide())
ipcMain.on('window:quit',event=>{if(event.sender===win.webContents)quitByUser('window')})
app.on('before-quit',()=>{
  isQuiting=true
  if(hasLock && exitReason==='unclassified-quit') life?.record(exitReason)
  if(child&&!child.killed){
    child.stdin.write(JSON.stringify({protocol:1,id:'shutdown',action:'shutdown'})+'\n')
    setTimeout(()=>child?.kill(),1500)
  }
})
