"""PandaData 国内 SDK。缓存只存指数、基金和横截面聚合，不存账号或逐股行情。"""
from __future__ import annotations
import contextlib
import hashlib
import io
import json
import logging
import os
import re
import signal
import threading
import time
import uuid
from datetime import datetime, timezone, timedelta
from importlib.metadata import version
from pathlib import Path

import numpy as np
import pandas as pd

CN = timezone(timedelta(hours=8))
START = '20230814'
FIRST = '20240102'
CUTOFF = '20261228'
ETFS = ['563300.SH', '510300.SH']
INDEX = ['932000.CSI', '000300.SH']
PBI = ['000852.SH', '000300.SH']
FUND_FIELDS = ['open', 'close', 'volume', 'amount', 'limit_up', 'limit_down', 'cum_adj_factor']
A = r'^(?:(?:60|68)\d{4}\.SH|(?:00|30)\d{4}\.SZ)$'
CALLS = {
 'calendar': ('get_trade_cal', dict(exchange='SH', is_trading_day=1)),
 'index': ('get_index_daily',dict(symbol=INDEX,fields=['date','symbol','close'])),
 'fund': ('get_fund_daily',dict(symbol=ETFS,fields=['date','symbol']+FUND_FIELDS)),
 'valuation': ('get_index_indicator',dict(symbol=PBI,fields=['date','symbol','pb_lf'])),
 'size': ('get_factor_style_return',dict(factor='SIZE')),
 'stock': ('get_stock_daily_pre',dict(st=True,fields=['date','symbol','amount'])),
 'margin': ('get_margin',dict(margin_type='cash',fields=['date','symbol','margin_balance'])),
}


class QualityError(ValueError):
    pass


def stamp():
    return datetime.now(CN).isoformat(timespec='seconds')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(df):
    return df.to_csv(index=True, index_label='date', float_format='%.15g', lineterminator='\n').encode()


class _SlowBatch(BaseException):
    """中断 SDK 内部的长时间读取和内层重试。"""


@contextlib.contextmanager
def deadline():
    if (not hasattr(signal,'SIGALRM') or threading.current_thread() is not threading.main_thread()
            or signal.getitimer(signal.ITIMER_REAL)[0]):
        yield
        return
    def abort(*_):
        raise _SlowBatch
    old=signal.signal(signal.SIGALRM,abort)
    try:
        signal.alarm(60)
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM,old)


def safe_call(fun, **params):
    # SDK 的异常及原始日志可能带请求信息，只公开接口名与状态码。
    level = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        for attempt in range(3):
            try:
                with deadline(), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    return fun(**params)
            except _SlowBatch:
                # 瞬时超时重试一次，失败才交给外层分块或停止。禁止拿旧日历顶替。
                if attempt == 0 and fun.__name__ != 'init_token':
                    time.sleep(2)
                    continue
                raise QualityError(f'{fun.__name__} [SLOW] 单批超时') from None
            except Exception as exc:
                code = re.search(r'\b[1-6]\d{5}\b', str(exc))
                kind = code.group() if code else type(exc).__name__
                hint = {'500009':'当日流量不足，保留缓存，额度恢复后续跑',
                        '600003':'查询结果过大或当前套餐受限',
                        'PermissionError':'请将独立 Python 虚拟环境建在会话工作区内，确保 SDK 的登录缓存可写',
                        '100008':'日期范围不支持','100002':'参数或字段不支持'}.get(kind,'请检查 SDK、网络或登录权限')
                if code or attempt == 2 or fun.__name__ == 'init_token':
                    raise QualityError(f'{fun.__name__} [{kind}] {hint}') from None
                time.sleep(2**attempt)
    finally:
        logging.disable(level)


