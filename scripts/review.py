"""诊断与事后提出的对照。此文件没有写入主信号的路径。"""
import numpy as np
import pandas as pd

from data_cn import CUTOFF, FIRST
from ledger import simulate, summarize
from lights import trade_panel

VARIANTS={'early':'R 提前回半仓','confirm':'E 突跌先半仓','both':'ER 两者同时',
          'watch':'黄灯只观察'}
SPANS={'留出全段':(FIRST,CUTOFF),'年初冲击':(FIRST,'20240208'),'节后反弹':('20240219','20240315'),
       '2024':(FIRST,'20241231'),'2025':('20250101','20251231'),'2026 至截止日':('20260101',CUTOFF),
       '近两年':('20250101',CUTOFF),'2026 年 7 月':('20260701','20260731'),
       '2026 年 8 月':('20260801','20260831'),'2026 年 7 至 8 月':('20260701','20260831')}


def trial_lights(panel,lights):
    # 所有条件以当天收盘为界。复核日历与交易受阻由相同的账本处理。
    change=panel.idx_s.pct_change(5,fill_method=None)
    good=(lights.rel5>0)&(change>0)&lights.credit_ready&lights.size_ready&lights.light.ne('灰')
    confirmed=good & good.shift(1,fill_value=False)
    red=lights.light.eq('红')
    prior=lights.light.mask(lights.light.eq('灰')).ffill().shift()
    sudden=red&prior.eq('绿')
    early=red&confirmed
    watch=[]
    active=False
    for item in lights.light:
        if item=='红':
            active=True
        elif item=='绿':
            active=False
        watch.append('绿' if item=='黄' and not active else item)
    sudden=sudden & lights.credit_ready & lights.size_ready
    return pd.DataFrame({'early':lights.light.mask(early,'黄'),
            'confirm':lights.light.mask(sudden,'黄'),'both':lights.light.mask(sudden|early,'黄'),
            'watch':watch},index=lights.index)


def context(panel,lights,shadow):
    t=panel.index[-1]
    valid=panel.loc[t]
    def item(key):
        v=valid.get(key)
        return None if pd.isna(v) else float(v)
    idx=panel.idx_s.pct_change(5,fill_method=None).iloc[-1]
    rel=lights.at[t,'rel5']
    low=lights.at[t,'light']
    early=low=='红' and shadow.at[t,'early']=='黄'
    sudden=low=='红' and shadow.at[t,'confirm']=='黄'
    micro=item('mc_mean')
    if low=='灰':
        note='行情缺口，暂停换仓和恢复。'
    elif early:
        note='小盘连续两日的五日收益为正且跑赢大盘。原灯仍红，注意反弹踏空。'
    elif sudden:
        note='从绿直接转红，首日下跌已经发生。核对次日跳空、流动性和反抽风险。'
    elif pd.notna(idx) and pd.notna(rel) and idx<0 and idx-rel<0:
        note='两只指数近五日均下跌。换向大盘后仍有市场下行风险。'
    elif low in ('红','黄') and pd.notna(rel) and rel>0:
        note='小盘五日已跑赢大盘。复核当前防御是否还必要，避免遗漏反弹。'
    else:
        note='核对实际持股的流动性和跌停风险。'
    return dict(micro_mean=micro,micro_tail=item('mc_tail'),count=item('mc_count'),missing=item('mc_missing'),
                small5=None if pd.isna(idx) else float(idx),
                big5=None if pd.isna(idx) or pd.isna(rel) else float(idx-rel),
                recovery_watch=bool(early),sudden=bool(sudden),note=note)


