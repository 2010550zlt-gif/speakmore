"""Read-only, metadata-only accounting of retained product calls (not a bill)."""
from __future__ import annotations

import csv
import json
import math
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from vdict.costs import estimate, pricing

TZ = timezone(timedelta(hours=8))


def number(value):
    return (value if isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value >= 0 else None)


def read_calls(db, prices):
    """Use SQL timestamps and a strict export allowlist, never copy raw usage/text."""
    db = Path(db).resolve()
    if not db.is_file():
        raise FileNotFoundError(f"历史库不存在：{db}")
    rows = []
    with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as con:
        con.execute('BEGIN')
        for rowid, created, data in con.execute('SELECT rowid, created, data FROM calls ORDER BY created, rowid'):
            item = json.loads(data)
            if not isinstance(item, dict):
                raise ValueError(f'调用 {rowid} 不是有效元数据对象，无法核算')
            if number(created) is None:
                raise ValueError(f'调用 {rowid} 时间戳无效，无法核算')
            stamp = datetime.fromtimestamp(created, TZ)
            model = str(item.get('model') or 'unknown')
            entry = prices.get('models', {}).get(model, {})
            kind = str(item.get('kind') or entry.get('kind') or 'unknown')
            usage = item.get('usage') if isinstance(item.get('usage'), dict) else {}
            usage = {k: v for k, v in usage.items() if k in (
                'duration', 'input_tokens', 'output_tokens', 'prompt_tokens', 'completion_tokens')
                and number(v) is not None}
            receipt = estimate(model, usage, prices)
            local = kind == 'local' or item.get('cost_basis') == 'local'
            audio = number(item.get('audio_seconds'))
            rate = number(entry.get('price_cny')) if entry.get('unit') == 'second' else None
            receipt_cost = number(receipt['estimate_cny'])
            fallback = None
            if local:
                cost, basis = 0.0, 'local'
            elif receipt_cost is not None:
                cost, basis = receipt_cost, receipt['cost_basis']
            elif audio is not None and rate is not None and entry.get('kind') == 'asr':
                # Exact recorded seconds, not an invented provider rounding policy.
                fallback = round(audio * rate, 8)
                cost, basis = fallback, 'recorded_audio_estimate'
            else:
                cost, basis = None, 'unknown'
            rows.append({
                'id': item.get('id'), 'source_rowid': rowid,
                'session_id': item.get('session_id'), 'created': created,
                'time': stamp.isoformat(), 'day': stamp.date().isoformat(),
                'model': model, 'kind': kind, 'status': item.get('status'),
                'audio_seconds': audio, 'receipt_seconds': number(usage.get('duration')),
                'receipt_input_tokens': usage.get('input_tokens', usage.get('prompt_tokens')),
                'receipt_output_tokens': usage.get('output_tokens', usage.get('completion_tokens')),
                'unit_price_cny_per_second': rate,
                'receipt_estimate_cny': receipt_cost if not local else None,
                'audio_fallback_estimate_cny': fallback,
                'estimate_cny': cost, 'cost_basis': basis,
                'price_date': entry.get('price_date', prices.get('price_date')),
                'price_source': entry.get('source', prices.get('source')),
                'saved_estimate_cny': number(item.get('estimate_cny')),
                'saved_price_date': item.get('price_date'),
                'saved_price_source': item.get('price_source'), 'saved_cost_basis': item.get('cost_basis'),
            })
    return rows


