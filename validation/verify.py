"""Strict layered gate. Every run is isolated and records hashes before tests start."""
from __future__ import annotations
import argparse, hashlib, importlib.metadata, json, os, platform, re, shutil, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
LOGIC_SUITES=["validation.test_regressions","validation.test_product","validation.test_cli","validation.test_audit"]
LOGIC_SUITES.append('validation.test_optimization')
LOGIC_SUITES.append('validation.test_local_fallback')
LOGIC_SUITES.append('validation.test_local_experience')
LOGIC_SUITES.append('validation.test_clipboard_compat')
LOGIC_SUITES.append('validation.test_trace')
LOGIC_SUITES.append('validation.test_polish_switch')
LOGIC_SUITES.append('validation.test_clipboard_owner')
LOGIC_SUITES.append('validation.test_history_mutations')
LOGIC_SUITES.append('validation.test_deployment')
LOGIC_SUITES.append('validation.test_history_recovery')
EXPECTED_LOGIC_COUNTS={"validation.test_regressions":20,"validation.test_product":95,"validation.test_cli":108,"validation.test_audit":4}
EXPECTED_LOGIC_COUNTS['validation.test_optimization']=7
EXPECTED_LOGIC_COUNTS['validation.test_local_fallback']=26
EXPECTED_LOGIC_COUNTS['validation.test_local_experience']=28
EXPECTED_LOGIC_COUNTS['validation.test_clipboard_compat']=13
EXPECTED_LOGIC_COUNTS['validation.test_trace']=29
EXPECTED_LOGIC_COUNTS['validation.test_polish_switch']=7
EXPECTED_LOGIC_COUNTS['validation.test_clipboard_owner']=8
EXPECTED_LOGIC_COUNTS['validation.test_history_mutations']=29
EXPECTED_LOGIC_COUNTS['validation.test_deployment']=10
EXPECTED_LOGIC_COUNTS['validation.test_history_recovery']=8
REQUIRED={"logic": LOGIC_SUITES, "device": ["device_capture"], "synthetic": ["synthetic_receiver_delivery"], "human": ["physical_key","human_speech","receiver_readback"]}
DEPENDENCIES=("numpy","soxr","websockets","httpx","sounddevice")

def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''): h.update(block)
    return h.hexdigest()

