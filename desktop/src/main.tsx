import React, { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Activity, ArrowRight, AudioLines, Check, ChevronRight, Clock3, Copy, FileAudio, FileText, Headphones, Info, Keyboard, LoaderCircle, Mic, Minus, Monitor, RefreshCw, Search, Settings, ShieldCheck, Sparkles, Square, Trash2, Wallet, X, Zap } from 'lucide-react'
import './style.css'
import TracePanel from './TracePanel'
import { version } from '../package.json'

type CoreEvent = { type: string; session_id?: string; text?: string; raw?: string; state?: string; error?: string; message?: string; at?: number; level?: number; installed?: boolean; reserved?: boolean; reserve_error?: number | null; warning?: string | null }
type CoreStatus = { state: string; active?: string | null; history_status?: {state: string; path: string; error?: string} }
type HotkeyStatus = { installed: boolean; reserved: boolean; reserve_error?: number | null; warning?: string | null }
type Config = {
  mode: string; engine: string; stream_model: string; sync_model: string; local_model: string; polish_model?: string
  local_asr_url: string; local_api_key_file: string; local_cloud_fallback?: boolean; asr_context: string
  local_stream_model?: string; local_model_dir?: string; local_vad_model?: string
  local_threads?: number; local_interim_interval?: number; language: string
  local_refine?: boolean; local_refine_model_dir?: string
  numeric_guard?: 'equivalent' | 'warn' | 'strict'
  input_device: string | number | { name: string; hostapi: string } | null
  trigger: string; max_seconds: number; history_days: number; failed_audio_days: number
  auto_focus_input: boolean; retain_failed_audio: boolean; history_enabled: boolean; autostart: boolean
  hotkey: { ctrl: boolean; alt: boolean; shift: boolean; vk: number }; hotkey_hold_ms?: number
}
type Session = { id: string; created: number; text?: string; raw?: string; error?: string; state: string; mode?: string; audio_retained?: boolean }
type UsageRow = { id: string; model: string; kind: string; status: string; created?: number; elapsed_ms?: number; release_to_done_ms?: number; usage?: Record<string, unknown>; estimate_cny?: number }
type Usage = { calls: number; estimated_cny: number | null; unknown_usage: number; unknown_costs: number; billing_note: string; rows: UsageRow[] }
type Device = { index: number; id: { name: string; hostapi: string }; name: string; hostapi: string }
type Bridge = { request: (action: string, args?: unknown) => Promise<unknown>; onEvent: (callback: (event: CoreEvent) => void) => () => void; hotkeyStatus: () => Promise<HotkeyStatus>; restart: () => Promise<void>; minimize: () => void; quit: () => void }
declare global { interface Window { speakmore?: Bridge } }
type Page = 'dictate' | 'history' | 'settings' | 'usage' | 'trace'
type Connection = 'loading' | 'ready' | 'disconnected' | 'preview'
type Confirmation = { title: string; detail: string; action: string; danger?: boolean; run: () => Promise<void> }

const bridge = window.speakmore
const previewConfig: Config = {
  mode: 'quick', engine: 'local', stream_model: 'fun-asr-realtime', sync_model: 'qwen3-asr-flash',
  local_model: 'Qwen3-ASR-1.7B-Q8_0', local_asr_url: 'http://127.0.0.1:8080/v1/chat/completions',
  local_api_key_file: '', local_cloud_fallback: true, asr_context: '', input_device: null, trigger: 'hold', max_seconds: 120,
  local_stream_model: 'sensevoice-int8-zh-2024-07-17',
  local_model_dir: '',
  local_vad_model: '', local_threads: 4, local_interim_interval: 1.2,
  language: 'zh', local_refine: false, numeric_guard: 'equivalent',
  local_refine_model_dir: '',
  history_days: 30, failed_audio_days: 7, auto_focus_input: true, retain_failed_audio: false,
  history_enabled: true, autostart: false, hotkey: { ctrl: true, alt: false, shift: true, vk: 86 },
}
const navigation = [
  { id: 'dictate', icon: AudioLines, label: '语音听写', subtitle: '实时状态、试录与识别结果' },
  { id: 'history', icon: Clock3, label: '历史记录', subtitle: '查找和管理已保存的听写' },
  { id: 'trace', icon: FileText, label: '链路日志', subtitle: '识别输入、模型请求、门控与最终投递' },
  { id: 'usage', icon: Activity, label: '用量与耗时', subtitle: '识别调用、耗时与费用估算' },
  { id: 'settings', icon: Settings, label: '偏好设置', subtitle: '识别、设备和使用偏好' },
] as const
const stateLabels: Record<string, string> = {
  delivered: '已投递', recovered: '文本已保留', timeout_recovered: '超时 · 文本已保留',
  cancelled: '已取消', failed: '失败', timeout: '超时', too_short: '录音过短', no_speech: '未识别人声',
  recording: '正在聆听', processing: '正在识别', organizing: '正在整理', idle: '准备就绪',
}
const eventLabels: Record<string, string> = {
  recording: '开始录音', released: '录音结束', preview: '收到实时预览', organizing: '整理文字',
  fallback: '已回退原文', result: '识别完成', delivery: '投递处理', complete: '会话结束',
  asr_fallback: '本地识别异常，云端重试',
  error: '发生错误', retry: '重试识别', focus: '校验输入位置', clipboard: '剪贴板保护',
}
const formatNumber = (value: number) => value.toLocaleString('zh-CN')
const formatCost = (value: number) => value.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 6 })
function shortcut(cfg: Config | null) {
  const hk = cfg?.hotkey ?? previewConfig.hotkey
  return [...(hk.ctrl ? ['Ctrl'] : []), ...(hk.alt ? ['Alt'] : []), ...(hk.shift ? ['Shift'] : []), hk.vk === 32 ? '空格' : hk.vk >= 65 && hk.vk <= 90 ? String.fromCharCode(hk.vk) : `VK${hk.vk}`]
}
function scheme(cfg: Config) {
  return cfg.engine === 'local' ? 'local-stream' : cfg.engine === 'local-http' ? 'local-http' : cfg.engine === 'stream' ? (cfg.stream_model === 'paraformer-realtime-8k-v2' ? 'paraformer-8k' : cfg.stream_model === 'paraformer-realtime-v2' ? 'paraformer-v2' : cfg.stream_model === 'qwen-audio-3.1-asr-flash-streaming' ? 'economy' : cfg.stream_model === 'qwen-audio-3.1-asr-flash-message' ? 'qwen-message' : 'fast') : cfg.sync_model.endsWith('-filetrans') ? 'batch' : 'sync'
}
function Field({ id, title, hint, children }: { id: string; title: string; hint: string; children: React.ReactNode }) {
  return <div className="setting"><div className="setting-label"><label htmlFor={id}>{title}</label><p id={`${id}-hint`}>{hint}</p></div><div className="setting-control">{children}</div></div>
}
function EmptyState({ icon: Icon, title, description, children }: { icon: typeof Mic; title: string; description: string; children?: React.ReactNode }) {
  return <div className="empty-state"><span className="empty-icon"><Icon size={25} /></span><h3>{title}</h3><p>{description}</p>{children}</div>
}
function ConfirmDialog({ value, busy, onClose, onConfirm }: { value: Confirmation | null; busy: boolean; onClose: () => void; onConfirm: () => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => { if (value) ref.current?.showModal(); else ref.current?.close() }, [value])
  return <dialog ref={ref} aria-labelledby="dialog-title" aria-describedby="dialog-description" onCancel={event => { event.preventDefault(); if (!busy) onClose() }}>
    <div className="dialog-icon">{value?.danger ? <Trash2 size={23} /> : <Info size={23} />}</div>
    <h2 id="dialog-title">{value?.title}</h2><p id="dialog-description">{value?.detail}</p>
    <div className="dialog-actions"><button autoFocus disabled={busy} onClick={onClose}>取消</button><button className={value?.danger ? 'danger-solid' : 'primary'} disabled={busy} onClick={onConfirm}>{busy && <LoaderCircle className="spin" size={16} />}{value?.action}</button></div>
  </dialog>
}