def connect():
    import panda_data as api
    ver = version('panda-data')
    if tuple(int(x) for x in re.findall(r'\d+',ver)[:3]) < (1,0,7):
        raise QualityError('需要国内 panda-data >= 1.0.7')
    path = Path(os.getenv('PANDA_CREDENTIAL_FILE','~/.pandadata/pandadata.env')).expanduser()
    conf = {}
    if path.is_file():
        for line in path.read_text(encoding='utf-8').splitlines():
            k, _, v = line.strip().partition('=')
            if k in ('DEFAULT_USERNAME','DEFAULT_PASSWORD'):
                conf[k] = v.strip().strip('"').strip("'")
    user = os.getenv('PANDA_USERNAME') or conf.get('DEFAULT_USERNAME')
    password = os.getenv('PANDA_PASSWORD') or conf.get('DEFAULT_PASSWORD')
    if not (user and password):
        raise QualityError('请在运行环境配置 PandaData 双变量，或提供只读的 pandadata.env 路径。切勿把凭证填入会话。')
    safe_call(api.init_token,username=user,password=password)
    return api, ver


def require(ok, msg):
    if not ok:
        raise QualityError(msg)


def validate_calendar(cal):
    require(cal.index.is_unique and cal.index.is_monotonic_increasing and len(cal)>0,'交易日历无效')
    nxt=cal.next_trade_date.astype(str)
    require(nxt.str.fullmatch(r'[0-9]{8}').all() and
            pd.to_datetime(nxt,format='%Y%m%d',errors='coerce').notna().all() and
            (nxt.values>cal.index.values).all(),'缺少有效的下一交易日，请核实日历后再生成计划')
    require((nxt.values[:-1]==cal.index[1:]).all(),'交易日历有缺口')


def numeric(series):
    return pd.to_numeric(series,errors='coerce').replace([np.inf,-np.inf],np.nan)


def normalize(key, raw, audit=None):
    """逐批压缩。沪深 A 包括 ST，不把两融 ETF 计入融资余额。"""
    if not isinstance(raw,pd.DataFrame) or raw.empty:
        if key=='valuation':
            return pd.DataFrame(columns=['pb_s','pb_b'],index=pd.Index([],name='date'))
        raise QualityError(f'{key} 查询为空，不能生成有效信号')
    d=raw.rename(columns={'nature_date':'date'}).copy()
    require('date' in d, f'{key} 缺交易日期')
    d['date']=d.date.astype(str).str.replace('-','',regex=False).str[:8]
    require(d.date.str.fullmatch(r'\d{8}').all(),f'{key} 日期格式错误')
    if key=='calendar':
        if 'is_trade' in d:
            d=d[numeric(d.is_trade)==1]
        require(not d.date.duplicated().any(), '交易日历重复')
        return d.set_index('date')[['next_trade_date']].astype(str).sort_index()
    if key=='size':
        col=next((k for k in ('dly_return','return') if k in d),None)
        require(col and 'factor' in d and d.factor.eq('SIZE').all() and not d.date.duplicated().any(),'SIZE 字段、代码或唯一性异常')
        return numeric(d.set_index('date')[col]).rename('size').to_frame().sort_index()
    require('symbol' in d,f'{key} 缺少 symbol')
    if key in ('stock','margin'):
        d=d[d.symbol.str.match(A,na=False)].copy()
        if key=='margin' and 'margin_type' in d:
            d=d[d.margin_type.eq('cash')]
        if key=='margin':
            repeats=d.duplicated(['date','symbol','margin_balance'])
            if audit is not None:
                audit['identical_margin_rows_removed']={str(day):int(n) for day,n in d.loc[repeats].groupby('date').size().items()}
            d=d.loc[~repeats]
    require(not d.duplicated(['date','symbol']).any(),f'{key} 证券日重复')
    if key in ('stock','margin'):
        field='amount' if key=='stock' else 'margin_balance'
        require(field in d, f'{key} 需要实际 {field}，禁止按价格乘成交量代填')
        d[field]=numeric(d[field])
        require(not (d[field]<0).any(),f'{key} 出现负值')
        result=[]
        for date,group in d.groupby('date',sort=True):
            values=group[field].dropna()
            if key=='stock':
                values=values[values>0]
                n=int(np.ceil(.05*len(values)))
                total=values.sum()
                result.append(dict(date=date,n_stock=len(values),n_top=n,amount=total,
                                   concentration=values.nlargest(n).sum()/total if total>0 else np.nan))
            else:
                result.append(dict(date=date,n_margin=len(values),margin=values.sum(min_count=1)))
        require(result, f'{key} 无沪深 A 股记录')
        return pd.DataFrame(result).set_index('date')
    names=CALLS[key][1]['symbol']
    require(d.symbol.isin(names).all(), f'{key} 代码与请求不符')
    frames=[]
    for label,name in zip(('s','b'),names):
        f=d[d.symbol==name].set_index('date')
        if key=='index':
            frames.append(numeric(f.close).rename('idx_'+label))
        elif key=='valuation':
            frames.append(numeric(f.pb_lf).rename('pb_'+label))
        else:
            frames.append(f[FUND_FIELDS].apply(numeric).add_prefix(label+'_'))
    return pd.concat(frames,axis=1).sort_index()