def main():
    p=argparse.ArgumentParser(); p.add_argument('--layer',choices=REQUIRED,default='logic'); p.add_argument('--run-dir',type=Path); p.add_argument('--snapshot',type=Path); p.add_argument('--evidence',type=Path,default=ROOT/'validation/runs/20261020-real'); args=p.parse_args()
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'); run=args.run_dir or ROOT/'validation'/'runs'/f'{stamp}-{args.layer}'
    try:
        run.mkdir(parents=True,exist_ok=False)
        source=args.snapshot or ROOT
        files=('voicedict.py','core_entry.py','config.json','requirements.txt','requirements-build.txt','vdict','desktop/package.json','desktop/package-lock.json','desktop/main.cjs','desktop/preload.cjs','desktop/hud.html','desktop/hud-preload.cjs','desktop/index.html','desktop/assets','desktop/src','desktop/vite.config.ts','desktop/tsconfig.json','build-windows.ps1','validation/verify.py','validation/test_regressions.py','validation/test_product.py','validation/acceptance_cli.py')
        files += ('validation/evidence_gate.py','validation/effects_report.py','validation/real_acceptance.py','validation/human_probe.py','validation/device_speech.py')
        files += ('validation/20261019-corpus/corpus/corpus.json',)
        files += ('validation/core_replay.py','validation/real_summary.py',)
        files += ('sm.py','miccheck.py','bench_realtime.py','bench_warm.py','rescore.py')
        files += ('reports/speakmore-report/build.py','reports/speakmore-report/src/index.template.html')
        files += ('validation/gate_index.py','validation/test_cli.py','validation/test_audit.py','validation/audit_cli.py')
        files += ('validation/db_corruption_lab.py','validation/budget.py','validation/pricing.json','validation/assets')
        files += ('validation/test_optimization.py','bench_asr_http.py','validation/analyze_usage.py')
        files += ('validation/test_local_fallback.py','validation/local_integration.py','validation/compare_local.py')
        files += ('validation/polish_test.py','validation/polish_eval.py')
        files += ('validation/chain_review.py',)
        files += ('validation/test_trace.py',)
        files += ('desktop/hud.test.cjs','desktop/lifecycle.cjs','desktop/lifecycle.test.cjs','desktop/recovery.ps1','desktop/RecoveryLauncher.cs')
        files += ('validation/test_polish_switch.py',)
        files += ('validation/test_clipboard_owner.py','validation/clipboard_owner.py')
        files += ('validation/test_history_mutations.py',)
        files += ('validation/test_deployment.py',)
        files += ('validation/test_history_recovery.py',)
        files += ('validation/test_local_experience.py','validation/local_live.py')
        files += ('validation/test_clipboard_compat.py','validation/clipboard_integration.py')
        files += ('validation/hotkey_diagnostics.py',)
        files += ('.qoder/skills/speakmore-ops/SKILL.md','.agents/skills/speakmore/SKILL.md','docs')
        files += ('validation/human_native.py',)
        files += tuple(p.name for p in ROOT.glob('*.md'))
        product=run/'snapshot'; product.mkdir(); copied=[]
        for rel in files:
            path=source/rel
            if path.is_file():
                (product/rel).parent.mkdir(parents=True,exist_ok=True); shutil.copy2(path,product/rel); copied.append(rel)
            elif path.is_dir():
                for x in sorted(path.rglob('*')):
                    if not x.is_file() or '__pycache__' in x.parts or 'node_modules' in x.parts: continue
                    relative=x.relative_to(source); dest=product/relative
                    dest.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(x,dest); copied.append(relative.as_posix())
        # Hash the frozen copy, not the mutable workspace: execution and evidence must be the same bytes.
        manifest=[{'path':rel,'sha256':sha(product/rel)} for rel in sorted(set(copied))]
        packages={}
        for name in DEPENDENCIES:
            try: packages[name]=importlib.metadata.version(name)
            except importlib.metadata.PackageNotFoundError: packages[name]=None
        desktop={}
        desktop_file=product/'desktop/package.json'
        if desktop_file.is_file():
            data=json.loads(desktop_file.read_text(encoding='utf-8')); merged={**data.get('dependencies',{}),**data.get('devDependencies',{})}
            desktop={k:merged[k] for k in ('electron','electron-builder','react','vite') if k in merged}
        report={'run_id':run.name,'layer':args.layer,'started_utc':datetime.now(timezone.utc).isoformat(),'platform':platform.platform(),'python':sys.version,'input_source':'current workspace' if not args.snapshot else str(source),'judgement_mode':'logic-suite' if args.layer=='logic' else 'evidence-judgement','frozen_snapshot':{'root':'snapshot','file_count':len(manifest)},'manifest':manifest,'dependencies':{'packages':packages,'desktop':desktop},'required_scenarios':REQUIRED[args.layer],'completed_scenarios':[],'functional':{'status':'NOT_RUN'},'effects':{'status':'NOT_EVALUATED'},'performance':{'status':'NOT_RUN'}}
        if args.layer!='logic':
            report['evidence_source']=str(args.evidence.resolve())
            report['evidence_source_mtime']=max((x.stat().st_mtime for x in args.evidence.glob('*') if x.is_file()), default=None)
        version=None
        version_file=product/'desktop/package.json'
        if version_file.is_file():
            try: version=json.loads(version_file.read_text(encoding='utf-8')).get('version')
            except Exception: version=None
        report['product_version']=version
        (run/'manifest.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        if args.layer!='logic':
            evidence_copy=run/'evidence'; evidence_copy.mkdir()
            for src in args.evidence.glob('*'):
                if src.is_file() and src.suffix in ('.json','.jsonl'): shutil.copy2(src,evidence_copy/src.name)
            env={**os.environ,'PYTHONPATH':str(product),'PYTHONIOENCODING':'utf-8'}
            proc=subprocess.run([sys.executable,str(product/'validation/evidence_gate.py'),args.layer,'--evidence',str(evidence_copy.resolve())],cwd=ROOT,env=env,capture_output=True,text=True,encoding='utf-8',timeout=60)
            if proc.returncode not in (0,1,2): raise RuntimeError(proc.stderr[-500:])
            evidence_result=json.loads(proc.stdout)
            code=proc.returncode
            report['functional']={'status':evidence_result['status'],'exit_code':code,'evidence':evidence_result}
            report['evidence_manifest']=[{'path':x.name,'sha256':sha(x)} for x in sorted(evidence_copy.iterdir())]
            report['evidence_files']=[{'path':x.name,'sha256':sha(x),'bytes':x.stat().st_size,
                                       'mtime':datetime.fromtimestamp(x.stat().st_mtime).astimezone().isoformat(timespec='seconds')}
                                      for x in sorted(evidence_copy.iterdir())]
            stamps=[x.stat().st_mtime for x in evidence_copy.iterdir()]
            report['evidence_declared_at']=datetime.fromtimestamp(max(stamps)).astimezone().isoformat(timespec='seconds') if stamps else None
            report['completed_scenarios']=[k for k,v in evidence_result.get('checks',{}).items() if isinstance(v,dict) and v.get('pass') is True]
        else:
            env={**os.environ,'PYTHONPATH':str(product),'PYTHONIOENCODING':'utf-8'}
            suites={}; total=0; failed=False; incomplete=False; out=[]; err=[]
            for suite in LOGIC_SUITES:
                # One process per suite: the suite's own "Ran N tests" is the authoritative count.
                started=time.perf_counter(); timed_out=False
                try:
                    proc=subprocess.run([sys.executable,'-m','unittest',suite,'-v'],cwd=product,env=env,text=True,capture_output=True,encoding='utf-8',timeout=240)
                    stdout, stderr, returncode = proc.stdout, proc.stderr, proc.returncode
                except subprocess.TimeoutExpired as exc:
                    decode=lambda value: value.decode('utf-8','replace') if isinstance(value,bytes) else (value or '')
                    stdout, stderr, returncode, timed_out = decode(exc.stdout), decode(exc.stderr), None, True
                    stderr += '\nvalidation: suite exceeded 240s and was terminated'
                elapsed=round((time.perf_counter()-started)*1000)
                out.append(f'===== {suite} ({elapsed} ms) =====\n'+stdout); err.append(f'===== {suite} ({elapsed} ms) =====\n'+stderr)
                match=re.search(r'^Ran (\d+) tests? in ',stderr,re.M)
                count=int(match.group(1)) if match else 0
                expected_count=EXPECTED_LOGIC_COUNTS[suite]
                if timed_out or count==0 or count!=expected_count:
                    status='INCOMPLETE'; incomplete=True
                elif returncode==0:
                    status='PASS'
                else:
                    status='FAIL'; failed=True
                # Outcome text can be split by interleaved warnings; the id prefix is stable.
                names=re.findall(r'^(test_\S+) \((validation\.[\w.]+)\)',stderr,re.M)
                suites[suite]={'status':status,'exit_code':returncode,'scenario_count':count,'expected_scenario_count':expected_count,'elapsed_ms':elapsed,'scenarios':[dotted for _,dotted in names]}
                total+=count
            (run/'tests.stdout.txt').write_text('\n'.join(out),encoding='utf-8'); (run/'tests.stderr.txt').write_text('\n'.join(err),encoding='utf-8')
            report['completed_scenarios']=[suite for suite in LOGIC_SUITES if suites[suite]['scenario_count']>0]
            status='INCOMPLETE' if incomplete else ('FAIL' if failed else 'PASS')
            report['functional']={'status':status,'exit_code':2 if incomplete else (1 if failed else 0),'scenario_count':total,
                                  'suites':suites,'stdout':'\n'.join(out),'stderr':'\n'.join(err)}
            code=report['functional']['exit_code']
        report['effects']={'status':'AWAITING_HUMAN_EXPERIENCE','metrics':'CER, normalized CER, numbers and names require labeled reference corpus'}
        report['performance']={'status':'NOT_RUN','required_sample_count_per_condition':100,'required_conditions':['first connection','warm reuse','5 minute idle recovery'],'target_ms':{'p50':500,'p95':1000}}
        if args.layer=='synthetic':
            report['effects']={'status':'AWAITING_HUMAN_EXPERIENCE','metrics':evidence_result.get('metrics')}
            perf=evidence_result.get('performance',{})
            report['performance']={'status':'PASS' if perf and all(p['pass'] for p in perf.values()) else ('FAIL' if perf and all(p.get('evidence_complete') for p in perf.values()) else 'INCOMPLETE'),'conditions':perf}
        report['finished_utc']=datetime.now(timezone.utc).isoformat(); report['exit_code']=code
        (run/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps({'run_dir':str(run),'layer':args.layer,'functional':report['functional']['status'],'effects':report['effects']['status'],'performance':report['performance']['status'],'exit_code':code},ensure_ascii=False))
        return code
    except FileExistsError: print('run directory already exists; choose a new --run-dir',file=sys.stderr); return 2
    except Exception as exc: print(f'validation runtime error: {type(exc).__name__}: {exc}',file=sys.stderr); return 2

if __name__=='__main__': raise SystemExit(main())