def summarize(rows):
    def total(key):
        return round(sum(r[key] for r in rows if r[key] is not None), 8)

    # A retry is another billable attempt, but not another speaking session.
    sessions = {}
    unlinked = 0
    for r in rows:
        if r['kind'] not in ('asr', 'local'):
            continue
        if not r['session_id']:
            unlinked += 1
            continue
        if r['session_id'] not in sessions or sessions[r['session_id']] is None:
            sessions[r['session_id']] = r['audio_seconds']
    known = sum(r['estimate_cny'] is not None for r in rows)
    return {
        'calls': len(rows), 'linked_asr_sessions': len(sessions),
        'unlinked_asr_calls': unlinked,
        'session_audio_seconds': round(sum(v for v in sessions.values() if v is not None), 8),
        'sessions_missing_audio': sum(v is None for v in sessions.values()),
        'attempt_audio_seconds': total('audio_seconds'),
        'calls_missing_audio': sum(r['audio_seconds'] is None for r in rows),
        'receipt_seconds': total('receipt_seconds'),
        'receipt_calls': sum(r['receipt_estimate_cny'] is not None for r in rows),
        'receipt_duration_calls': sum(r['cost_basis'] == 'receipt_duration' for r in rows),
        'receipt_token_calls': sum(r['cost_basis'] == 'receipt_tokens' for r in rows),
        'receipt_estimate_cny': total('receipt_estimate_cny'),
        'audio_fallback_calls': sum(r['audio_fallback_estimate_cny'] is not None for r in rows),
        'audio_fallback_estimate_cny': total('audio_fallback_estimate_cny'),
        'estimated_total_cny': total('estimate_cny') if known else None,
        'unknown_cost_calls': len(rows) - known,
        'saved_estimate_cny': total('saved_estimate_cny'),
        'saved_estimate_calls': sum(r['saved_estimate_cny'] is not None for r in rows),
    }


def build_report(db, days=30, model=None, now=None, prices=None):
    if not isinstance(days, int) or isinstance(days, bool) or days < 1:
        raise ValueError('--days 必须是正整数（含今天的北京时间自然日）')
    prices = pricing() if prices is None else prices
    now = now or datetime.now(TZ)
    if now.tzinfo is None:
        raise ValueError('now 必须包含时区')
    now = now.astimezone(TZ)
    all_rows = read_calls(db, prices)
    cutoff = datetime.combine(now.date() - timedelta(days=days - 1), datetime.min.time(), TZ)
    rows = [r for r in all_rows if cutoff.timestamp() <= r['created'] <= now.timestamp()
            and (not model or r['model'] == model)]
    daily = []
    for offset in range(days):
        day = (cutoff + timedelta(days=offset)).date().isoformat()
        daily.append({'day': day, **summarize([r for r in rows if r['day'] == day])})
    windows = {}
    available = [r for r in all_rows if r['created'] <= now.timestamp()]
    first_day = min((r['day'] for r in available), default=None)
    for n in (1, 7, 30):
        start = now.date() - timedelta(days=n - 1)
        window = [r for r in available if r['day'] >= start.isoformat()
                  and (not model or r['model'] == model)]
        observed = min(n, (now.date() - datetime.fromisoformat(first_day).date()).days + 1) if first_day else 0
        summary = summarize(window)
        windows[str(n)] = {'start_day': start.isoformat(), 'observed_calendar_days': observed,
                           'today_is_partial': True, **summary}
        # Linear reference only, includes zero-use calendar days; no invented long-term bill.
        amount = summary['estimated_total_cny']
        windows[str(n)]['monthly_30_day_reference_cny'] = (
            round(amount / observed * 30, 6) if observed and amount is not None
            and not summary['unknown_cost_calls'] else None)
    scenario_model = model or 'fun-asr-realtime'
    scenario_price = prices.get('models', {}).get(scenario_model, {})
    scenario = None
    if scenario_price.get('unit') == 'second' and scenario_price.get('kind') == 'asr':
        all_model_audio = summarize([r for r in available if r['created'] >= cutoff.timestamp()])
        observed = min(days, (now.date() - datetime.fromisoformat(first_day).date()).days + 1) if first_day else 0
        seconds = all_model_audio['session_audio_seconds']
        complete = not (all_model_audio['sessions_missing_audio'] or all_model_audio['unlinked_asr_calls'])
        scenario = {
            'model': scenario_model, 'basis': 'all_models_deduplicated_recorded_audio',
            'session_audio_seconds': seconds,
            'unit_price_cny_per_second': scenario_price['price_cny'],
            'estimate_cny': round(seconds * scenario_price['price_cny'], 8) if complete else None,
            'metadata_complete': complete, 'observed_calendar_days': observed,
            'monthly_30_day_reference_cny': round(seconds * scenario_price['price_cny'] / observed * 30, 6)
            if complete and observed else None,
            'note': '假设本窗口全部模型的已记录会话音频都改用该模型；非实际调用，未含未来重试、折扣或计费取整。',
        }
    return {
        'schema_version': 1, 'generated_at': now.isoformat(), 'db': str(Path(db).resolve()),
        'timezone': 'Asia/Shanghai', 'model_filter': model, 'days': days,
        'start_day': cutoff.date().isoformat(), 'end_day': now.date().isoformat(),
        'retained_calls': len(available), 'earliest_retained_call': first_day,
        'summary': summarize(rows), 'windows': windows, 'daily': daily,
        'all_recorded_audio_scenario': scenario,
        'models': {m: summarize([r for r in rows if r['model'] == m])
                   for m in sorted({r['model'] for r in rows})},
        'pricing': prices,
        'notes': [
            '原价估算，不是实际扣款；未查询账户账单、剩余免费额度或折扣。',
            'receipt 为服务端 usage 回执按当前价目重算；缺回执时按逐次录音秒数推算，未假设计费取整。',
            '失败、重试也保留；重试计入调用音频总量，会话音频按 session_id 去重。缺元数据保留 unknown。',
            '仅覆盖当前保留的产品调用，不含基准测试；已删除/过期/未写入的记录无法补全。',
            '自然日含今天，今天未结束；月参考按已有观测日线性外推，不能当作预测账单。',
            '原始逐次用量由客户端自动记录并受历史保留期限影响；归档仅在显式 --out 时生成快照，不会自动定时导出。',
        ],
        'calls': rows,
    }


