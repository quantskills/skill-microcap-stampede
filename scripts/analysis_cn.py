"""固定历史留出、诊断和盘后执行卡。回测标签不传给决策器。"""
import math
import numpy as np
import pandas as pd

from data_cn import FIRST,CUTOFF,ETFS,require
from ledger import simulate,summarize,red_windows,episodes
from lights import WEIGHTS,NAMES,decide,features,trade_panel

STRATEGIES={'hold':'小盘持有','switch':'风险灯切换','half':'各半持有','cost30':'每腿 30 bp','late':'晚一天开盘',
            'price':'仅两项价格','no_crowd':'去成交集中度','no_credit':'去融资','no_size':'去 SIZE','no_value':'去估值'}
TESTS={'price':('crowd','size','credit','value'),'no_crowd':('crowd',),'no_credit':('credit',),
       'no_size':('size',),'no_value':('value',)}
RULES={'红':'须连续 2 个有效日不再触发红黄才回到各半，随后按黄灯规则恢复。',
       '黄':'须连续 3 个有效日无触发且温度低于 25 分才恢复全小盘。再触红则全切大盘。',
       '绿':'继续监测。温度达 35 分或回撤达 5% 且五日跑输大盘时转黄，红灯优先。',
       '灰':'暂停变动，补齐行情后重算。不可据此恢复小盘。'}


def safe_num(v):
    return float(v) if pd.notna(v) and math.isfinite(float(v)) else None


def latest(lights,book,capital=None,current_small=None):
    r=lights.iloc[-1]
    last=book.iloc[-1]
    model=current_small is None
    held=float(last.s_weight) if model else float(current_small)/100
    target=safe_num(r.target_small)
    delta=None
    paused=target is None
    if target is None:
        action='数据不足，维持原持仓，不发送交易指令'
    else:
        delta=target-held if not model or target!=last.target else 0.
        if delta>1e-6 and not (r.size_ready and r.credit_ready):
            delta=0.
            paused=True
            action='两融或 SIZE 缺项，暂停增加小盘。灯号目标仅供参考，维持实际仓位'
        elif abs(delta)<1e-6:
            action='保持当前仓位，不调仓' if not model else '维持已成交档位，不因价格漂移每日再平衡'
        else:
            sell,buy=ETFS if delta<0 else ETFS[::-1]
            action=f'减持 {sell}，转入 {buy}，约占策略资金 {abs(delta):.2%}'
            if capital is not None:
                action+=f'（换出估算 {abs(delta)*capital:,.0f} 元，买入以实际卖出净款为限）'
    return dict(as_of=lights.index[-1],next_session=r.next_trade_date,lag_date=r.lag_date,
                light=r.light,score=safe_num(r.score),available=int(r.available),trigger=r.trigger,
                drivers=r.drivers or '无分项加分',missing=r.missing or '无',
                recovery=RULES[r.light],clear_days=int(r.clear_days),basis='模型账户' if model else '输入持仓',
                held_small=held,previous_target=float(last.target) if model else None,
                target_small=target,target_large=None if target is None else 1-target,
                delta_small=delta,capital=capital,action=action,paused=paused,
                breakdown={k:dict(label=NAMES[k],points=int(r[k+'_pts']),max=w) for k,w in WEIGHTS.items()},
                readings={k:safe_num(r[k]) for k in ['loss20','rel5','ret1','rel1','n_stock','n_top','concentration',
                                                     'concentration_change','size3','size_rank','n_margin_lag',
                                                     'margin5','pb_ratio','pb_rank']})


def windows(books):
    thru=min(CUTOFF,books['switch'].index[-1])
    span={'留出全段':(FIRST,thru),'年初冲击':(FIRST,'20240208'),'节后反弹':('20240219','20240315'),
          '九月反弹':('20240924','20241014')}
    for year in range(2024, int(thru[:4])+1):
        span[str(year)]=(str(year)+'0101',min(thru,str(year)+'1231'))
    if books['switch'].index[-1]>CUTOFF:
        span['冻结后追加']=('20261229',books['switch'].index[-1])
    rows=[]
    for name,(a,b) in span.items():
        if a>books['switch'].index[-1] or b>books['switch'].index[-1]:
            continue
        for rule,book in books.items():
            stats=summarize(book,a,b)
            if rule=='hold':
                ref=stats
            rows.append(dict(window=name,rule=rule,label=STRATEGIES[rule],**stats,
                       net_delta=stats['return']-ref['return'],mdd_saved=stats['mdd']-ref['mdd']))
    return pd.DataFrame(rows)


