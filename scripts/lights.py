"""冻结版收盘决策。只读取当日及更早的信息，未来的冲击标签不在本模块内计算。"""
import numpy as np
import pandas as pd
from data_cn import FIRST, require, validate_calendar

WEIGHTS = dict(draw=25, spread=25, crowd=15, size=15, credit=10, value=10)
NAMES = dict(draw='20 日回撤',spread='5 日大小盘收益差',crowd='成交额集中度抬升',
             size='SIZE 三日收益',credit='融资余额五日变化',value='相对市净率')
TARGET = {'红':0.,'黄':.5,'绿':1.}


def historical_rank(x):
    # 60 个交易日的历史分布不含今日，缺失值不计入分母。
    def rank(a):
        past = a[:-1]
        past = past[np.isfinite(past)]
        if not np.isfinite(a[-1]) or len(past)<40:
            return np.nan
        return np.mean(past<=a[-1])
    return x.rolling(61,min_periods=41).apply(rank,raw=True)


def coverage(n, floor):
    ref=n.shift(1).rolling(20,min_periods=5).median()
    return n.ge(floor) & (ref.isna() | n.ge(.85*ref))


def features(panel):
    require(panel.index.is_monotonic_increasing and panel.index.is_unique,'输入日期须严格升序')
    require('20231229' in panel.index and FIRST in panel.index,'缺少 2023 年末基准日或样本外首日')
    validate_calendar(panel)
    p=panel.drop(columns='next_trade_date').astype(float).replace([np.inf,-np.inf],np.nan)
    s=p.idx_s.where(p.idx_s>0)
    b=p.idx_b.where(p.idx_b>0)
    valid_stock=coverage(p.n_stock,3000) & p.concentration.between(.05,1) & (p.amount>0)
    conc=p.concentration.where(valid_stock)
    valid_margin=coverage(p.n_margin,1000) & (p.margin>0)
    margin=p.margin.where(valid_margin)
    size=p['size'].where(p['size'].abs()<.5)
    pb=(p.pb_s/p.pb_b).where((p.pb_s>0)&(p.pb_b>0))
    out=pd.DataFrame(index=p.index)
    out['next_trade_date']=panel.next_trade_date.astype(str)
    out['lag_date']=p.index.to_series().shift()
    out['loss20']=1-s/s.rolling(20).max()
    out['rel5']=s/s.shift(5)-b/b.shift(5)
    out['ret1']=s/s.shift()-1
    out['rel1']=out.ret1-(b/b.shift()-1)
    out['n_stock']=p.n_stock
    out['n_top']=p.n_top
    out['concentration']=conc
    out['concentration_change']=conc-conc.shift().rolling(20).mean()
    out['size3']=size.rolling(3).sum().shift()
    out['size_rank']=historical_rank(out.size3)
    out['n_margin_lag']=p.n_margin.shift()
    out['margin5']=(margin/margin.shift(5)-1).shift()
    out['pb_ratio']=pb.shift()
    out['pb_rank']=historical_rank(out.pb_ratio)
    out['draw_pts']=np.select([out.loss20>=.06,out.loss20>=.03],[25,15],0)
    out['spread_pts']=np.select([out.rel5<=-.03,out.rel5<=-.015],[25,15],0)
    c=out.concentration_change
    out['crowd_pts']=np.select([c>=.04,c>=.02],[15,8],0)
    rank=out.size_rank.where(out.size3>0)
    out['size_pts']=np.select([rank>=.90,rank>=.75],[15,8],0)
    out['credit_pts']=np.select([out.margin5<=-.015,out.margin5<=-.005],[10,5],0)
    out['value_pts']=np.select([out.pb_rank>=.8,out.pb_rank>=.6],[10,5],0)
    out['price_ready']=s.rolling(20).count().eq(20)&b.rolling(6).count().eq(6)
    out['crowd_ready']=c.notna()
    out['size_ready']=out.size_rank.notna()
    out['credit_ready']=out.margin5.notna()
    out['value_ready']=out.pb_rank.notna()
    out['available']=(50*out.price_ready+15*out.crowd_ready+15*out.size_ready+
                      10*out.credit_ready+10*out.value_ready)
    return out


def decide(f,omit=()):
    """omit 仅用于锁定同一日历上的贡献诊断，不放宽数据质量检查。"""
    out=f.copy()
    out['score']=out[[k+'_pts' for k in WEIGHTS if k not in omit]].sum(axis=1)
    state,clear='绿',0
    history=[]
    for t,r in out.iterrows():
        fall=(r.loss20>=.08 and r.rel5<=-.02)
        shock=r.ret1<=-.05 and r.rel1<=-.02
        red=fall or shock or r.score>=60
        yellow=r.score>=35 or (r.loss20>=.05 and r.rel5<0)
        parts=[NAMES[k]+'+'+str(int(r[k+'_pts'])) for k in WEIGHTS if k not in omit and r[k+'_pts']>0]
        missing=[name for k,name in [('price','指数'),('crowd','成交额'),('size','SIZE'),('credit','融资'),('value','估值分位')]
                 if not r[k+'_ready']]
        ready=r.price_ready and r.crowd_ready and (r.size_ready or r.credit_ready)
        if not ready:
            clear=0
            light='灰'
            reason='关键输入不足，暂停调仓'
        else:
            if red:
                state,clear='红',0
                reason='当日急跌且落后大盘' if shock else ('回撤与相对弱势同时越线' if fall else '温度达到 60 分')
            elif yellow:
                clear=0
                if state!='红':
                    state='黄'
                    reason='温度达到 35 分' if r.score>=35 else '回撤达 5% 且跑输大盘'
                else:
                    reason='仍有黄灯触发，维持红灯'
            elif state=='绿':
                clear=0
                reason='未触发防御条件'
            elif not (r.size_ready and r.credit_ready):
                clear=0
                reason='两融或 SIZE 信号缺失，暂停恢复'
            elif state=='红':
                clear+=1
                reason=f'解除红黄触发 {clear}/2 日'
                if clear>=2:
                    state,clear='黄',0
                    reason+='，转黄'
            elif r.score<25:
                clear+=1
                reason=f'低于 25 分且无触发 {clear}/3 日'
                if clear>=3:
                    state,clear='绿',0
                    reason+='，转绿'
            else:
                clear=0
                reason='温度尚未低于 25 分，维持黄灯'
            light=state
        history.append((light,clear,TARGET.get(light,np.nan),reason,'、'.join(parts),'、'.join(missing)))
    out[['light','clear_days','target_small','trigger','drivers','missing']]=pd.DataFrame(history,index=out.index)
    out.loc[out.light=='灰','score']=np.nan
    return out


def trade_panel(panel,lights):
    prices=panel.filter(regex='^[sb]_')
    return prices.join(lights[['light','score']])
