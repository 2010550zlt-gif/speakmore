"""Read-only salvage into a new database; activation requires an offline lease."""
from __future__ import annotations
import hashlib
import json
import math
import os
import shutil
import sqlite3
import struct
import time
from pathlib import Path

SCHEMA = '''CREATE TABLE sessions(id TEXT PRIMARY KEY,created REAL NOT NULL,data TEXT NOT NULL);
CREATE TABLE calls(id TEXT PRIMARY KEY,session_id TEXT,created REAL NOT NULL,data TEXT NOT NULL);
PRAGMA user_version=1;'''

def valid_row(table, row):
    if len(row) != (3 if table == 'sessions' else 4): return False
    try:
        item = json.loads(row[-1])
        return (isinstance(row[0], str) and bool(row[0]) and isinstance(item, dict)
                and item.get('id') == row[0] and isinstance(row[-2], (float,int))
                and math.isfinite(row[-2]) and item.get('created') == row[-2])
    except (ValueError, TypeError): return False

def varint(data, pos):
    value = 0
    for n in range(9):
        byte = data[pos]; pos += 1
        if n == 8: return (value << 8) | byte, pos
        value = (value << 7) | (byte & 127)
        if byte < 128: return value, pos
    raise ValueError('invalid varint')

def record(payload, encoding):
    header, pos = varint(payload, 0)
    types = []
    while pos < header:
        kind, pos = varint(payload, pos); types.append(kind)
    if pos != header: raise ValueError('record header')
    pos = header; row = []
    for kind in types:
        if kind == 0: row.append(None); continue
        if kind in (8,9): row.append(kind-8); continue
        if kind in (10,11): raise ValueError('reserved serial')
        size = (0,1,2,3,4,6,8,8)[kind] if kind < 8 else (kind-12)//2
        part = payload[pos:pos+size]; pos += size
        if len(part) != size: raise ValueError('truncated record')
        row.append(struct.unpack('>d',part)[0] if kind == 7 else
                   int.from_bytes(part,'big',signed=True) if kind < 7 else
                   part.decode(encoding) if kind % 2 else part)
    if pos != len(payload): raise ValueError('record length')
    return row

