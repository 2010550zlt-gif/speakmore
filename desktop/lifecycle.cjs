const fs = require('node:fs')
const path = require('node:path')

// The guardian and the scheduled check both look for this marker. Only a
// foreground launch or an explicit CLI resume may clear it, after taking the lock.
function lifecycle(directory) {
  const marker = path.join(directory, 'guardian.stop')
  const log = path.join(directory, 'lifecycle.jsonl')
  function record(reason, detail = {}) {
    try {
      fs.mkdirSync(directory, {recursive: true})
      if (fs.existsSync(log) && fs.statSync(log).size >= 256 * 1024)
        fs.renameSync(log, log + '.1')
      fs.appendFileSync(log, JSON.stringify({at: Date.now(), pid: process.pid, reason, ...detail}) + '\n')
    } catch {} // Diagnostics must never prevent a deliberate stop.
  }
  function begin(quiet, argv) {
    fs.mkdirSync(directory, {recursive: true})
    const resume = !quiet || argv.includes('--resume')
    if (resume) fs.rmSync(marker, {force: true})
    else {
      try { fs.statSync(marker); return false }
      catch (e) { if (e.code !== 'ENOENT') throw e }
    }
    const source = !quiet ? 'manual' : resume ? 'cli' :
      argv.includes('--guardian') ? 'guardian' : argv.includes('--recovery') ? 'scheduled' : 'login'
    fs.rmSync(marker + '.session', {force: true})
    record('start', {source})
    return true
  }
  function stop(source) {
    fs.mkdirSync(directory, {recursive: true})
    fs.writeFileSync(marker, JSON.stringify({at: Date.now(), reason: 'user-exit', source}))
    record('user-exit', {source})
  }
  function sessionEnd() {
    record('session-end')
    try { fs.writeFileSync(marker + '.session', String(Date.now())) } catch {}
  }
  return {record, begin, stop, sessionEnd}
}
module.exports = {lifecycle}
