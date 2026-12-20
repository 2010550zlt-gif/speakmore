"""Bounded, content-free operational telemetry."""
import json
import logging
from logging.handlers import RotatingFileHandler
import time


class Recovery:
    def __init__(self):
        self.failures = {}
        self.starts = {}
        self.retries = {}
        self.last = {}
        self.recovered = 0

    def observe(self, name, ok, now, idle):
        if ok:
            if self.failures.pop(name, 0):
                self.recovered += 1
                self.last = dict(reason=name, recovery_ms=round((now-self.starts.pop(name))*1000))
            return False
        self.starts.setdefault(name, now)
        self.failures[name] = self.failures.get(name, 0)+1
        recent = self.retries[name] = [t for t in self.retries.get(name, []) if now-t < 600]
        if not idle or self.failures[name] < 3 or len(recent) >= 3:
            return False
        if recent and now-recent[-1] < 5*2**len(recent):
            return False
        recent.append(now)
        return True


def monitor(service):
    from .control import ControlServer, request, ControlError
    from .audio import WarmMicrophone
    log = RotatingFileHandler(service.root / 'health.log', maxBytes=2**20,
                              backupCount=3, encoding='utf8', delay=True)
    policy = Recovery()
    next_log = 0
    previous = None
    core = service.core
    while not service.monitor_stop.is_set():
        service.monitor_wake.wait(5)
        service.monitor_wake.clear()
        if service.monitor_stop.is_set(): break
        try:
            mic = core.warm_mic
            now = time.perf_counter()
            age = round((now-mic.last_frame)*1000) if mic else None
            converting = bool(mic and mic.worker and mic.worker.is_alive())
            hotkey = service.hotkey
            if not core.active:
                core.providers.isolate_stalled()
            try:
                response = request(service.root, 'status', timeout=.7)
                responsive = response.get('ok') is True
            except ControlError:
                responsive = False
            history = service.history.status()
            checks = {'controller': core.controller.is_alive() and core.loop_thread.is_alive(),
                      'hotkey': bool(hotkey and hotkey.probe()),
                      'control': bool(responsive and service.control and service.control.thread.is_alive()),
                      'mic': not core.cfg['mic_warm'] or bool(mic and mic.opened and
                              converting and age < 2000 and now-mic.last_conversion < 2),
                      'history': history.get('state') == 'ok' and not history.get('error')}
            for name, ok in checks.items():
                if name == 'mic' and mic and not core.active and core.cfg['input_device'] is None:
                    try:
                        from .audio import resolve
                        if resolve(None)['id'] != mic.metrics['device']:
                            checks['mic'] = ok = False
                    except Exception:
                        checks['mic'] = ok = False
                if not policy.observe(name, ok, now, not core.active): continue
                with service.history.lock:
                    if core.active or service.monitor_stop.is_set(): continue
                    if name == 'hotkey' and service.hotkey is hotkey:
                        service.install_hotkey()
                    elif name == 'control' and not service.control.thread.is_alive():
                        service.control = ControlServer(service, service.root)
                        service.control.start()
                    elif name == 'mic' and core.cfg['mic_warm']:
                        if mic:
                            mic.close()
                            if mic.worker and mic.worker.is_alive(): continue
                            core.warm_mic = None
                        replacement = WarmMicrophone(core.cfg)
                        replacement.owner = core
                        from .audio import refresh_devices, sounddevice
                        refresh_devices(sounddevice())
                        if service.monitor_stop.is_set() or core.closed.is_set(): break
                        replacement.open()
                        if service.monitor_stop.is_set() or core.closed.is_set():
                            replacement.close()
                            break
                        core.warm_mic = replacement
            if failures := [key for key in policy.failures if policy.failures[key] == 3]:
                service.emit({'type':'error', 'message':'后台组件异常：' + '、'.join(failures)})
            service.health = dict(healthy=all(checks.values()), checks=checks, frame_age_ms=age,
                                  mic_open=bool(mic and mic.opened), converting=converting,
                                  blocked=[k for k in policy.failures if len(policy.retries.get(k, [])) >= 3],
                                  failures=dict(policy.failures), recovered=policy.recovered, last=policy.last,
                                  cloud_idle=core.providers.idle_ws is not None, cloud=core.providers.cloud_health,
                                  models=[e.health() for e in list(core.providers.local_engines.values())])
        except Exception as exc:
            service.health = dict(healthy=False, error=type(exc).__name__)
        service._receipt()
        if (not core.active and not service.control.dispatching.is_set() and
                any(policy.failures.get(k, 0) >= threshold for k, threshold in
                    [('controller', 3), ('control', 3), ('hotkey', 4)])):
            service.emit({'type': 'health-restart'})
        current = (tuple(policy.failures), service.health.get('error'))
        if current != previous or time.monotonic() >= next_log:
            previous = current
            next_log = time.monotonic()+60
            payload = json.dumps(dict(at=time.time(), **service.health))
            log.emit(logging.LogRecord('health', logging.INFO, '', 0, payload, (), None))
    log.close()


def window_cutoff(window):
    return time.time() - {'24h':1, '7d':7, '30d':30}[window]*86400


def stats(rows, root, window, *, cutoff=None):
    from collections import Counter, defaultdict
    from math import ceil
    if cutoff is None:
        cutoff = window_cutoff(window)
    samples = defaultdict(list)
    failures = Counter()
    reasons = Counter()
    sessions = 0
    for row in rows:
        if (row.get('created') or 0) < cutoff: continue
        sessions += 1
        if row['state'] != 'delivered':
            failures[row['state']] += 1
            attempt = next((a for a in reversed(row.get('attempts', [])) if a.get('error_type')), {})
            reason = (row.get('delivery') or {}).get('status') or attempt.get('error_type') or row['state']
            if '麦克风' in (row.get('error') or ''): reason = 'microphone'
            reasons[reason] += 1
        for key, value in (row.get('timings') or {}).items():
            if key.endswith('_ms') and isinstance(value, (float, int)):
                samples[key].append(value)
    health = Counter()
    for path in root.glob('health.log*'):
        try:
            for line in path.read_text(encoding='utf8').splitlines():
                try: item = json.loads(line)
                except ValueError: continue
                if item.get('at', 0) < cutoff: continue
                health['samples'] += 1
                if not item.get('healthy'): health['unhealthy'] += 1
                health.update(item.get('failures', {}).keys())
        except OSError:
            continue
    timings = {}
    for key, values in samples.items():
        values.sort()
        n = len(values)
        timings[key] = dict(n=n, p50=values[ceil(.5*n)-1], p95=values[ceil(.95*n)-1])
    previews = samples.get('first_preview_ms')
    return dict(window=window, sessions=sessions, failures=failures, reasons=reasons, timings=timings,
                preview_over_1s=sum(v > 1000 for v in previews)/len(previews) if previews else None,
                health=health or None)