function App() {
  const [page, setPage] = useState<Page>('dictate')
  const [connection, setConnection] = useState<Connection>(bridge ? 'loading' : 'preview')
  const [reconnect, setReconnect] = useState(0)
  const [status, setStatus] = useState<CoreStatus>({ state: 'idle' })
  const [hotkeyStatus, setHotkeyStatus] = useState<HotkeyStatus | null>(null)
  const [cfg, setCfg] = useState<Config | null>(bridge ? null : previewConfig)
  const [draft, setDraft] = useState<Config | null>(null)
  const [events, setEvents] = useState<CoreEvent[]>([])
  const [transcript, setTranscript] = useState('')
  const [testText, setTestText] = useState('')
  const [testing, setTesting] = useState(false)
  const [inputLevel, setInputLevel] = useState(0)
  const [fallback, setFallback] = useState(false)
  const [history, setHistory] = useState<Session[]>([])
  const [usage, setUsage] = useState<Usage | null>(null)
  const [devices, setDevices] = useState<Device[]>([])
  const [key, setKey] = useState('')
  const [keyInfo, setKeyInfo] = useState({ available: false, source: '' })
  const [notice, setNotice] = useState<{ text: string; error: boolean } | null>(null)
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(false)
  const [loadError, setLoadError] = useState('')
  const [historyHealth, setHistoryHealth] = useState<CoreStatus['history_status']>()
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState('all')
  const [visibleCount, setVisibleCount] = useState(12)
  const [refresh, setRefresh] = useState(0)
  const [audio, setAudio] = useState<Record<string, string>>({})
  const audioUrls = useRef<Record<string, string>>({})
  const [confirmation, setConfirmation] = useState<Confirmation | null>(null)
  const busyRef = useRef(false)
  const heading = useRef<HTMLHeadingElement>(null)
  const testInput = useRef<HTMLTextAreaElement>(null)
  const testStartPending = useRef(false)
  const currentSession = useRef<string | null>(null)
  const receiverPending = useRef<{ id: string; before: string; start: number; end: number; at: number; expected: string | null } | null>(null)
  const receiverTimer = useRef<number | undefined>(undefined)
  const currentPage = navigation.find(item => item.id === page)!
  const connected = connection === 'ready'
  const recording = status.state === 'recording'
  const hasLivePreview = cfg?.engine === 'local' || cfg?.engine === 'stream'
  const processing = status.state === 'processing' || status.state === 'organizing'
  const ready = connected && !!cfg
  const model = cfg ? (cfg.engine === 'local' ? (cfg.local_stream_model ?? 'sensevoice-int8') : cfg.engine === 'local-http' ? cfg.local_model : cfg.engine === 'stream' ? cfg.stream_model : cfg.sync_model) : '等待连接'
  const keys = shortcut(cfg)
  const spaceHold = !!cfg && cfg.hotkey.vk === 32 && !cfg.hotkey.ctrl && !cfg.hotkey.alt && !cfg.hotkey.shift && cfg.trigger === 'hold'
  const recentUsageRows = [...(usage?.rows ?? [])].sort((a, b) => (b.created ?? 0) - (a.created ?? 0))
  const messageRows = recentUsageRows.filter(row => row.model === 'qwen-audio-3.1-asr-flash-message' && row.kind === 'asr')
  const messageTokens = (key: 'input_tokens' | 'prompt_tokens' | 'output_tokens' | 'completion_tokens') => messageRows.reduce((total, row) => {
    const value = row.usage?.[key]
    if (typeof value === 'number' && Number.isFinite(value) && value >= 0) return total + value
    const fallback = key === 'input_tokens' ? row.usage?.prompt_tokens : key === 'output_tokens' ? row.usage?.completion_tokens : undefined
    return typeof fallback === 'number' && Number.isFinite(fallback) && fallback >= 0 ? total + fallback : total
  }, 0)
  const messageUnknownUsage = messageRows.filter(row => !row.usage).length
  const messageKnownCost = messageRows.reduce((total, row) => total + (typeof row.estimate_cny === 'number' ? row.estimate_cny : 0), 0)

  async function call<T>(action: string, args?: unknown): Promise<T> {
    if (!bridge) throw new Error('此功能需要在 SpeakMore 桌面端使用。')
    return await bridge.request(action, args) as T
  }
  async function perform(action: () => Promise<void>, success?: string) {
    if (busyRef.current) return
    busyRef.current = true; setBusy(true)
    try { await action(); if (success) setNotice({ text: success, error: false }) }
    catch (error) { setNotice({ text: error instanceof Error ? error.message : '操作失败，请重试。', error: true }) }
    finally { busyRef.current = false; setBusy(false) }
  }
  useEffect(() => {
    if (!bridge) return
    let disposed = false
    setConnection('loading')
    Promise.all([call<CoreStatus>('status'), call<Config>('config.get'), call<{ available: boolean; source: string }>('key.available'), bridge.hotkeyStatus()])
      .then(([nextStatus, config, credentials, hotkey]) => {
        if (disposed) return
        setStatus(nextStatus); setHistoryHealth(nextStatus.history_status); currentSession.current = nextStatus.active ?? null
        setCfg(config); setKeyInfo(credentials); setHotkeyStatus(hotkey); setConnection('ready')
      }).catch(error => { if (!disposed) { setConnection('disconnected'); setNotice({ text: error.message, error: true }) } })
    const unsubscribe = bridge.onEvent(event => {
      if (event.type === 'history-changed') { removeAudio(); setRefresh(value => value + 1); return }
      if (event.type === 'level') { setInputLevel(event.level ?? 0); return }
      if (event.type === 'core-exit') { testStartPending.current = false; setTesting(false); setInputLevel(0); setHotkeyStatus({ installed: false, reserved: false, warning: event.message || '听写服务已断开' }); setConnection('disconnected'); setStatus({ state: 'idle' }); setNotice({ text: event.message ? `听写服务已断开：${event.message}` : '听写服务已断开，可尝试重新连接。', error: true }); return }
      if (event.type === 'hotkey-status') { setHotkeyStatus({ installed: Boolean(event.installed), reserved: Boolean(event.reserved), reserve_error: event.reserve_error, warning: event.warning }); return }
      if (event.type === 'recording') {
        const box = testInput.current
        receiverPending.current = box && document.activeElement === box ? { id: event.session_id || '', before: box.value, start: box.selectionStart, end: box.selectionEnd, at: Date.now(), expected: null } : null
        currentSession.current = event.session_id ?? null
        setTesting(testStartPending.current); testStartPending.current = false
        setInputLevel(0)
        setTranscript(''); setFallback(false); setEvents([event])
        setStatus({ state: 'recording', active: event.session_id })
        return
      }
      if (event.session_id && currentSession.current && event.session_id !== currentSession.current) return
      if (eventLabels[event.type]) setEvents(previous => [event, ...previous.filter(item => item.type !== 'preview' || event.type !== 'preview')].slice(0, 30))
      if (event.type === 'preview' || event.type === 'result') setTranscript(event.text || event.raw || '')
      const pendingReceiver = receiverPending.current
      if (event.type === 'result' && pendingReceiver && pendingReceiver.id === event.session_id) { pendingReceiver.expected = event.text || event.raw || ''; pendingReceiver.at = Date.now() }
      if (event.type === 'released') { setStatus({ state: 'processing', active: event.session_id }); setInputLevel(0) }
      if (event.type === 'organizing') setStatus({ state: 'organizing', active: event.session_id })
      if (event.type === 'fallback') setFallback(true)
      if (event.type === 'asr_fallback') setNotice({ text: '本地识别异常，已切换云端重试。', error: false })
      if (event.type === 'complete') {
        if (event.text) setTranscript(event.text)
        void call<CoreStatus>('status').then(s => setHistoryHealth(s.history_status)).catch(() => {})
        currentSession.current = null
        testStartPending.current = false
        setTesting(false); setInputLevel(0)
        setStatus({ state: 'idle', active: null }); setRefresh(value => value + 1)
        if (event.state === 'cancelled') { setTranscript(''); receiverPending.current = null }
        if (event.error && event.state !== 'cancelled') setNotice({ text: event.error, error: true })
      }
      if (event.type === 'error' || event.type === 'hotkey_warning') setNotice({ text: event.message || '听写服务发生错误。', error: true })
    })
    return () => { disposed = true; unsubscribe() }
  }, [reconnect])
  useEffect(() => { setDraft(cfg) }, [cfg])
  useEffect(() => {
    if (!notice || notice.error) return
    const timer = window.setTimeout(() => setNotice(null), 4000)
    return () => window.clearTimeout(timer)
  }, [notice])
  useEffect(() => () => { Object.values(audioUrls.current).forEach(URL.revokeObjectURL) }, [])
  useEffect(() => () => { window.clearTimeout(receiverTimer.current) }, [])
  useEffect(() => {
    let disposed = false
    setLoadError('')
    if (!connected || page === 'dictate' || page === 'trace') { setLoading(false); return }
    setLoading(true)
    const timer = window.setTimeout(async () => {
      try {
        if (page === 'history') { const rows = await call<Session[]>('history.list', { query, limit: 100 }); if (!disposed) setHistory(rows) }
        if (page === 'usage') { const result = await call<Usage>('usage'); if (!disposed) setUsage(result) }
        if (page === 'settings') { const result = await call<Device[]>('devices'); if (!disposed) setDevices(result) }
      } catch (error) { if (!disposed) setLoadError(error instanceof Error ? error.message : '加载失败，请重试。') }
      finally { if (!disposed) setLoading(false) }
    }, page === 'history' ? 250 : 0)
    return () => { disposed = true; window.clearTimeout(timer) }
  }, [page, connected, query, refresh])
  useEffect(() => { setVisibleCount(12) }, [query, filter, page])
  function navigate(next: Page) { setPage(next); window.requestAnimationFrame(() => { heading.current?.focus(); window.scrollTo({ top: 0 }) }) }
  function patchDraft(patch: Partial<Config>) { setDraft(value => value ? { ...value, ...patch } : value) }
  function observeTestInput(event: React.ChangeEvent<HTMLTextAreaElement>) {
    const value = event.target.value
    setTestText(value)
    const pending = receiverPending.current
    const native = event.nativeEvent as InputEvent
    if (!pending || pending.expected === null || !native.isTrusted || Date.now() - pending.at > 15000) return
    if (!['insertFromPaste', 'insertText', 'insertReplacementText'].includes(native.inputType)) return
    const prefix = pending.before.slice(0, pending.start), suffix = pending.before.slice(pending.end)
    if (!value.startsWith(prefix) || !value.endsWith(suffix) || value.length < prefix.length + suffix.length) return
    const inserted = value.slice(prefix.length, value.length - suffix.length)
    window.clearTimeout(receiverTimer.current)
    const inputType = native.inputType
    receiverTimer.current = window.setTimeout(() => {
      if (receiverPending.current !== pending) return
      // Unicode arrives as many input events. Only a matching complete sequence
      // or a single paste is attributable; unrelated textarea content stays local.
      if (inserted !== pending.expected && inputType !== 'insertFromPaste') return
      receiverPending.current = null
      void call('trace.receiver', { session_id: pending.id, text: inserted, input_type: inputType }).then(() => setRefresh(v => v + 1)).catch(() => {})
    }, 350)
  }
  function changeMode(mode: string) {
    if (!cfg) return
    if (!bridge) { setCfg({ ...cfg, mode }); return }
    void perform(async () => { await call('config.set', { mode }); setCfg(await call<Config>('config.get')) }, mode === 'quick' ? '远端校对已关闭：下一次听写直接投递识别原文。' : '远端校对已开启：下一次听写会等待云端处理，可能产生费用。')
  }
  function startTest() {
    testInput.current?.focus()
    testStartPending.current = true
    void perform(async () => {
      try { await call('start') }
      catch (error) { testStartPending.current = false; throw error }
    })
  }
  function stopTest() {
    testInput.current?.focus()
    void perform(async () => { await call('stop') })
  }
  function removeAudio(id?: string) {
    const ids = id ? [id] : Object.keys(audioUrls.current)
    ids.forEach(key => { if (audioUrls.current[key]) URL.revokeObjectURL(audioUrls.current[key]); delete audioUrls.current[key] })
    setAudio({ ...audioUrls.current })
  }
  function requestDelete(item?: Session) {
    setConfirmation({ title: item ? '删除这条记录？' : '清空全部历史？', detail: '将同时删除对应的调用记录和保留录音。删除前会创建本地备份，备份包含正文和待删录音，需另行管理。', action: item ? '确认删除' : '清空历史', danger: true,
      run: async () => { await call('history.delete', item ? { session_id: item.id, confirmed: true } : { all: true, confirmed: true }); removeAudio(item?.id); setHistory(rows => item ? rows.filter(row => row.id !== item.id) : []); setRefresh(value => value + 1) } })
  }
  const matchingHistory = history.filter(item => filter === 'all' || (filter === 'delivered' ? item.state === 'delivered' : item.state !== 'delivered'))
  const latestComplete = events.find(event => event.type === 'complete')
  const connectionLabel = connection === 'preview' ? 'Web 界面预览' : connection === 'loading' ? '正在连接' : connection === 'disconnected' ? '服务未连接' : recording ? '正在聆听' : processing ? '正在处理' : '服务已连接'

  return <div className="app">
    <a className="skip-link" href="#main-content">跳到主要内容</a>
    <aside className="sidebar">
       <a className="brand" href="#" onClick={event => { event.preventDefault(); navigate('dictate') }} aria-label="SpeakMore 首页"><span className="brand-icon"><AudioLines size={25} /></span><span><strong>SpeakMore<span className="brand-period">.</span></strong><small>Windows 语音输入</small></span></a>
      <span className="nav-label">工作空间</span>
       <nav aria-label="主导航">{navigation.map(({ id, icon: Icon, label }) => <button key={id} className={page === id ? 'nav-item selected' : 'nav-item'} aria-current={page === id ? 'page' : undefined} disabled={testing && !!status.active} onClick={() => navigate(id)}><Icon size={19} /><span>{label}</span>{page === id && <ChevronRight className="nav-chevron" size={15} />}</button>)}</nav>
       <div className="sidebar-bottom"><div className="shortcut-card"><Keyboard size={20} /><strong>全局快捷键</strong><p>{!bridge ? '此处仅显示示例；Web 预览不监听全局快捷键。' : spaceHold ? `长按空格 ${cfg?.hotkey_hold_ms ?? 400} 毫秒开始说话，松开投递；短按输入空格。` : cfg?.trigger === 'toggle' ? '按一次开始，再按一次结束。' : '在目标输入框按住说话，松开投递。'}</p><div className="keycaps">{keys.map(value => <kbd key={value}>{value}</kbd>)}</div></div>
        <div className="service-status"><span className={`status-dot ${connected ? 'online' : ''}`} /><span>{connectionLabel}</span><span className="version">v{version} 正式版</span></div>
        <div className={`service-status hotkey-status ${hotkeyStatus?.reserved || (spaceHold && hotkeyStatus?.installed) ? 'online' : hotkeyStatus?.installed ? 'degraded' : ''}`} title={hotkeyStatus?.warning || (spaceHold ? '长按空格由键盘钩子处理，短按补回普通空格键。' : hotkeyStatus?.reserved ? '快捷键已向 Windows 系统预留。' : '管理员终端与普通权限应用之间可能无法互相注入输入；用 python sm.py hotkey check --pid <核心PID> --pid <目标PID> --json 诊断。')}><span className={`status-dot ${hotkeyStatus?.reserved || (spaceHold && hotkeyStatus?.installed) ? 'online' : hotkeyStatus?.installed ? 'degraded' : ''}`} /><span>{!bridge ? 'Web 预览不监听全局键' : !hotkeyStatus ? '快捷键状态检查中' : spaceHold && hotkeyStatus.installed ? '长按空格已就绪' : hotkeyStatus.reserved ? '全局快捷键已预留' : hotkeyStatus.installed ? '全局监听降级运行' : '全局快捷键未就绪'}</span></div>
        {bridge && <div className="window-actions"><button onClick={() => bridge.minimize()}><Minus size={15} />收起到托盘</button><button onClick={() => setConfirmation({ title: '完全退出 SpeakMore？', detail: '热键、麦克风和自动恢复将停止，直到手动打开 SpeakMore。关闭窗口可保留后台服务。', action: '完全退出', run: async () => bridge.quit() })}>完全退出</button></div>}
      </div>
    </aside>
    <main id="main-content" tabIndex={-1}>
       <header className="page-header"><div><div className="eyebrow">SpeakMore</div><h1 ref={heading} tabIndex={-1}>{currentPage.label}</h1><p>{currentPage.subtitle}</p></div><span className="environment-badge">{bridge ? <Monitor size={15} /> : <Info size={15} />}{bridge ? 'Windows 桌面端' : 'Web 预览'}</span></header>
      {!bridge && <div className="preview-banner"><Monitor size={18} /><p><strong>你正在浏览 Web 预览</strong><span>与桌面端共用界面；录音、系统快捷键和本地数据仅在桌面端可用。</span></p><span className="badge">不采集音频</span></div>}
       {connection === 'disconnected' && <div className="notice error" role="alert"><Info size={18} /><span>听写服务未连接，快捷键暂不可用。</span><button disabled={busy} onClick={() => void perform(async () => { await bridge?.restart(); setReconnect(value => value + 1) })}>重新连接</button></div>}
      {historyHealth && historyHealth.state !== 'ok' && <div className="notice error" role="alert"><Info size={18} /><span>历史数据库不可用，旧记录无法正常读取。新记录将尝试应急保全，请备份并恢复。{historyHealth.path}</span></div>}
      {notice && <div className={`notice ${notice.error ? 'error' : 'success'}`} role={notice.error ? 'alert' : 'status'}>{notice.error ? <Info size={18} /> : <Check size={18} />}<span>{notice.text}</span><button className="icon-button" aria-label="关闭提示" onClick={() => setNotice(null)}><X size={16} /></button></div>}

      {page === 'dictate' && <section className="dictation-page">
        <div className="remote-polish-card"><div className="remote-polish-info">{cfg?.mode === 'organize' ? <Sparkles size={19} /> : <Zap size={19} />}<div><label htmlFor="remote-polish">远端大模型校对</label><p>{cfg?.mode === 'organize' ? '识别后等待云端校对；可能产生费用，也可能误改。' : '低延迟优先：直接采用识别原文，跳过远端文字校对。'}</p></div></div><div className="remote-polish-control"><span className="badge">{cfg?.mode === 'organize' ? '已开启' : cfg ? '已关闭' : '读取中'}</span><input id="remote-polish" className="switch" role="switch" type="checkbox" aria-label="远端大模型校对" checked={cfg?.mode === 'organize'} disabled={!cfg || busy || !!status.active || (!!bridge && !ready)} onChange={e => changeMode(e.target.checked ? 'organize' : 'quick')} /></div></div>
        <div className={`recording-card ${recording ? 'is-recording' : ''}`}>
          <div className="recording-card-top"><span className="badge"><span className={`status-dot ${connected ? 'online' : ''}`} />{connection === 'loading' ? '连接中' : recording ? '录音中' : processing ? '处理中' : connected ? '准备就绪' : bridge ? '未连接' : '界面预览'}</span><span className="muted">{cfg?.engine === 'local' ? (cfg.local_refine ? '本地流式 · 双模型复核' : '本地流式 · 边说边出字') : cfg?.engine === 'local-http' ? (cfg.local_cloud_fallback ? '本地优先 · 可回退云端' : '本地识别') : '语音转文字'}</span></div>
          <div className="recording-center"><div className="mic-orbit"><div className="mic-disc">{processing ? <LoaderCircle size={31} className="spin" /> : <Mic size={31} strokeWidth={1.7} />}</div></div>
            <h2>{recording ? '正在聆听' : processing ? (status.state === 'organizing' ? (cfg?.polish_model === 'qwen3.7-flash-2026-07-15' ? '正在校对文字' : '正在整理文字') : '正在识别') : '准备听写'}</h2>
            <p>{recording ? (cfg?.stream_model === 'qwen-audio-3.1-asr-flash-message' ? '本机实时草稿按 VAD 句末固化；松开后由百炼 message 对完整录音定稿。' : hasLivePreview ? '识别内容会实时显示在下方。' : '结束录音后开始识别。') : processing ? '完成后只投递一次。' : '跨应用输入请在目标输入框使用全局快捷键。'}</p>
            <div className="waveform" role="meter" aria-label="麦克风输入电平" aria-valuemin={0} aria-valuemax={100} aria-valuenow={recording ? Math.min(100, Math.round(inputLevel * 1000)) : 0}>{[8, 13, 21, 15, 30, 41, 24, 35, 31, 20, 27, 17, 10].map((height, index) => <i key={index} style={{ height: `${4 + (recording ? Math.min(1, inputLevel * 18) : 0) * height}px` }} />)}</div>
            <div className="recording-actions">{recording ? testing ? <button className="stop-button" disabled={busy} onClick={stopTest}><Square size={16} fill="currentColor" />结束试录</button> : <span className="muted">在原输入框松开快捷键即可投递</span> : <button className="primary record-button" disabled={!ready || busy || processing || !!status.active || (cfg?.engine !== 'local' && cfg?.engine !== 'local-http' && !keyInfo.available)} onClick={startTest}>{busy || processing ? <LoaderCircle className="spin" size={18} /> : <Mic size={18} />}{processing ? '处理中…' : '在此试录'}</button>}
              {status.active && <button disabled={busy} onClick={() => void perform(async () => { await call('cancel') })}>取消</button>}</div>
            <div className="recording-shortcut">{bridge ? <><span>跨应用输入：</span><div className="keycaps">{keys.map(value => <kbd key={value}>{value}</kbd>)}</div><span>{cfg?.trigger === 'toggle' ? '按一次开始，再按一次结束' : '按住说话，松开投递'}</span></> : <span>听写需要 Windows 桌面端</span>}</div>
            {ready && cfg?.engine !== 'local' && cfg?.engine !== 'local-http' && !keyInfo.available && <button className="text-button" onClick={() => navigate('settings')}>请先在设置中配置 API Key <ArrowRight size={15} /></button>}
          </div>
          <div className="recording-card-footer"><span><ShieldCheck size={15} />取消不会投递</span><span><Keyboard size={15} />Esc 随时取消</span><span><FileAudio size={15} />{cfg?.retain_failed_audio ? '仅保留失败录音' : '默认不保存录音'}</span></div>
        </div>
        <div className="transcript-card"><div className="card-heading"><div><FileText size={18} /><h2>{cfg?.engine === 'stream' && cfg.stream_model === 'qwen-audio-3.1-asr-flash-message' ? '实时草稿 / 最终稿' : hasLivePreview ? '实时预览' : '识别结果'}</h2>{recording && hasLivePreview && <span className="badge">实时</span>}</div><button className="text-button" disabled={!transcript || busy} onClick={() => void perform(() => navigator.clipboard.writeText(transcript), '文字已复制')}><Copy size={15} />复制文字</button></div>
          <div className={`transcript-content ${transcript ? 'has-text' : ''}`} role="status" aria-live="polite" aria-atomic="true">{transcript || <><span className="text-cursor" aria-hidden="true" /><span>{hasLivePreview ? '你的表达，会在这里变成文字。' : '结束录音后，识别结果会显示在这里。'}</span></>}</div>
          <div className="transcript-footer"><span>{fallback ? '整理未完成，已保留原文' : latestComplete ? stateLabels[latestComplete.state || ''] || '会话已结束' : '文字先预览，结束后一次投递'}</span><span>{formatNumber(Array.from(transcript).length)} 字符</span></div>
        </div>
        {bridge && <div className="test-area"><div className="card-heading"><div><Keyboard size={18} /><h2>窗口内试录</h2></div><button className="icon-button" type="button" aria-label="清空试录区" title="清空试录区" disabled={!testText || recording || processing} onClick={() => setTestText('')}><Trash2 size={16} /></button></div><textarea ref={testInput} aria-label="窗口内试录区" placeholder="点击“在此试录”，结束后文字会投递到这里。" value={testText} onChange={observeTestInput} rows={3} /></div>}
        <div className="detail-grid"><div className="tip-card"><span className="tip-icon"><Headphones size={20} /></span><div><h3>投递保护</h3><p>输入位置变化时保留识别文字，可从预览或历史复制。</p></div></div><button className="engine-card" disabled={testing && !!status.active} onClick={() => navigate('settings')}><span className="tip-icon"><Settings size={19} /></span><span><small>{bridge ? '当前识别方案' : '预览识别方案'}</small><strong>{model}</strong></span><ChevronRight size={17} /></button></div>
        <details className="timeline"><summary><Activity size={15} />本次会话动态 <span>{events.length ? `${events.length} 个事件` : '等待开始'}</span></summary><div>{events.length ? events.slice(0, 8).map((event, index) => <p key={index}><span className="status-dot" />{eventLabels[event.type] || event.type}{event.state && <small>{stateLabels[event.state] || event.state}</small>}</p>) : <p className="muted">开始听写后，可在这里查看录音、识别与投递状态。</p>}</div></details>
      </section>}

      {page === 'trace' && <TracePanel request={call} ready={connected} refresh={refresh} />}
      {page === 'history' && <section className="content-section">
        <div className="section-toolbar"><div><h2>最近会话</h2><p className="muted">{cfg?.history_enabled === false ? '历史保存已关闭，仅显示本次运行记录' : `默认保留 ${cfg?.history_days ?? 30} 天`} · 最多显示最近 100 条搜索结果</p></div><button className="danger-text" disabled={!ready || !history.length || busy} onClick={() => requestDelete()}><Trash2 size={16} />清空历史</button></div>
        <div className="history-toolbar"><div className="search-field"><Search size={18} /><input aria-label="搜索历史记录" placeholder="搜索识别文字、逐字稿或错误…" value={query} onChange={event => setQuery(event.target.value)} />{query && <button className="icon-button" aria-label="清除搜索" onClick={() => setQuery('')}><X size={16} /></button>}</div><select aria-label="按投递状态筛选" value={filter} onChange={event => setFilter(event.target.value)}><option value="all">全部状态</option><option value="delivered">已投递</option><option value="other">其他状态</option></select><button className="icon-button" aria-label="刷新历史" disabled={!ready || loading} onClick={() => setRefresh(value => value + 1)}><RefreshCw size={17} /></button></div>
        {loading ? <div className="loading-state" role="status"><LoaderCircle className="spin" size={20} />正在加载历史记录…</div> : loadError ? <div className="notice error" role="alert"><Info size={18} /><span>{loadError}</span><button onClick={() => setRefresh(value => value + 1)}>重试</button></div> : !matchingHistory.length ? <div className="surface"><EmptyState icon={query ? Search : Clock3} title={!bridge ? '历史记录留在你的设备上' : query || filter !== 'all' ? '没有找到匹配的记录' : historyHealth && historyHealth.state !== 'ok' ? '历史库暂不可用' : '还没有听写记录'} description={!bridge ? 'Web 预览不会读取本机历史。请在桌面端查看、搜索和管理记录。' : query || filter !== 'all' ? '试试其他关键词，或清除筛选条件。' : historyHealth && historyHealth.state !== 'ok' ? '旧记录并非正常空列表；请先备份并恢复历史数据库。' : '完成一次听写后，识别结果就会出现在这里。'}>{(query || filter !== 'all') ? <button onClick={() => { setQuery(''); setFilter('all') }}>清除筛选</button> : <button onClick={() => navigate('dictate')}>返回听写 <ArrowRight size={15} /></button>}</EmptyState></div> : <>
          <div className="history-list">{matchingHistory.slice(0, visibleCount).map(item => <article className="history-card" key={item.id}><div className="history-meta"><time dateTime={new Date(item.created * 1000).toISOString()}>{new Date(item.created * 1000).toLocaleString('zh-CN')}</time><span className={`badge ${item.state === 'delivered' ? 'positive' : ''}`}>{stateLabels[item.state] || item.state}</span><span>{item.mode === 'organize' ? '整理输入' : '快速听写'}</span></div><p className="history-text">{item.text || item.raw || item.error || '未识别到文字'}</p>{item.raw && item.raw !== item.text && <details className="raw-transcript"><summary>查看逐字稿</summary><p>{item.raw}</p></details>}{audio[item.id] && <audio controls src={audio[item.id]} aria-label="保留的失败录音" />}
            <div className="history-actions"><button className="text-button" disabled={busy || !(item.text || item.raw)} onClick={() => void perform(() => navigator.clipboard.writeText(item.text || item.raw || ''), '文字已复制')}><Copy size={15} />复制文字</button>{item.raw && <><button className="text-button" disabled={busy} onClick={() => void perform(() => navigator.clipboard.writeText(item.raw!), '逐字稿已复制')}>复制逐字稿</button><button className="text-button" disabled={busy} onClick={() => setConfirmation({ title: '重新整理这段文字？', detail: '逐字稿将发送至云端文本模型，可能产生费用；更新历史成品，不会重新投递到输入框。', action: '确认整理', run: async () => { await call('history.organize', { session_id: item.id, confirmed: true }); setRefresh(value => value + 1) } })}><Sparkles size={15} />重新整理</button></>}{item.audio_retained && !audio[item.id] && <button className="text-button" disabled={busy} onClick={() => void perform(async () => { const result = await call<{ audio: string } | null>('history.audio', { session_id: item.id }); if (!result?.audio) throw new Error('这段录音已不存在或已过保留期限。'); const url = URL.createObjectURL(new Blob([Uint8Array.from(atob(result.audio), char => char.charCodeAt(0))], { type: 'audio/wav' })); audioUrls.current[item.id] = url; setAudio({ ...audioUrls.current }) })}><FileAudio size={15} />恢复录音</button>}<button className="icon-button danger-text" aria-label="删除这条会话" disabled={busy} onClick={() => requestDelete(item)}><Trash2 size={15} /></button></div>
          </article>)}</div>{matchingHistory.length > visibleCount && <button className="load-more" onClick={() => setVisibleCount(value => value + 12)}>加载更多（剩余 {matchingHistory.length - visibleCount} 条）</button>}
        </>}
      </section>}

      {page === 'settings' && <section className="content-section settings-page">
        {!draft ? <div className="loading-state" role="status">{connection === 'disconnected' ? '连接服务后可查看设置。' : '正在读取设置…'}</div> : <>
          <div className="settings-intro"><ShieldCheck size={18} /><p>{bridge ? '修改后点击「保存设置」生效。凭证单独保存。' : '以下为界面示例配置，可切换查看；不会保存或修改桌面端设置。'}</p></div>
          <section className="settings-group"><div className="group-heading"><ShieldCheck size={19} /><h2>凭证与连接</h2><span className="badge">{!bridge ? '桌面端专属' : keyInfo.available ? '已配置凭证' : '待配置'}</span></div><Field id="api-key" title="百炼 API Key" hint={keyInfo.available ? keyInfo.source?.startsWith('env:') ? `凭证来自环境变量 ${keyInfo.source.slice(4)}` : '凭证已由当前 Windows 用户加密保存' : '云端识别需要凭证；本地服务使用单独的密钥文件。'}><div className="key-input"><input id="api-key" aria-describedby="api-key-hint" type="password" autoComplete="off" value={key} disabled={!ready || busy} onChange={event => setKey(event.target.value)} placeholder="输入 API Key" /><button disabled={!ready || busy || !key.trim()} onClick={() => void perform(async () => { await call('key.set', { value: key.trim() }); setKey(''); setKeyInfo({ available: true, source: 'store' }) }, '凭证已加密保存')}>保存凭证</button></div>{!keyInfo.available && bridge && <button className="text-button" disabled={!ready || busy} onClick={() => void perform(async () => { await call('key.import_legacy'); setKeyInfo(await call('key.available')) }, '已导入旧凭证')}>导入旧凭证</button>}</Field></section>
          <form onSubmit={event => { event.preventDefault(); if (!ready || !cfg) return; const patch = Object.fromEntries(Object.entries(draft).filter(([name, value]) => JSON.stringify(value) !== JSON.stringify(cfg[name as keyof Config]))); void perform(async () => { await call('config.set', patch); setCfg(await call<Config>('config.get')) }, '设置已保存') }}>
            <div className="settings-save"><span>{bridge ? '修改仅在保存后生效' : '预览配置不会保存到本机'}</span><button type="button" disabled={busy} onClick={() => setDraft(cfg)}>还原修改</button><button type="submit" className="primary" disabled={!ready || busy || JSON.stringify(draft) === JSON.stringify(cfg)}>{busy ? <LoaderCircle size={16} className="spin" /> : <Check size={16} />}保存设置</button></div>
            <fieldset disabled={busy || (!!bridge && !ready)} className="settings-group"><legend>识别与输入</legend>
              <Field id="remote-polish-setting" title="远端大模型校对" hint="关闭后跳过文字校对等待，直接投递识别原文；开启后使用已配置的大模型。语音识别是否上云由识别方案与自动回退另行决定。"><input id="remote-polish-setting" className="switch" role="switch" type="checkbox" checked={draft.mode === 'organize'} disabled={!!status.active} onChange={e => patchDraft({ mode: e.target.checked ? 'organize' : 'quick' })} /></Field>
              <Field id="numeric-guard" title="校对数字保护" hint="默认允许 100种 / 一百种 等价表达；数值、顺序变化仍回退。仅记录模式不会拦截数字变化，风险较高。"><select id="numeric-guard" value={draft.numeric_guard ?? 'equivalent'} onChange={e => patchDraft({ numeric_guard: e.target.value as Config['numeric_guard'] })}><option value="equivalent">数值等价（推荐）</option><option value="warn">仅记录数字变化</option><option value="strict">数字字面一致</option></select></Field>
              <Field id="microphone" title="麦克风" hint={loadError || '每次会话重新解析设备；选择系统默认可跟随系统切换。'}><select id="microphone" aria-describedby="microphone-hint" value={draft.input_device == null ? '' : JSON.stringify(draft.input_device)} onChange={event => patchDraft({ input_device: event.target.value ? JSON.parse(event.target.value) : null })}><option value="">系统默认麦克风</option>{draft.input_device != null && !devices.some(device => JSON.stringify(device.id) === JSON.stringify(draft.input_device)) && <option value={JSON.stringify(draft.input_device)}>当前已选设备（未在列表中）</option>}{devices.map(device => <option key={device.index} value={JSON.stringify(device.id)}>{device.name} · {device.hostapi}</option>)}</select>{loadError && <button type="button" className="text-button" onClick={() => setRefresh(value => value + 1)}>重新获取设备</button>}</Field>
              <Field id="recognition" title="识别方案" hint={`${draft.engine === 'local' ? (draft.local_cloud_fallback ? '本机流式识别；失败或明显异常时上传音频到云端重试。' : '本机流式识别；音频不出本机。') : draft.engine === 'local-http' ? (draft.local_cloud_fallback ? '本机整段识别：失败时上传音频到云端重试。' : '本机整段识别：音频不出本机。') : '音频上传至云端识别。'}`}><select id="recognition" aria-describedby="recognition-hint" value={scheme(draft)} onChange={event => { const value = event.target.value; patchDraft(value === 'local-stream' ? { engine: 'local' } : value === 'local-http' ? { engine: 'local-http' } : value === 'paraformer-8k' ? { engine: 'stream', stream_model: 'paraformer-realtime-8k-v2' } : value === 'paraformer-v2' ? { engine: 'stream', stream_model: 'paraformer-realtime-v2' } : value === 'fast' ? { engine: 'stream', stream_model: 'fun-asr-realtime' } : value === 'economy' ? { engine: 'stream', stream_model: 'qwen-audio-3.1-asr-flash-streaming' } : value === 'batch' ? { engine: 'sync', sync_model: 'qwen-audio-3.1-asr-flash-filetrans' } : value === 'qwen-message' ? { engine: 'stream', stream_model: 'qwen-audio-3.1-asr-flash-message' } : { engine: 'sync', sync_model: 'qwen-audio-3.1-asr-flash' }) }}><option value="local-stream">本地流式 · SenseVoice</option><option value="local-http">本地整段 · Qwen3-ASR</option><option value="paraformer-8k">电话语音 · Paraformer 8k</option><option value="paraformer-v2">通用实时 · Paraformer v2</option><option value="fast">速度优先 · Fun-ASR</option><option value="economy">省费流式 · 千问 3.1</option><option value="qwen-message">整段精修 · 千问 3.1 message</option><option value="sync">省费整段 · 千问 3.1</option><option value="batch">异步转写 · 千问 3.1</option></select></Field>
              {(draft.engine === 'local' || draft.engine === 'local-http') && <Field id="local-cloud-fallback" title="自动云端回退" hint="本地不可用、超时或结果明显异常时上传同一段音频重试；普通错字无法自动判断。"><input className="switch" id="local-cloud-fallback" aria-describedby="local-cloud-fallback-hint" type="checkbox" role="switch" checked={Boolean(draft.local_cloud_fallback)} onChange={event => patchDraft({ local_cloud_fallback: event.target.checked })} /></Field>}
              {draft.engine === 'local' && <>
                <Field id="local-language" title="识别语言" hint="中文场景优先选中文，减少误判为日语等语言。"><select id="local-language" aria-describedby="local-language-hint" value={draft.language} onChange={event => patchDraft({ language: event.target.value })}><option value="zh">中文</option><option value="en">英语</option><option value="yue">粤语</option><option value="ja">日语</option><option value="ko">韩语</option><option value="auto">自动检测</option></select></Field>
                <Field id="local-refine" title="本地精度复核（试验）" hint="使用本机千问重新识别较长片段，可能修正错字，也可能改错；增加 CPU、内存占用与定稿等待，失败时保留初稿。"><input className="switch" id="local-refine" aria-describedby="local-refine-hint" type="checkbox" role="switch" checked={Boolean(draft.local_refine)} onChange={event => patchDraft({ local_refine: event.target.checked })} /></Field>
                {draft.local_refine && <Field id="local-refine-dir" title="复核模型目录" hint="本机 Qwen3-ASR 0.6B int8 模型目录。"><input id="local-refine-dir" aria-describedby="local-refine-dir-hint" required value={draft.local_refine_model_dir ?? ''} onChange={event => patchDraft({ local_refine_model_dir: event.target.value })} /></Field>}
              </>}
              <Field id="trigger" title="触发方式" hint={draft.hotkey.vk === 32 && !draft.hotkey.ctrl && !draft.hotkey.alt && !draft.hotkey.shift ? `长按空格 ${draft.hotkey_hold_ms ?? 400} 毫秒后开始，松开投递；短按输入空格。` : draft.trigger === 'toggle' ? '按一下开始录音，再按一下结束并投递。' : '按住快捷键说话，松开后一次投递。'}><select id="trigger" aria-describedby="trigger-hint" value={draft.trigger} onChange={event => patchDraft({ trigger: event.target.value })}><option value="hold">按住说话</option><option value="toggle" disabled={draft.hotkey.vk === 32 && !draft.hotkey.ctrl && !draft.hotkey.alt && !draft.hotkey.shift}>按键切换</option></select></Field>
              <Field id="max-seconds" title="最长录音" hint="达到时限后自动结束录音，最多 120 秒。"><div className="input-unit"><input id="max-seconds" aria-describedby="max-seconds-hint" type="number" required min="1" max="120" value={Number.isNaN(draft.max_seconds) ? '' : draft.max_seconds} onChange={event => patchDraft({ max_seconds: event.target.value === '' ? NaN : Number(event.target.value) })} /><span>秒</span></div></Field>
              <Field id="context" title="术语提示" hint={draft.engine === 'local' ? '当前本机流式模型不使用此提示；切换其他方案时可用。' : '填写常用人名、产品名或专业术语，最多 400 字；不保证识别正确。'}><textarea id="context" aria-describedby="context-hint" maxLength={400} rows={3} value={draft.asr_context} onChange={event => patchDraft({ asr_context: event.target.value })} placeholder="例如：团队名称、产品术语、常用专名" /><span className="field-counter">{draft.asr_context.length} / 400</span></Field>
              <details className="advanced-settings" open={draft.engine === 'local' || draft.engine === 'local-http' || undefined}><summary>模型与本地服务 <span>高级设置</span></summary><Field id="model" title="当前模型" hint={draft.engine === 'stream' ? '支持流式预览的识别模型。' : draft.engine === 'local' ? '本机流式识别模型标识。' : draft.engine === 'local-http' ? '必须与本机服务加载的模型一致。' : '松手后进行云端整段识别。'}><input id="model" aria-describedby="model-hint" required maxLength={150} value={draft.engine === 'stream' ? draft.stream_model : draft.engine === 'local' ? (draft.local_stream_model ?? '') : draft.engine === 'local-http' ? draft.local_model : draft.sync_model} onChange={event => patchDraft(draft.engine === 'stream' ? { stream_model: event.target.value } : draft.engine === 'local' ? { local_stream_model: event.target.value } : draft.engine === 'local-http' ? { local_model: event.target.value } : { sync_model: event.target.value })} /></Field>{draft.engine === 'local' && <><Field id="local-model-dir" title="流式模型目录" hint="sherpa-onnx SenseVoice 模型目录，含 model.int8.onnx 与 tokens.txt。"><input id="local-model-dir" aria-describedby="local-model-dir-hint" required value={draft.local_model_dir ?? ''} onChange={event => patchDraft({ local_model_dir: event.target.value })} /></Field><Field id="local-vad-model" title="VAD 模型文件" hint="silero VAD 模型路径，用于切分语音片段。"><input id="local-vad-model" aria-describedby="local-vad-model-hint" required value={draft.local_vad_model ?? ''} onChange={event => patchDraft({ local_vad_model: event.target.value })} /></Field></>}{draft.engine === 'local-http' && <><Field id="local-url" title="本地服务地址" hint="只允许本机 HTTP /v1/chat/completions 端点。"><input id="local-url" aria-describedby="local-url-hint" type="url" required value={draft.local_asr_url} onChange={event => patchDraft({ local_asr_url: event.target.value })} /></Field><Field id="local-key-file" title="本地密钥文件" hint="填写绝对路径；只读取文件，不在此保存密钥正文。"><input id="local-key-file" aria-describedby="local-key-file-hint" required value={draft.local_api_key_file} onChange={event => patchDraft({ local_api_key_file: event.target.value })} placeholder="本地密钥文件的绝对路径" /></Field></>}</details>
            </fieldset>
            <fieldset disabled={busy || (!!bridge && !ready)} className="settings-group"><legend>隐私与行为</legend>{[
              ['auto_focus_input', '自动定位输入框', '仅在目标可唯一确定时自动聚焦；无法确定时保留文字。'],
              ['history_enabled', '保存历史记录', '关闭后正文仅保留在本次运行，不会自动清空已有历史。'],
              ['retain_failed_audio', '保留失败录音', `仅失败会话保留，最长 ${draft.failed_audio_days} 天。默认不保存录音。`],
              ['autostart', '开机自动启动', '登录后在托盘运行。完全退出后，需手动打开才能恢复。'],
            ].map(([name, title, hint]) => <Field key={name} id={name} title={title} hint={hint}><input className="switch" id={name} aria-describedby={`${name}-hint`} type="checkbox" role="switch" checked={Boolean(draft[name as keyof Config])} onChange={event => patchDraft({ [name]: event.target.checked })} /></Field>)}</fieldset>
          </form>
        </>}
      </section>}

      {page === 'usage' && <section className="content-section">
        <div className="section-toolbar"><div><h2>使用概览</h2><p className="muted">本机已保留的调用记录</p></div><button disabled={!ready || loading} onClick={() => setRefresh(value => value + 1)}><RefreshCw size={16} />刷新</button></div>
        <div className="usage-grid">{[
          { label: '模型请求', value: usage ? formatNumber(usage.calls) : '—', unit: '次调用', icon: Activity },
          { label: '已知费用估算', value: usage?.estimated_cny != null ? `¥ ${formatCost(usage.estimated_cny)}` : '—', unit: usage?.unknown_costs ? `${usage.unknown_costs} 次费用未知，未计入` : '人民币 · 不等于账单', icon: Wallet },
          { label: '未知用量', value: usage ? formatNumber(usage.unknown_usage) : '—', unit: '服务端未返回用量的调用', icon: Info },
        ].map(({ label, value, unit, icon: Icon }) => <div className="stat-card" key={label}><div><span>{label}</span><Icon size={18} /></div><strong>{value}</strong><small>{unit}</small></div>)}</div>
        <div className="billing-note"><Info size={16} /><p>{usage?.billing_note || '仅展示有来源的费用估算。未知用量或价格不按零计算，实际费用以服务商账单为准。'}</p></div>
        <section className="surface message-usage-panel" aria-labelledby="message-usage-title">
          <div className="card-heading"><div><h2 id="message-usage-title">Qwen Message 用量</h2><span className="badge">最近 {usage?.rows.length ?? 0} 条本地记录</span></div></div>
          {!bridge ? <p className="message-usage-note">真实用量仅在 SpeakMore 桌面端读取；此 Web 预览未连接本地记录。</p> : loading ? <div className="loading-state compact" role="status">正在汇总…</div> : loadError ? <p className="message-usage-note" role="alert">本地用量读取失败：{loadError}</p> : <>
            <div className="message-usage-metrics">
              <div><span>识别调用</span><strong>{formatNumber(messageRows.length)}</strong></div>
              <div><span>输入 Token</span><strong>{formatNumber(messageTokens('input_tokens'))}</strong></div>
              <div><span>输出 Token</span><strong>{formatNumber(messageTokens('output_tokens'))}</strong></div>
              <div><span>已知费用估算</span><strong>¥ {formatCost(messageKnownCost)}</strong></div>
            </div>
            <p className="message-usage-note">{messageUnknownUsage ? `${messageUnknownUsage} 次调用没有 usage 回执；` : ''}用量来自服务端整次请求回执，热词 Token 未单独返回，不能从中拆分；只汇总本地保留的最近 500 条调用。</p>
          </>}
        </section>
        <div className="surface usage-records"><div className="card-heading"><div><h2>调用明细</h2><span className="badge">最近 {usage?.rows.length ?? 0} 条 · 最新在前</span></div></div>{loading ? <div className="loading-state" role="status"><LoaderCircle className="spin" size={20} />正在加载用量…</div> : loadError ? <div className="notice error" role="alert"><span>{loadError}</span><button onClick={() => setRefresh(value => value + 1)}>重试</button></div> : !usage?.rows.length ? <EmptyState icon={Activity} title={bridge ? '还没有调用记录' : '真实用量，在桌面端查看'} description={bridge ? '完成识别或文字整理后，这里会显示模型、耗时和用量。' : 'Web 预览未连接本地数据库，不展示模拟费用或使用数据。'} /> : <div className="usage-table-wrap"><table><thead><tr><th>时间</th><th>模型 / 类型</th><th>状态</th><th>耗时</th><th>费用估算</th><th>用量</th></tr></thead><tbody>{recentUsageRows.slice(0, visibleCount).map(row => <tr key={row.id}><td>{row.created != null ? <time dateTime={new Date(row.created * 1000).toISOString()}>{new Date(row.created * 1000).toLocaleString('zh-CN')}</time> : '—'}</td><td><strong>{row.model}</strong><small>{row.kind === 'organize' ? '文字整理' : row.kind === 'asr' ? '语音识别' : row.kind}</small></td><td><span className="badge">{row.status === 'ok' || row.status === 'success' || row.status === 'complete' ? '成功' : row.status === 'failed' || row.status === 'error' ? '失败' : row.status}</span></td><td>{row.release_to_done_ms != null ? <>{Math.round(row.release_to_done_ms)} ms<small>松手 → 结果</small></> : row.elapsed_ms != null ? <>{Math.round(row.elapsed_ms)} ms<small>会话耗时</small></> : '—'}</td><td>{row.estimate_cny != null ? `¥ ${formatCost(row.estimate_cny)}` : '未知'}</td><td>{row.usage ? <details><summary>查看用量</summary><pre>{JSON.stringify(row.usage, null, 2)}</pre></details> : <span className="muted">未返回</span>}</td></tr>)}</tbody></table></div>}{usage && usage.rows.length > visibleCount && <button className="load-more" onClick={() => setVisibleCount(value => value + 12)}>加载更多调用</button>}</div>
      </section>}
       <footer className="page-footer"><span><AudioLines size={14} />SpeakMore</span><span>{connectionLabel}</span></footer>
    </main>
    <ConfirmDialog value={confirmation} busy={busy} onClose={() => setConfirmation(null)} onConfirm={() => { if (confirmation) void perform(async () => { try { await confirmation.run() } finally { setConfirmation(null) } }) }} />
  </div>
}

createRoot(document.getElementById('root')!).render(<App />)
