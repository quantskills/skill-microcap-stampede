"""独立压力对照。只留日级汇总，不用当日涨跌选择微盘，也不以这些结果定仓。"""
from __future__ import annotations
import io
import json
from pathlib import Path

import numpy as np
import pandas as pd

from data_cn import A, FIRST, QualityError, atomic, canonical, require, safe_call, sha, stamp

AUDIT_DAYS = ('20240205', '20240416', '20241009', '20250407', '20260717', '20260819', '20261228')
N = 400
FIELDS = ['market_cap','close','volume']


def universe(raw):
    require(isinstance(raw,pd.DataFrame) and not raw.empty,'市值截面无数据')
    a=raw.loc[raw.symbol.str.match(A,na=False)].copy()
    a.date=a.date.astype(str).str.replace('-','',regex=False).str[:8]
    require(not a.duplicated(['date','symbol']).any(),'微盘对照证券日重复')
    for k in FIELDS:
        a[k]=pd.to_numeric(a[k],errors='coerce').replace([np.inf,-np.inf],np.nan)
    return {d:part.set_index('symbol') for d,part in a.groupby('date',sort=True)}


def cohort(before,now):
    eligible=before[(before.market_cap>0)&(before.close>0)].sort_index()
    require(len(eligible)>=3000,'市值有效样本不足 3000 只')
    chosen=eligible.nsmallest(N,'market_cap',keep='first')
    held=now.reindex(chosen.index)
    ret=(held.close/chosen.close-1).where((held.volume>0)&(held.close>0)).dropna()
    valid=len(ret)>=.95*N
    return dict(mc_universe=len(eligible),mc_count=len(ret),mc_missing=N-len(ret),
                mc_mean=ret.mean() if valid else np.nan,
                mc_median=ret.median() if valid else np.nan,
                mc_tail=(ret<=-.05).mean() if valid else np.nan),chosen.index


def limits(raw,symbols,date):
    require(isinstance(raw,pd.DataFrame) and not raw.empty,'个股原价无数据')
    require(raw.date.astype(str).str.replace('-','',regex=False).eq(date).all(),'原价日期不符')
    require(raw.symbol.is_unique,'原价证券重复')
    a=raw.set_index('symbol').reindex(symbols)
    valid=(a.volume>0)&(a.open>0)&(a.close>0)&(a.high>0)&(a.limit_down>0)
    x=a.loc[valid]
    return dict(mc_limit_n=int(valid.sum()),mc_limit_open=int((x.open<=x.limit_down+1e-8).sum()),
                mc_limit_close=int((x.close<=x.limit_down+1e-8).sum()),
                mc_limit_all=int((x.high<=x.limit_down+1e-8).sum()))


def fetch(api,ver,days,prev,progress):
    params=dict(type='stock',start_date=prev,end_date=days[-1],factors=FIELDS)
    if progress:
        print('PandaData get_factor',prev,days[-1],flush=True)
    raw=safe_call(api.get_factor,**params)
    groups=universe(raw)
    require(set(groups)<=set([prev,*days]),'市值截面日期越界')
    entries=[dict(fn='get_factor',sdk=ver,params=params,rows=len(raw),fetched_at=stamp())]
    rows=[]
    for t in days:
        if prev not in groups or t not in groups:
            rows.append(dict(date=t,mc_count=0,mc_missing=N))
            prev=t
            continue
        info,symbols=cohort(groups[prev],groups[t])
        if t in AUDIT_DAYS:
            opts=dict(start_date=t,end_date=t,st=True,
                      fields=['symbol','date','open','high','close','volume','limit_down'])
            try:
                daily=safe_call(api.get_stock_daily,**opts)
                info.update(limits(daily,symbols,t))
                entries.append(dict(fn='get_stock_daily',sdk=ver,params=opts,
                                     rows=len(daily),fetched_at=stamp()))
            except (QualityError,KeyError,AttributeError,ValueError):
                entries.append(dict(fn='get_stock_daily',sdk=ver,params=opts,unavailable=True))
        rows.append(dict(date=t,**info))
        prev=t
    return pd.DataFrame(rows).set_index('date'),entries


def augment(api,ver,root,calendar,progress=True):
    root=Path(root)/'micro-v1'
    root.mkdir(exist_ok=True,parents=True)
    dates=calendar[1:][calendar[1:]>=FIRST]
    frames=[]
    calls=[]
    blocks=dates.to_series().groupby(pd.to_datetime(dates).to_period('Q'))
    def read(part):
        prev=calendar[calendar.get_loc(part[0])-1]
        name=root/f'{ver}-{prev}-{part[-1]}.json'
        cached=name.is_file() and part[-1]!=dates[-1]
        if cached:
            batch=json.loads(name.read_text(encoding='utf-8'))
            require(sha(batch['csv'].encode())==batch['sha256'],'微盘对照缓存损坏')
            result=pd.read_csv(io.StringIO(batch['csv']),dtype={'date':str},index_col='date',float_precision='round_trip')
            require(result.index.tolist()==part,'微盘对照缓存日期不符')
            if 'mc_mean' not in result or result.mc_count.eq(0).any() or any(q.get('unavailable') for q in batch['calls']):
                cached=False
        if not cached:
            try:
                result,records=fetch(api,ver,part,prev,progress)
            except QualityError as exc:
                if ('600003' in str(exc) or '[SLOW]' in str(exc)) and len(part)>8:
                    mid=len(part)//2
                    read(part[:mid])
                    read(part[mid:])
                    return
                raise
            payload=canonical(result)
            batch=dict(csv=payload.decode(),calls=records,sha256=sha(payload))
            atomic(name,json.dumps(batch,ensure_ascii=False).encode())
            result=pd.read_csv(io.BytesIO(payload),dtype={'date':str},index_col='date',float_precision='round_trip')
        calls.append(dict(start=part[0],end=part[-1],cache_hit=cached,calls=batch['calls'],sha256=batch['sha256']))
        frames.append(result)
    for _,part in blocks:
        read(list(part))
    result=pd.concat(frames)
    require(result.index.equals(dates),'微盘对照日历不一致')
    return result,calls
