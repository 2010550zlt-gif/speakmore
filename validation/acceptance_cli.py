"""Layer selector for the current SpeakMore acceptance gate; never loads a historical snapshot."""
from __future__ import annotations
import argparse, subprocess, sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

def main():
    p=argparse.ArgumentParser(description="Run current-workspace SpeakMore acceptance; evidence layers stay separate")
    p.add_argument('--layer',choices=('logic','device','synthetic','human'),required=True)
    p.add_argument('--snapshot',type=Path,help='explicit immutable product snapshot to test')
    p.add_argument('--run-dir',type=Path,help='new, empty result directory')
    a=p.parse_args()
    cmd=[sys.executable,str(ROOT/'validation'/'verify.py'),'--layer',a.layer]
    if a.snapshot: cmd += ['--snapshot',str(a.snapshot.resolve())]
    if a.run_dir: cmd += ['--run-dir',str(a.run_dir.resolve())]
    return subprocess.run(cmd,cwd=ROOT).returncode

if __name__=='__main__': raise SystemExit(main())