def export_report(report, target):
    target = Path(target).resolve()
    target.mkdir(parents=True, exist_ok=False)
    report_path = target / 'report.json'
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    fields = list(report['calls'][0]) if report['calls'] else ['id', 'time', 'model', 'estimate_cny', 'cost_basis']
    csv_path = target / 'calls.csv'
    with csv_path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in report['calls']:
            # Excel must not interpret metadata as a formula.
            writer.writerow({k: "'" + v if isinstance(v, str) and v.startswith(('=', '+', '-', '@')) else v
                             for k, v in row.items()})
    text = format_report(report) + '\n\n' + '\n'.join(report['notes']) + '\n'
    (target / 'README.txt').write_text(text, encoding='utf-8')
    return [str(report_path), str(csv_path), str(target / 'README.txt')]


def format_report(report):
    s = report['summary']
    amount = s['estimated_total_cny']
    amount_text = f'{amount:.6f} 元' if amount is not None else '未知'
    lines = [f"费用核算 {report['start_day']} 至 {report['end_day']}（北京时间，含今日）",
             f"模型：{report['model_filter'] or '全部'}；{s['calls']} 次调用；估算合计 {amount_text}",
             f"回执估算 {s['receipt_estimate_cny']:.6f} 元 / {s['receipt_calls']} 次；"
             f"无回执录音推算 {s['audio_fallback_estimate_cny']:.6f} 元 / {s['audio_fallback_calls']} 次；"
             f"费用未知 {s['unknown_cost_calls']} 次",
             f"调用音频 {s['attempt_audio_seconds']:.2f} 秒；回执时长 {s['receipt_seconds']:.2f} 秒；"
             f"去重会话音频 {s['session_audio_seconds']:.2f} 秒",
             '原价估算，不代表实际扣款；详见 JSON 中的口径说明。']
    return '\n'.join(lines)