def diagnostic(panel,lights,books,shadow):
    base=books['switch'].loc[:CUTOFF]
    end=base.index[-1]
    scope=panel.loc['20231229':end]
    ref=(scope.b_close*scope.b_cum_adj_factor)
    big=ref/ref.iloc[0]
    zero=simulate(trade_panel(scope,lights.loc[scope.index]),bps=0)
    nav=pd.DataFrame({'idx_small':scope.idx_s/scope.idx_s.iloc[0],
                     'idx_large':scope.idx_b/scope.idx_b.iloc[0], 'large':big})
    paths={k:books[k] for k in ['hold','half','switch','price','cost30']}
    paths['gross']=zero
    for k in VARIANTS:
        trial=trade_panel(scope,lights.loc[scope.index])
        trial['light']=shadow.loc[scope.index,k]
        paths[k]=simulate(trial)
        paths[k+'_30']=simulate(trial,bps=30)
    for k,v in paths.items():
        nav[k]=v.nav.reindex(nav.index)
        nav.loc['20231229',k]=1.
    bars=pd.DataFrame({'date':base.index,'prior_light':base.signal_light,'prior_weight':base.s_weight.shift(fill_value=1.),
                       'open_weight':base.s_after,'close_light':base.light,'next_target':lights.loc[base.index,'target_small'],
                       'etf_return':nav.hold.pct_change().loc[base.index],'big_return':big.pct_change().loc[base.index],
                       'strategy_return':base.ret})
    for k in ['mc_mean','mc_median','mc_tail','mc_count','mc_missing','mc_limit_n','mc_limit_open','mc_limit_close','mc_limit_all']:
        bars[k]=scope[k].reindex(base.index) if k in scope else np.nan
    bars['etf_stress']=bars.etf_return<=-.05
    bars['micro_stress']=(bars.mc_mean<=-.05).astype('boolean').where(bars.mc_mean.notna())
    bars['next10_low']=base.base_nav.iloc[::-1].rolling(10,min_periods=10).min().iloc[::-1]/base.base_open-1
    # 这些标签只用于历史评估，start 是成交日，盘后决策不读它们。
    observed=bars.next10_low.dropna().le(-.06+1e-12)
    groups=[{'offset':i,'windows':len(x),'hits':int(x.sum()),'rate':float(x.mean()) if len(x) else None}
            for i in range(10) for x in [observed.iloc[i::10]]]
    targets=shadow.loc[base.index].add_suffix('_close_light')
    bars=bars.join(targets)
    test=nav.loc[base.index,list(VARIANTS)+[k+'_30' for k in VARIANTS]+['large','gross']].copy()
    for k in VARIANTS:
        test[k+'_open_small']=paths[k].s_after
    spans={key:(a,min(b,end)) for key,(a,b) in SPANS.items() if a<=end and
           (b<=end or key in ('留出全段','2024','2025','2026 至截止日','近两年'))}
    # 逐月列全，截止日所在月有可能不完整。
    for month,s in base.groupby(base.index.str[:6]):
        spans[month]=(s.index[0],s.index[-1])
    months=[]
    trials=[]
    for key,(a,z) in spans.items():
        win=base.loc[a:z]
        if not len(win):
            continue
        before=nav.loc[nav.index<a].iloc[-1]
        ret=(nav.loc[win.index[-1]]/before-1).to_dict()
        months.append(dict(window=key,start=win.index[0],end=win.index[-1],
            days=len(win),**ret,red=int(win.light.eq('红').sum()),yellow=int(win.light.eq('黄').sum()),
            green=int(win.light.eq('绿').sum()),trades=int(win.trade.sum()),fee_drag=ret['gross']-ret['switch']))
        if key not in SPANS:
            continue
        for k,b in paths.items():
            trials.append(dict(window=key,rule=k,**summarize(b,a,z)))
        vals=big.loc[a:z].to_numpy()/before.large
        x=np.r_[1.,vals]
        trials.append(dict(window=key,rule='large',start=win.index[0],end=win.index[-1],days=len(win),
                           nav=vals[-1],**{'return':vals[-1]-1},mdd=min(x/np.maximum.accumulate(x)-1),
                           turnover=0.,trades=0,fees=0.,blocked=0,avg_small=0.,volume_ratio=0.))
    review={'normal_n':len(observed),'normal_hits':int(observed.sum()),'offsets':groups,
            'micro_days':int(bars.mc_mean.notna().sum())}
    for kind in ('etf','micro'):
        hits=bars[bars[kind+'_stress']]
        # 亦单列首次急跌。前九个交易日有同类事件则视为同一轮。
        hit=bars[kind+'_stress'].fillna(False).astype(bool)
        begin=hit & ~hit.shift(1,fill_value=False).rolling(9,min_periods=1).max().astype(bool)
        bars[kind+'_onset']=begin
        first=bars[begin]
        review[kind]=dict(days=len(hits),onsets=len(first),onset_red=int(first.prior_light.eq('红').sum()),
            onset_yellow=int(first.prior_light.eq('黄').sum()),onset_green=int(first.prior_light.eq('绿').sum()),
            onset_gray=int(first.prior_light.eq('灰').sum()),onset_before=int((first.prior_weight<.999999).sum()),
            prior_red=int(hits.prior_light.eq('红').sum()),
            prior_yellow=int(hits.prior_light.eq('黄').sum()),prior_green=int(hits.prior_light.eq('绿').sum()),
            prior_gray=int(hits.prior_light.eq('灰').sum()),cut_before=int((hits.prior_weight<.999999).sum()),
            cut_at_open=int((hits.open_weight<.999999).sum()),
            late_red=int((hits.close_light.eq('红')&hits.prior_light.ne('红')).sum()))
    return review,dict(timing=bars.reset_index(drop=True),regimes=pd.DataFrame(months),
            variants=pd.DataFrame(trials),shadow_nav=test.reset_index(),offsets=pd.DataFrame(groups))


def forward(panel,lights,main,shadow,nav):
    """冻结后单列。净值从截止收盘重置为一，原有仓位和未执行信号延续。"""
    output=nav[['hold','half','switch','price']].copy()
    for key in VARIANTS:
        trial=trade_panel(panel,lights)
        trial['light']=shadow[key]
        output[key]=simulate(trial).nav
    output=output.div(output.loc[CUTOFF])
    output=output.join(main[['signal_date','signal_light','target','trade','blocked']])
    return output.loc[output.index>CUTOFF].reset_index()