def leaf_rows(source):
    raw = Path(source).read_bytes()
    if raw[:16] != b'SQLite format 3\0' or len(raw)<100: return
    size = int.from_bytes(raw[16:18],'big'); size = 65536 if size == 1 else size
    if size < 512 or size & (size-1): return
    usable = size-raw[20]; pages = len(raw)//size
    encoding = {1:'utf-8',2:'utf-16le',3:'utf-16be'}.get(int.from_bytes(raw[56:60],'big'),'utf-8')
    free = set(); trunk = int.from_bytes(raw[32:36],'big')
    while 1 <= trunk <= pages and trunk not in free:
        free.add(trunk); base=(trunk-1)*size
        count=int.from_bytes(raw[base+4:base+8],'big')
        if count>(usable-8)//4: break
        free.update(int.from_bytes(raw[base+8+i*4:base+12+i*4],'big') for i in range(count))
        trunk=int.from_bytes(raw[base:base+4],'big')
    for page in range(1,pages+1):
        if page in free: continue
        base=(page-1)*size; start=base+(100 if page==1 else 0)
        if raw[start] != 13: continue
        count=int.from_bytes(raw[start+3:start+5],'big')
        if count>(usable-8)//2: continue
        for i in range(count):
            try:
                offset=int.from_bytes(raw[start+8+i*2:start+10+i*2],'big')
                if offset < (100 if page==1 else 0)+8+2*count or offset>=usable: continue
                length, pos=varint(raw,base+offset); _,pos=varint(raw,pos)
                if length>64*1024*1024: continue
                local=length
                if length>usable-35:
                    minimum=((usable-12)*32//255)-23
                    local=minimum+(length-minimum)%(usable-4)
                    if local>usable-35: local=minimum
                if pos+local>base+usable: continue
                payload=raw[pos:pos+local]; visited={page}
                overflow=int.from_bytes(raw[pos+local:pos+local+4],'big') if local<length else 0
                while len(payload)<length:
                    if not 1<=overflow<=pages or overflow in visited: raise ValueError('invalid overflow')
                    visited.add(overflow); off=(overflow-1)*size
                    payload+=raw[off+4:off+4+min(usable-4,length-len(payload))]
                    overflow=int.from_bytes(raw[off:off+4],'big')
                row=record(payload,encoding)
                for table in ('sessions','calls'):
                    if valid_row(table,row): yield table,tuple(row),page
            except (ValueError,IndexError,UnicodeError,struct.error): continue

def recover(source, target, exports=()):
    source,target=Path(source),Path(target)
    if not source.is_file(): raise FileNotFoundError(source)
    target.parent.mkdir(parents=True,exist_ok=True)
    with target.open('xb'): pass  # refuse overwrite, including the source
    collected={'sessions':{},'calls':{}}; errors=[]; totals={}; origins=[]; conflicts=0
    def add(table,row,origin):
        nonlocal conflicts
        if not valid_row(table,row): return
        sid=row[0]; previous=collected[table].get(sid)
        if previous and previous != tuple(row): conflicts+=1; return
        collected[table][sid]=tuple(row)
    try:
        con=sqlite3.connect(f'{source.resolve().as_uri()}?mode=ro',uri=True)
        try:
            for table in collected:
                totals[table]=None
                try:
                    for row in con.execute(f'SELECT * FROM {table} NOT INDEXED'): add(table,row,'table')
                    totals[table]=len(collected[table])
                except sqlite3.DatabaseError as exc: errors.append(f'{table}: {exc}')
        finally: con.close()
        wal=Path(str(source)+'-wal')
        if errors and not (wal.exists() and wal.stat().st_size):
            for table,row,page in leaf_rows(source): add(table,row,'leaf')
        elif errors:
            errors.append('raw leaf scan skipped: nonempty WAL requires a coherent database snapshot')
        origins.append({'path':str(source),'sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'kind':'database'})
        pending=source.parent/'history-pending'
        candidates=list(exports)+([pending] if pending.is_dir() and pending not in exports else [])
        expanded=[file for path in candidates for file in (sorted(Path(path).glob('*.json')) if Path(path).is_dir() else [Path(path)])]
        for path in expanded:
            path=Path(path); rows=json.loads(path.read_text(encoding='utf-8-sig'))
            if isinstance(rows,dict) and rows.get('table') in collected:
                table=rows['table'];item=rows.get('data') or {}
                row=(item.get('id'),item.get('created'),json.dumps(item,ensure_ascii=False)) if table=='sessions' else (item.get('id'),item.get('session_id'),item.get('created'),json.dumps(item,ensure_ascii=False))
                if not valid_row(table,row): raise ValueError('无效的应急记录：'+str(path))
                add(table,row,'pending')
                origins.append({'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'kind':'pending'})
                continue
            if not isinstance(rows,list): raise ValueError('历史详情导出必须是会话数组')
            added=0
            for item in rows:
                if not isinstance(item,dict) or not isinstance(item.get('created'),(int,float)) or not item.get('id'): continue
                if item['id'] in collected['sessions']: continue
                # Preserve recorded fields, never manufacture missing request/receiver evidence.
                add('sessions',(item['id'],item['created'],json.dumps(item,ensure_ascii=False)),'export'); added+=1
            origins.append({'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'kind':'export','added':added})
        dst=sqlite3.connect(target)
        try:
            dst.executescript(SCHEMA)
            for table, rows in collected.items():
                dst.executemany(f'INSERT INTO {table} VALUES({",".join("?"*(3 if table=="sessions" else 4))})',rows.values())
            dst.commit(); checked=dst.execute('PRAGMA integrity_check').fetchall()
            if checked != [('ok',)]: raise RuntimeError('恢复库完整性失败')
        finally: dst.close()
        result={'source':str(source),'target':str(target),'totals':totals,
                'recovered':{k:len(v) for k,v in collected.items()},'lost':{k:None for k in collected},
                'quick_check':'ok','errors':errors,'error_count':len(errors),'conflicts':conflicts,'origins':origins,
                'note':'损坏库的完整数量未知；仅恢复通过字段校验的行，未推造缺失字段。'}
        target.with_suffix(target.suffix+'.recovery.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        return result
    except Exception:
        # Keep failed recovery artifacts for inspection; never touch the source.
        raise

def restore(source, root):
    from .native import SingleInstance
    source,root=Path(source).resolve(),Path(root)
    target=root/'history.sqlite3'
    if source==target.resolve(): raise ValueError('恢复源不能是当前库')
    lease=SingleInstance(root)
    try:
        if lease.existing: raise ValueError('先停止桌面和核心；禁止在线替换历史库')
        con=sqlite3.connect(f'{source.as_uri()}?mode=ro',uri=True)
        try:
            if con.execute('PRAGMA integrity_check').fetchall()!=[('ok',)]: raise ValueError('恢复源不完整')
            counts={t:con.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] for t in ('sessions','calls')}
            if not counts['sessions']: raise ValueError('恢复库无会话；拒绝替换')
            folder=root/'backups'/('history-restore-'+str(time.time_ns()));folder.mkdir(parents=True)
            files=[]
            for suffix in ('','-wal','-shm'):
                old=Path(str(target)+suffix)
                if old.exists():
                    copied=folder/old.name;shutil.copy2(old,copied)
                    if copied.read_bytes()!=old.read_bytes(): raise RuntimeError('原库备份不匹配')
                    files.append({'path':str(copied),'sha256':hashlib.sha256(copied.read_bytes()).hexdigest()})
            staged=folder/'validated.sqlite3'
            dest=sqlite3.connect(staged)
            try: con.backup(dest)
            finally: dest.close()
        finally: con.close()
        # With the core lease held, move sidecars into the preserved backup before replace.
        for suffix in ('-wal','-shm'):
            old=Path(str(target)+suffix)
            if old.exists(): old.replace(folder/(old.name+'.inactive'))
        shutil.copy2(staged,folder/'restored-copy.sqlite3')
        os.replace(staged,target)
        result={'ok':True,'source':str(source),'target':str(target),'backup':str(folder),'files':files,**counts}
        (folder/'manifest.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        return result
    finally: lease.close()