def atomic(path,data):
    tmp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    tmp.write_bytes(data)
    tmp.replace(path)


def spans(key, start, end):
    # 基金不跨自然年。横截面按月，结果超限由 query 二分。
    lo=pd.Timestamp(start)
    hi=pd.Timestamp(end)
    while lo<=hi:
        if key in ('stock','margin'):
            right=min(hi,lo+pd.offsets.MonthEnd(0))
        elif key=='fund':
            right=min(hi,pd.Timestamp(lo.year,12,31))
        else:
            right=min(hi,pd.Timestamp(lo.year+3,12,31))
        yield lo.strftime('%Y%m%d'),right.strftime('%Y%m%d')
        lo=right+pd.Timedelta(days=1)


def online(root, end, progress=True, mode="verify"):
    """缓存独立指纹。固定历史块命中直接复用，最近一个月按日续取。"""
    root=Path(root).expanduser().resolve()/'cn-v1'
    root.mkdir(exist_ok=True,parents=True)
    api,ver=connect()
    records=[]
    fresh=0
    def query(key,lo,hi,force=False):
        nonlocal fresh
        fn,kw=CALLS[key]
        params=dict(kw,start_date=lo,end_date=hi)
        tag=sha(json.dumps([fn,params,ver],sort_keys=True).encode())[:10]
        p=root/f'{key}-{lo}-{hi}-{tag}.json'
        if p.exists() and not force:
            batch=json.loads(p.read_text(encoding='utf8'))
            require(sha(batch['csv'].encode())==batch['meta']['sha256'],f'缓存指纹异常 {p.name}，请换用单独的缓存目录')
            hit=True
        else:
            if progress:
                print('PandaData',fn,lo,hi,flush=True)
            try:
                raw=safe_call(getattr(api,fn),**params)
            except QualityError as e:
                if ('600003' in str(e) or '[SLOW]' in str(e)) and (pd.Timestamp(hi)-pd.Timestamp(lo)).days>=5 and key in ('stock','margin','fund'):
                    a,b=pd.Timestamp(lo),pd.Timestamp(hi)
                    mid=a+pd.Timedelta(days=(b-a).days//2)
                    blocks=[(lo,mid.strftime('%Y%m%d')),((mid+pd.Timedelta(days=1)).strftime('%Y%m%d'),hi)]
                    return pd.concat([query(key,a,b,force) for a,b in blocks if len(cal.loc[a:b])])
                raise
            audit={}
            frame=normalize(key,raw,audit)
            require(((frame.index>=lo)&(frame.index<=hi)).all(), f'{key} 返回日期越界')
            payload=canonical(frame)
            batch=dict(csv=payload.decode(),meta=dict(sdk=ver,fn=fn,params=params,
                       fetched_at=stamp(),rows=len(raw),dates=len(frame),sha256=sha(payload),**audit))
            atomic(p,json.dumps(batch,ensure_ascii=False).encode())
            hit=False
            fresh+=1
        part=pd.read_csv(io.StringIO(batch['csv']),dtype={'date':str,'next_trade_date':str},
                         index_col='date',float_precision='round_trip')
        if hit and key in ('margin','stock','fund'):
            col={'stock':'n_stock','margin':'n_margin','fund':'s_close'}[key]
            valid=part.index[part[col].gt(0)]
            if not cal.loc[lo:hi].index.isin(valid).all():
                # 供方上一轮可能尚未提供末日数据，不允许不完整缓存延续到下一日。
                return query(key,lo,hi,True)
        records.append(dict(batch['meta'],cache_hit=hit))
        return part
    cal=pd.concat([query('calendar',a,b,True) for a,b in spans('calendar',START,end)])
    require(len(cal)>75 and cal.index[-1]>=FIRST and cal.index.is_unique and cal.index.is_monotonic_increasing,'日历不足或重复')
    validate_calendar(cal)
    last=cal.index[-1]
    require(str(cal.next_trade_date.iloc[-1])>end,'交易日历未到指定日')
    data=[cal]
    excluded={}
    for key in ('index','fund','size','valuation','stock','margin'):
        lo={'fund':'20231229','valuation':'20240101'}.get(key,START)
        hi=cal.index[-2] if key in ('margin','size','valuation') else last
        pieces=[]
        for a,b in spans(key,lo,hi):
            dates=cal.index[(cal.index>=a)&(cal.index<=b)]
            if not len(dates):
                continue
            # 在当前月优先续用上次已完成的块，只拉新增交易日。
            if key in ('stock','margin') and b==hi:
                previous=[x for x in root.glob(f'{key}-{a}-????????-*.json') if x.name.split('-')[2]<hi]
                if previous:
                    prev=max(x.name.split('-')[2] for x in previous)
                    pieces.append(query(key,a,prev))
                    new=dates[dates>prev]
                    if not len(new):
                        continue
                    a=new[0]
            pieces.append(query(key,a,b,b==hi))
        if not pieces and key=='valuation':
            pieces=[normalize(key,pd.DataFrame())]
        joined=pd.concat(pieces).sort_index()
        require(joined.index.is_unique,f'{key} 有重复日期')
        outside=joined.loc[~joined.index.isin(cal.index)]
        if not outside.empty:
            require(key=='margin' and outside.n_margin.eq(0).all() and outside.margin.isna().all(),
                    f'{key} 发现交易日历以外的非空观测')
            excluded[key]=outside.index.tolist()
            joined=joined.reindex(joined.index.intersection(cal.index))
        data.append(joined)
    frame=pd.concat(data,axis=1).reindex(cal.index)
    frame.index.name='date'
    provenance=dict(provider='PandaData CN',sdk=ver,requested=end,through=last,refreshes=fresh,
                    retrieved_at=stamp(),excluded_empty_nontrading_dates=excluded,calls=records)
    from microcap import augment
    try:
        # 微盘对照不参与出灯。日常模式只需上一交易日和当天，节省额度。
        dates=cal.index if mode=='verify' else cal.index[-2:]
        small,trace=augment(api,ver,root.parent,dates,progress)
        frame=frame.join(small)
        provenance['microcap']=dict(mode=mode,blocks=trace,valid_days=int(small.get('mc_mean',pd.Series(dtype=float)).notna().sum()))
    except (QualityError,ValueError,KeyError,AttributeError,TypeError,OSError) as exc:
        provenance['microcap']=dict(mode=mode,unavailable=True,failure=type(exc).__name__)
        if progress:
            print('微盘对照未能完成，灯号只反映 ETF 风格风险。')
    return frame,provenance


def datestr(value):
    now=datetime.now(CN)
    most_recent=(now.date() if now.hour>=18 else now.date()-timedelta(days=1)).strftime('%Y%m%d')
    if not value:
        return most_recent
    try:
        d=datetime.strptime(value.replace('-',''),'%Y%m%d').strftime('%Y%m%d')
    except ValueError:
        raise QualityError('日期请用 YYYY-MM-DD 或 YYYYMMDD') from None
    require(FIRST<=d<=most_recent,'仅支持 2024-01-02 起、北京时间 18 点后已收盘的日期')
    return d
