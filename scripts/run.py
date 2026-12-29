"""执行入口。数据缓存与报告均位于运行工作区，绝不向 Skill 安装目录写运行数据。"""
from __future__ import annotations
import argparse
import io
import json
import os
import platform
import sys
from pathlib import Path
from uuid import uuid4

import numpy as np
import pandas as pd

from analysis_cn import evaluate
from data_cn import QualityError, CUTOFF, atomic, canonical, datestr, online, require, sha, stamp
from reporting import markdown, webpage

ROOT=Path(__file__).resolve().parents[1]


def encoded(x):
    return (json.dumps(x,ensure_ascii=False,indent=2,allow_nan=False)+'\n').encode('utf8')


def digest_files(files,base):
    return {p.relative_to(base).as_posix():sha(p.read_bytes()) for p in sorted(files)}


def load_snapshot(folder,expected=None):
    root=Path(folder).expanduser()
    content=(root/'panel.csv').read_bytes()
    details=json.loads((root/'provenance.json').read_text(encoding='utf8'))
    require(details['provider']=='PandaData CN' and details['input_sha256']==sha(content),'快照内容与清单不符')
    require(expected is None or expected==sha(content),'与给定输入 SHA-256 不符')
    data=pd.read_csv(io.BytesIO(content),index_col='date',dtype={'date':str,'next_trade_date':str},float_precision='round_trip')
    require(details['through']==data.index[-1] and data.index[0]=='20230814','快照覆盖不符合规则')
    return data,details


def archive(panel,proof,cache):
    content=canonical(panel)
    proof['input_sha256']=sha(content)
    loc=cache/'snapshots'/(proof['through']+'-'+sha(content)[:16])
    loc.mkdir(parents=True,exist_ok=True)
    if (loc/'provenance.json').exists():
        load_snapshot(loc,proof['input_sha256'])
    else:
        atomic(loc/'panel.csv',content)
        atomic(loc/'provenance.json',encoded(proof))
    return loc


def save_results(out,mode,panel,proof,capital,current,replay):
    stats,tables=evaluate(panel,mode,capital,current)
    require(stats['coverage']['days']>=1,'留出窗为空')
    out=out.expanduser().resolve()
    require(out!=ROOT and not any(out==ROOT/x or ROOT/x in out.parents for x in
                                 ('scripts','references','tests','agents')),'请选择单独的结果目录')
    if out.exists() and any(out.iterdir()):
        out=out/(mode+'-'+proof['through']+'-'+uuid4().hex[:8])
    out.mkdir(parents=True,exist_ok=True)
    files={'report.json':encoded(stats),'report.md':markdown(stats,tables).encode('utf8'),
           'report.html':webpage(stats,tables).encode('utf8'),'sources.json':encoded(proof)}
    for k,t in tables.items():
        files[k+'.csv']=t.to_csv(index=k in ('signals','ledger','nav','trades'),float_format='%.12g',lineterminator='\n').encode('utf-8-sig')
    for name,content in files.items():
        atomic(out/name,content)
    meta=dict(task='TS20261207D2D556',timestamp_cn=stamp(),mode=mode,replay=replay,as_of=proof['through'],
              source=proof['provider'],input_sha256=proof['input_sha256'],sdk=proof['sdk'],
              software=dict(python=platform.python_version(),numpy=np.__version__,pandas=pd.__version__),
              parameters=dict(capital=capital,current_small_pct=current,cost_bp_per_side=10,delay_days=1,
                              holdout_start='20240102',holdout_end=CUTOFF),
              code_sha256=digest_files([*list((ROOT/'scripts').glob('*.py')),ROOT/'references/freeze.md',ROOT/'references/revision.md',ROOT/'SKILL.md'],ROOT),
              output_sha256={k:sha(v) for k,v in files.items()})
    atomic(out/'meta.json',encoded(meta))
    return stats,out


def main():
    parser=argparse.ArgumentParser(description='小微盘踩踏预警灯 · QuantStudio')
    parser.add_argument('--mode',choices=['daily','verify'],default='daily')
    parser.add_argument('--as-of',help='YYYY-MM-DD，北京时间，休市日回到此前最后交易日')
    parser.add_argument('--cache',type=Path,default=Path('stampede_cache'))
    parser.add_argument('--out',type=Path,default=Path('stampede_out'))
    parser.add_argument('--capital',type=float,help='本策略资金，人民币元')
    parser.add_argument('--current-small',type=float,help='已持有小盘占本策略资金百分数，如 75')
    parser.add_argument('--replay',type=Path,help='来自此前运行的快照目录，完全离线，使用其原始截止日')
    parser.add_argument('--expected-sha',help='用于核对快照输入的外部指纹')
    a=parser.parse_args()
    require(a.capital is None or np.isfinite(a.capital) and a.capital>0,'策略资金必须为正数')
    require(a.current_small is None or 0<=a.current_small<=100,'小盘仓位应为 0 到 100 的百分数')
    require(not a.expected_sha or a.replay,'--expected-sha 仅供 --replay 核对')
    require(not (a.as_of and a.replay),'快照按原截止日复现，请勿同时提供 --as-of')
    if a.replay:
        loc=a.replay.expanduser()
        panel,proof=load_snapshot(loc,a.expected_sha)
    else:
        cache=a.cache.expanduser().resolve()
        panel,proof=online(cache,datestr(a.as_of),mode=a.mode)
        loc=archive(panel,proof,cache)
        # 在线和复现以同一份精度标准化后的日表计算，避免读写舍入导致阈值翻转。
        panel,_=load_snapshot(loc,proof['input_sha256'])
    stats,out=save_results(a.out,a.mode,panel,proof,a.capital,a.current_small,bool(a.replay))
    d=stats['today']
    print(json.dumps(dict(mode=a.mode,output=str(out),snapshot=str(loc),as_of=d['as_of'],light=d['light'],
          action=d['action'],status='PAUSE' if d['paused'] else 'OK',replay=bool(a.replay)),ensure_ascii=False))


if __name__=='__main__':
    try:
        main()
    except (QualityError,ValueError,KeyError,OSError,ImportError) as exc:
        print(f'暂停出灯，不调仓。{type(exc).__name__} {exc}',file=sys.stderr)
        sys.exit(2)
