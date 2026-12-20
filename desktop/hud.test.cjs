const {test} = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')

test('key-up freezes the last preview for 150 ms independently of the audio tail', () => {
  const html = fs.readFileSync(__dirname + '/hud.html','utf8')
  const element = () => ({
    children: [], style: {}, dataset: {}, classList: {toggle(){}},
    appendChild(child){ this.children.push(child) },
    replaceChildren(){ this.textContent=''; this.children=[] }
  })
  const nodes = Object.fromEntries(['pill','text','sub','bars','caption'].map(k=>[k,element()]))
  let receive, timer
  const frames = new Set()
  vm.runInNewContext(html.split('<script>')[1].split('</script>')[0], {
    document:{getElementById:id=>nodes[id],createElement:element},
    window:{matchMedia:()=>({addEventListener(){}}),hud:{
      onEvent:fn=>{receive=fn}, rendered:()=>assert.fail('late render receipt')
    }},
    setTimeout:(fn,ms)=>(timer={fn,ms}),clearTimeout:()=>{timer=null},
    requestAnimationFrame:fn=>{frames.add(fn);return fn},cancelAnimationFrame:fn=>frames.delete(fn)
  })
  const send=(type,fields={})=>receive({type,session_id:'a',...fields})
  send('recording',{config:{engine:'stream'}})
  send('preview',{text:'实时文字'})
  assert.equal(nodes.caption.textContent,'实时文字')
  send('key_released',{tail_ms:200})
  assert.equal(timer.ms,150)
  send('preview',{text:'补录尾音'})
  assert.equal(nodes.caption.textContent,'实时文字')
  assert.equal(nodes.pill.className,'show recording')
  timer.fn()
  assert.equal(nodes.pill.className,'')
  assert.equal(nodes.caption.textContent,'')
  send('released')
  assert.equal(timer,null)
  assert.equal(nodes.pill.className,'')
  assert.match(html,/#pill:not\(\.show\)\{visibility:hidden;transition:none\}/)
  for(const type of ['preview','asr_fallback','organizing','result','delivery','complete']){
    send(type,{text:'迟到',status:'paste_issued',state:'delivered'})
    assert.equal(nodes.pill.className,'')
  }
  for(const fn of frames)fn()
  send('complete',{state:'failed',error:'请手动复制'})
  assert.equal(nodes.pill.className,'show error')
  assert.equal(nodes.pill.dataset.preview,'false')
  send('recording',{session_id:'b'})
  send('complete',{state:'delivered'})
  assert.equal(nodes.pill.className,'show recording')
  assert.equal(timer,null)
  send('complete',{session_id:'b',state:'cancelled'})
  assert.equal(nodes.pill.className,'')

  send('recording',{config:{hud_hide_delay_ms:300}})
  send('key_released',{released_at:10,at:10.01})
  const pending=timer
  assert.equal(pending.ms,290)
  send('released',{released_at:10,at:10.2})
  send('complete',{state:'delivered'})
  assert.equal(timer,pending)
  send('recording',{session_id:'c'})
  assert.equal(timer,null)
  send('released',{session_id:'c',released_at:20,at:20.04})
  assert.equal(timer.ms,110)
  send('complete',{session_id:'c',state:'cancelled'})
  assert.equal(nodes.pill.className,'')
  assert.equal(timer,null)
  send('recording',{config:{hud_hide_delay_ms:0}})
  send('key_released')
  assert.equal(nodes.pill.className,'')
  assert.equal(timer,null)
})
