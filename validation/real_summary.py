"""Summarize append-only real evidence, including failed and partial batches."""
from __future__ import annotations
import argparse, hashlib, json, sys
from collections import Counter, defaultdict
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from validation.effects_report import read_rows, accuracy, corpus_records, organize_effect
from validation.evidence_gate import performance, evaluate
RUN=ROOT/'validation/runs/20261020-real'

def main():
    global RUN
    parser=argparse.ArgumentParser(); parser.add_argument('--run-dir',type=Path,default=RUN); args=parser.parse_args(); RUN=args.run_dir
    files=sorted(RUN.glob('*.jsonl')); attempts={}; batches={}
    for path in files:
        if path.name=='budget.jsonl': continue
        rows=read_rows(path)
        for row in rows:
            for a in row.get('attempts',[]):
                if a.get('id'): attempts[a['id']]=a
        batches[path.stem]={'rows':len(rows),'statuses':dict(Counter(r.get('status','unknown') for r in rows)),
                          'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
    ledger=read_rows(RUN/'budget.jsonl'); reserves=defaultdict(float); estimates=defaultdict(float); unknown=[]; counts=Counter()
    for r in ledger: reserves[r['kind']]+=r['reserved_cny']
    for aid,a in attempts.items():
        model=a.get('model'); usage=a.get('usage') or {}; cost=None; counts[model]+=1
        if model=='fun-asr-realtime' and isinstance(usage.get('duration'),(int,float)): cost=usage['duration']*.00033
        elif model=='qwen3-asr-flash' and isinstance(usage.get('seconds'),(int,float)): cost=usage['seconds']*.00022
        elif model=='qwen-flash' and all(isinstance(usage.get(k),(int,float)) for k in ('prompt_tokens','completion_tokens')):
            cost=usage['prompt_tokens']*.15/1000000+usage['completion_tokens']*1.5/1000000
        if cost is None: unknown.append({'attempt_id':aid,'model':model,'status':a.get('status')})
        else: estimates[model]+=cost
    _,records=corpus_records()
    perf={p.stem:performance(p.stem,p) for p in files if p.stem.startswith(('cold-','warm-','idle-')) and 'prime' not in p.stem}
    report={'scope':'source validation; existing 0.2.0 installers predate these repairs',
            'batches':batches,'performance':perf,'effects_status':'AWAITING_HUMAN_EXPERIENCE',
            'asr':accuracy(read_rows(RUN/'corpus-v1.jsonl'),records),
            'organize_surface_checks':organize_effect(read_rows(RUN/'organize-40.jsonl'),records),
            'fidelity_latest':read_rows(RUN/'fidelity-v2.jsonl'),
            'core_replay':{'latest':read_rows(RUN/'core-replay-v2.jsonl'),'first_run':read_rows(RUN/'core-replay-v1.jsonl'),'first_run_status':'INCOMPLETE: Tk interpreter cleanup aborted before third case'},
            'budget':{'limit_cny':10,'reserved_cny':sum(reserves.values()),'reserved_by_kind':dict(reserves),
                      'reservation_count':len(ledger),'unique_recorded_attempts':len(attempts),'attempts_by_model':dict(counts),
                      'known_usage_estimate_cny':sum(estimates.values()),'estimate_by_model':dict(estimates),
                      'unknown_usage_attempts':unknown,'unknown_usage_count':len(unknown),'invoice_cny':None,
                      'price_source':'https://help.aliyun.com/zh/model-studio/model-pricing','price_checked':'2026-10-20',
                      'note':'Reservations are not charges; unknown usage is not zero. Sync service seconds may differ from input duration; invoice not retrieved.'},
            'layers':{layer:evaluate(layer,RUN) for layer in ('synthetic','device','human')},
            'limits':['Cold-v1/warm-v1/idle-v1 froze source but imported workspace; these are observational runs, not proof of immutable execution.',
                      'Cold-v2 was interrupted during invalid Tk native-focus precheck; no successful cloud batch. cold-50/warm-50 are additional incomplete precheck batches and never replace 100-sample conditions.',
                      'Cold-v3 and fidelity-v2 run copied source from snapshot subprocesses; later source repairs are covered separately by logic tests.',
                      'Silence-v1 invalid: credential adapter error. Digital silence and low noise empty in v2/v3; ambient v2 produced text with no reference, v3 skipped noisy room. Ambient silence not accepted.',
                      'No calibrated speaker-microphone coupling; no human/physical-key evidence. Owned Tk receiver is not a cross-application matrix.',
                      'Numeric equivalence surface rules are descriptive analysis, not a predeclared accuracy gate. CER normalization excludes numeric equivalence.',
                      'Performance uses one short TTS sentence, paced file input and programmatic release, not real microphone or physical key latency.']}
    report['budget']['reservation_attempt_match'] = len(ledger) == len(attempts)
    report['budget']['reserved_without_completed_attempt_record'] = len(ledger)-len(attempts)
    report['budget']['cutoff_note'] = 'Other workspace runners can have a reserved request still in flight at evidence cutoff. Count gaps are incomplete usage evidence and are never treated as zero cost.'
    report['budget']['reservation_estimate_gap'] = 'Reservation is per planned audio length or conservative text allowance; usage estimate uses server-reported usage and excludes unknowns.'
    out=RUN/'real-validation-summary.json'; out.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'output':str(out),'performance':{k:{n:v[n] for n in ('samples','received','pass','p50_release_to_received_ms','p95_release_to_received_ms')} for k,v in perf.items()},'budget':report['budget'],'layers':{k:v['status'] for k,v in report['layers'].items()}},ensure_ascii=False))

if __name__=='__main__': main()
