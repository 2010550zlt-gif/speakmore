import { useEffect, useMemo, useRef, useState } from 'react'
import { RefreshCw, Search, ShieldCheck, FileText } from 'lucide-react'

type Data = Record<string, any>
type Request = <T>(action: string, args?: unknown) => Promise<T>
const PAGE_SIZE = 24
const ms = (v: unknown) => typeof v === 'number' ? `${v.toLocaleString('zh-CN', { maximumFractionDigits: 1 })} ms` : '未记录'
const time = (v?: number) => v ? new Date(v * 1000).toLocaleString('zh-CN', { hour12: false }) : '时间未记录'
const outcomes: Record<string, string> = { accepted: '采用校对', unchanged: '文字不变', fallback: '回退原文', not_run: '未校对', skipped: '远端校对已关闭', no_speech: '未识别人声' }
const names: Record<string, string> = { output_present: '非空输出', structure: '输出结构', labels: '新增标签', recipients: '收件人', numbers: '数字', protected_terms: '保护术语' }
const policies: Record<string, string> = { equivalent: '数值等价', warn: '仅记录数字变化', strict: '数字字面一致' }
function TextBlock({ title, text, hint }: { title: string; text?: string; hint?: string }) {
  return <section className="trace-text"><h3>{title}</h3>{hint && <small>{hint}</small>}<pre>{typeof text === 'string' ? text || '（空文字）' : '未记录；不从其他字段推造'}</pre></section>
}
function Json({ title, data }: { title: string; data: unknown }) {
  return <details className="trace-json"><summary>{title}</summary><pre>{data == null ? '未记录' : JSON.stringify(data, null, 2)}</pre></details>
}
export default function TracePanel({ request, ready, refresh }: { request: Request; ready: boolean; refresh: number }) {
  const [query, setQuery] = useState(''), [filter, setFilter] = useState('all')
  const [rows, setRows] = useState<Data[]>([]), [meta, setMeta] = useState<Data>({})
  const [selected, setSelected] = useState(''), [detail, setDetail] = useState<Data | null>(null)
  const [error, setError] = useState(''), [tick, setTick] = useState(0), [auto, setAuto] = useState(true)
  const [loadedAt, setLoadedAt] = useState(''), [loading, setLoading] = useState(false), [detailLoading, setDetailLoading] = useState(false)
  const [detailTick, setDetailTick] = useState(0), [page, setPage] = useState(1)
  const listRef = useRef<HTMLDivElement>(null), detailIdRef = useRef('')

  useEffect(() => {
    if (!ready) { setRows([]); setMeta({}); setSelected(''); setDetail(null); return }
    let disposed = false, running = false
    async function load() {
      if (disposed || running || document.hidden) return
      running = true; setLoading(true)
      try {
        const result = await request<Data>('trace.list', { query, limit: 500 })
        if (disposed) return
        setRows(result.sessions || []); setMeta(result); setError('')
        setLoadedAt(new Date().toLocaleTimeString('zh-CN', { hour12: false })); setDetailTick(t => t + 1)
      } catch (e) { if (!disposed) setError(e instanceof Error ? e.message : '读取失败') }
      finally { running = false; if (!disposed) setLoading(false) }
    }
    const first = window.setTimeout(() => void load(), query ? 250 : 0)
    const interval = auto ? window.setInterval(() => void load(), 2000) : undefined
    return () => { disposed = true; window.clearTimeout(first); if (interval) window.clearInterval(interval) }
  }, [ready, query, refresh, tick, auto])

  const visible = useMemo(() => rows.filter(r => filter === 'all' || (filter === 'failed' ? ['failed', 'timeout'].includes(r.state) : filter === 'no_speech' ? r.state === 'no_speech' : r.outcome === filter)), [rows, filter])
  const pageCount = Math.max(1, Math.ceil(visible.length / PAGE_SIZE))
  const currentPage = Math.min(page, pageCount)
  const pageRows = useMemo(() => visible.slice((currentPage - 1) * PAGE_SIZE, currentPage * PAGE_SIZE), [visible, currentPage])
  const selectedRow = pageRows.find(r => r.id === selected) || pageRows[0]
  const selectedId = selectedRow?.id || ''

  useEffect(() => { if (page !== currentPage) setPage(currentPage) }, [page, currentPage])
  useEffect(() => { if (selected !== selectedId) setSelected(selectedId) }, [selected, selectedId])
  useEffect(() => {
    if (!ready || !selectedId) { detailIdRef.current = ''; setDetail(null); setDetailLoading(false); return }
    let disposed = false
    const selectionChanged = detailIdRef.current !== selectedId
    detailIdRef.current = selectedId
    if (selectionChanged) setDetail(null)
    if (selectionChanged) setDetailLoading(true)
    request<Data | null>('trace.get', { session_id: selectedId }).then(next => {
      if (!disposed) { setDetail(next); setDetailLoading(false) }
    }).catch(e => {
      if (!disposed) { setError(e instanceof Error ? e.message : '读取失败'); setDetailLoading(false) }
    })
    return () => { disposed = true }
  }, [ready, selectedId, refresh, detailTick])

  function changePage(next: number) {
    setPage(Math.max(1, Math.min(pageCount, next)))
    listRef.current?.scrollTo({ top: 0 })
  }
  function changeQuery(value: string) { setQuery(value); setPage(1) }
  function changeFilter(value: string) { setFilter(value); setPage(1) }

  const p = detail?.text_processing || {}, d = detail?.delivery || {}, integrity = detail?.integrity || {}
  const attempts: Data[] = detail?.attempts || []
  const llm = attempts.find(a => a.operation === 'text_repair' || a.kind === 'organize') || {}
  const checks: Data[] = p.gate?.checks || [], asr = attempts.filter(a => a.input_info)
  const match = [integrity.selected_equals_delivery, integrity.service_equals_delivery, integrity.native_equals_delivery]
  const receiver = d.receiver_observation
  const remoteNotCalled = p.remote_polish_enabled === false
  const remoteTiming = (value: unknown) => typeof value === 'number' ? ms(value) : remoteNotCalled ? '未调用' : '未记录'
  const deliveryTiming = (value: unknown) => typeof value === 'number' ? ms(value) : d.status === 'not_attempted' ? '未发出' : '未记录'
  const addedQuotes = typeof p.candidate === 'string' && /^["“][\s\S]*["”]$/.test(p.candidate.trim()) && !/^["“][\s\S]*["”]$/.test((detail?.raw || '').trim())

  return <section className="content-section trace-panel">
    <div className="section-toolbar"><div><h2>本机链路记录</h2><p className="muted">本地 IPC · 无独立日志端口 · {meta.history_enabled === false ? '正文仅本次运行保留' : '沿用历史保留设置'}</p></div><button type="button" disabled={!ready || loading} onClick={() => setTick(t => t + 1)}><RefreshCw size={16} />刷新</button></div>
    <div className="trace-controls"><div className="search-field"><Search size={17} /><input aria-label="搜索链路日志" placeholder="搜索识别文字或错误…" value={query} onChange={e => changeQuery(e.target.value)} /></div><select aria-label="筛选链路结果" value={filter} onChange={e => changeFilter(e.target.value)}><option value="all">全部结果</option><option value="accepted">采用校对</option><option value="fallback">回退原文</option><option value="failed">识别失败</option><option value="no_speech">未识别人声</option></select><label><input type="checkbox" checked={auto} onChange={e => setAuto(e.target.checked)} />自动刷新</label></div>
    <p className="trace-meta" aria-live="polite"><span className="trace-meta-contract">当前门控 {meta.guard_version || '未连接'} · {policies[meta.numeric_policy] || '策略未知'} · </span>查询 {rows.length}/500 · 筛选命中 {visible.length} · {visible.length ? `显示 ${(currentPage - 1) * PAGE_SIZE + 1}–${Math.min(currentPage * PAGE_SIZE, visible.length)}` : '无匹配记录'} · {loadedAt || '等待数据'}</p>
    {meta.history_status?.state && meta.history_status.state !== 'ok' && <div className="notice error" role="alert">历史数据库不可用，旧链路记录暂时无法读取。新记录将尝试应急保存，请先备份并恢复历史库。{meta.history_status.error}</div>}
    {error && <div className="notice error" role="alert">{error}</div>}
    {!ready ? <div className="empty-state"><FileText size={26} /><h3>请连接桌面听写服务</h3><p>Web 预览不读取本机日志，也不展示模拟会话。</p></div> : <div className="trace-layout">
      <aside className="trace-sessions" aria-label="会话列表">
        <div className="trace-session-list" ref={listRef}>
          {pageRows.map(r => <button type="button" key={r.id} aria-pressed={selectedId === r.id} className={selectedId === r.id ? 'trace-session active' : 'trace-session'} onClick={() => setSelected(r.id)}><strong>{r.excerpt || r.error || '尚无识别文字'}</strong><small>{time(r.created)} · {outcomes[r.outcome] || r.state}{meta.active === r.id ? ' · 进行中' : ''}</small></button>)}
          {!visible.length && <div className="trace-list-empty"><p>{loading ? '正在读取会话…' : meta.history_status?.state && meta.history_status.state !== 'ok' ? '历史库不可用，不能读取旧会话。' : query ? '没有匹配的链路记录。' : '暂无链路记录。'}</p></div>}
        </div>
        <nav className="trace-pagination" aria-label="会话列表分页"><button type="button" aria-label="上一页" disabled={currentPage <= 1} onClick={() => changePage(currentPage - 1)}>上一页</button><span>第 {currentPage} / {pageCount} 页</span><button type="button" aria-label="下一页" disabled={currentPage >= pageCount} onClick={() => changePage(currentPage + 1)}>下一页</button></nav>
      </aside>
      <div className="trace-detail">{detail ? <>
        <div className="trace-heading"><div><h2>{outcomes[p.outcome] || detail.state}</h2><p>{time(detail.created)} · {detail.engine} · {detail.mode}</p></div><div className="trace-statuses"><span className={`trace-badge ${match.includes(false) ? 'block' : match.every(v => v === true) ? 'pass' : 'unknown'}`}><ShieldCheck size={14} />{match.includes(false) ? '选稿与投递文字不一致' : match.every(v => v === true) ? '选稿与投递文字一致' : '文字一致性未完整记录'}</span><span className={`trace-badge ${receiver ? 'pass' : 'unknown'}`}>{receiver ? '试录区已观测接收' : '外部应用接收未验证'}</span></div></div>
        <details className="trace-json trace-session-id"><summary>会话标识</summary><code>{detail.id}</code></details>
        <div className="trace-metrics"><div><small>松开→识别返回</small><strong>{ms(detail.timings?.release_to_asr_ms)}</strong></div><div><small>远端首 token</small><strong>{remoteTiming(llm.first_token_ms)}</strong></div><div><small>远端完整返回</small><strong>{remoteTiming(llm.elapsed_ms)}</strong></div><div><small>投递处理</small><strong>{deliveryTiming(detail.timings?.delivery_ms)}</strong></div><div><small>松开→输入已发出</small><strong>{deliveryTiming(detail.timings?.release_to_input_ms)}</strong></div></div>
        {detail.error && <p className="notice error">{detail.error}</p>}
        <div className="trace-key-text"><TextBlock title="ASR 原文" text={detail.raw} /><TextBlock title="最终选稿" text={p.selected_text} hint={`来源：${p.selected_source || '未记录'}`} /></div>
        <section className="trace-section trace-gate-summary"><h3>门控决定</h3><p>{p.gate ? `${p.gate.decision === 'block' ? '拦截并回退原文' : p.gate.decision === 'not_run' ? '未执行门控' : '通过'} · ${policies[p.gate.numeric_policy] || '策略未知'}` : '此会话未记录逐项门控决定。'}</p>{(p.reason || p.gate?.reason) && <p className="trace-reason">原因：{p.reason || p.gate.reason}</p>}</section>
        <div className="trace-evidence"><details><summary>模型原始输出与门控检查</summary><TextBlock title="模型原始 OUTPUT" text={p.response_text} hint="原始流正文；不等于最终采用" />{addedQuotes && <p><span className="trace-badge warning">候选新增外层引号</span> 仅提示；当前规则不据此拦截或自动去引号。</p>}<div className="trace-checks">{checks.map(c => <div key={c.name}><span className={`trace-badge ${c.status}`}>{c.status === 'pass' ? '通过' : c.status === 'warning' ? '提醒' : '拦截'}</span><strong>{names[c.name] || c.name}</strong><small>{c.reason || '符合规则'}</small></div>)}</div><p className="muted">{p.gate?.limits || '门控不能证明语义正确，也不能自动判断所有错别字或否定词误改。'}</p>{checks.find(c => c.name === 'numbers') && <Json title="数字等值比较明细" data={checks.find(c => c.name === 'numbers')} />}</details>
          <details><summary>投递文字与接收证据</summary><TextBlock title="交给投递层的文字" text={d.input_text} hint={`状态：${d.status || '未记录'}；实参不等于接收证明`} />{receiver ? <TextBlock title={integrity.receiver_equals_delivery === true ? '试录区接收文字与投递一致' : '试录区接收文字或一致性未能确认'} text={receiver.text} /> : <p>未取得接收正文。外部应用没有回读，不能据“已发出粘贴”断言实际输入成功。</p>}<Json title="投递阶段耗时与回执" data={d} /><Json title="字段缺口与链路一致性" data={{ missing: detail.missing, integrity }} /></details>
          <details><summary>ASR 输入与 LLM 请求诊断</summary><section className="trace-section"><h3>ASR 实际输入信息</h3><p className="muted">音频格式、喂入帧摘要和识别参数；不保存音频正文。</p>{asr.length ? asr.map(a => <div key={a.id}><Json title={`${a.model || 'ASR'} · ${outcomes[a.status] || a.status}`} data={a.input_info} /><Json title="VAD 与空结果本地恢复诊断" data={a.local_diagnostics} /></div>) : <p>此会话未记录 ASR 输入元数据。</p>}<Json title="采集设备与音频质量指标（若有记录）" data={detail.audio_metrics} /></section><section className="trace-section"><h3>LLM 实际请求</h3><p className="muted">调用路径记录 system / user 消息和推理参数，无鉴权头；旧记录不补造。请求实参不保证服务端收到，须结合 HTTP 状态与 request ID。</p><Json title="调用时的请求 JSON" data={p.request_payload} /><Json title="候选、响应 ID、首 token、用量与完成状态" data={{ candidate: p.candidate, normalization: p.normalization, prompt_version: p.prompt_version, attempt: llm }} /></section></details></div>
      </> : <div className="empty-state"><FileText size={25} /><h3>{detailLoading ? '正在读取会话' : visible.length ? '选择一条会话' : '没有匹配的会话'}</h3><p>{visible.length ? '历史缺失字段会明确标记。' : '调整搜索词或结果筛选后重试。'}</p></div>}</div>
    </div>}
  </section>
}