def event_stats(red,trips):
    mature=red[red.status.isin(['命中','误报'])]
    false=mature[mature.status.eq('误报')]
    closed=trips[trips.status.eq('已恢复')]
    return dict(entries=len(red),evaluated=len(mature),hits=len(mature)-len(false),false=len(false),
                false_rate=len(false)/len(mature) if len(mature) else None,
                censored=int(red.status.eq('待观察').sum()),overlap=int(red.status.eq('重叠剔除').sum()),
                cancelled=int(red.status.eq('受阻撤销').sum()),blocked=int(red.blocked.sum()),
                false_cost_count=int((false.missed>0).sum()),mean_false_cost=safe_num(false.missed.mean()),
                worst_false_cost=safe_num(false.missed.max()),closed=len(closed),
                unfinished=len(trips)-len(closed),won=int((closed.excess>0).sum()),lost=int((closed.excess<0).sum()),
                avg_excess=safe_num(closed.excess.mean()),worst_excess=safe_num(closed.excess.min()))


def evaluate(panel, mode, capital=None,current_small=None):
    f=features(panel)
    lights=decide(f)
    p=trade_panel(panel,lights)
    main=simulate(p)
    history=lights.loc[FIRST:]
    today=latest(history,main,capital,current_small)
    scope=history.loc[:CUTOFF]
    stats={'mode':mode,'today':today,'coverage':{
           'first':scope.index[0],'last':scope.index[-1],'days':len(scope),
           'lights':{x:int(scope.light.eq(x).sum()) for x in '红黄绿灰'},
           'usable_days':{k:int(scope[k+'_ready'].sum()) for k in ('price','crowd','credit','size','value')},
           'min_stocks':safe_num(scope.n_stock.min()),'min_margin':safe_num(scope.n_margin_lag.min())}}
    tables={'signals':lights.loc['20231229':],'trades':main[main.trade|main.blocked]}
    from review import trial_lights,context,diagnostic,forward
    shadow=trial_lights(panel,lights)
    stats['context']=context(panel,lights,shadow)
    if mode=='daily':
        return stats,tables
    books={'hold':simulate(p,rule='hold'),'switch':main,'half':simulate(p,rule='half'),
           'cost30':simulate(p,bps=30),'late':simulate(p,delay=2)}
    for key,omit in TESTS.items():
        books[key]=simulate(trade_panel(panel,decide(f,omit)))
    require(np.allclose(books['hold'].nav,main.base_nav,rtol=1e-12,atol=1e-12),'小盘基准复核失败')
    win=windows(books)
    frozen=main.loc[:CUTOFF]
    warm=lights.loc[lights.index<'20231229']
    observed=warm.loc[warm.light!='灰','light']
    prior=observed.iloc[-1] if len(observed) else None
    red=red_windows(frozen,prior_light=prior)
    carry=red_windows(frozen)
    tables['warmup']=warm.reset_index()
    tables['red_including_initial']=carry
    trips=episodes(frozen)
    stats['events']=event_stats(red,trips)
    stats['initial_continuation']=bool(prior=='红' and lights.at['20231229','light']=='红')
    stats['events_including_initial']=event_stats(carry,trips)
    stats['comparison']=win.to_dict('records')
    sw=win.loc[win.rule=='switch'].set_index('window')
    full=sw.loc['留出全段']
    if history.index[-1]<CUTOFF:
        verdict='留出期尚未完整，仅展示截至指定日的历史回放。'
    elif sw.loc['年初冲击','mdd_saved']<=0:
        verdict='主检验失败，2024 年初压力窗最大回撤未改善。'
    elif full.mdd_saved>0 and full.net_delta>=0:
        verdict='本样本达到预设条件。压力窗和全段回撤均收窄，全段净收益未低于小盘持有。'
    else:
        failed=[]
        if full.net_delta<0:
            failed.append('全段净收益落后')
        if full.mdd_saved<=0:
            failed.append('全段回撤未改善')
        verdict='年初冲击期回撤收窄，但'+'、'.join(failed)+'，未通过全部预设条件。'
    stats['verdict']=verdict
    nav=pd.concat([b.nav.rename(k) for k,b in books.items()],axis=1)
    tables.update(ledger=main,nav=nav,windows=win,red_windows=red,episodes=trips)
    stats['diagnostics'],extra=diagnostic(panel,lights,books,shadow)
    tables.update(extra)
    if panel.index[-1]>CUTOFF:
        tables['forward']=forward(panel,lights,main,shadow,nav)
    return stats,tables
