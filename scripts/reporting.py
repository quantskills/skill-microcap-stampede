"""独立 HTML（无外部请求）和可由工作台直接读取的中文 Markdown。"""
import html
import json
import math
import pandas as pd

from data_cn import CUTOFF


def pct(v, sign=False):
    if v is None or pd.isna(v):
        return '—'
    return f'{v:+.2%}' if sign else f'{v:.2%}'


def pp(v):
    if v is None or pd.isna(v):
        return '—'
    return f'{v*100:+.2f}'


def day(t):
    return f'{t[:4]}-{t[4:6]}-{t[6:]}' if t and len(str(t))==8 else '—'


def weight(d):
    if d['paused']:
        return '暂停变动'
    return f"小盘 {d['target_small']:.0%} / 大盘 {d['target_large']:.0%}"


def measures(d):
    x=d['readings']
    vals=[pct(x['loss20']),pp(x['rel5'])+' 个百分点',
          pp(x['concentration_change'])+' 个百分点',
          pct(x['size3'],True)+' · 分位 '+pct(x['size_rank']),
          pct(x['margin5'],True),
          ('—' if x['pb_ratio'] is None else f"{x['pb_ratio']:.3f}")+' · 分位 '+pct(x['pb_rank'])]
    rows=[]
    for (k,part),value in zip(d['breakdown'].items(),vals):
        rows.append([part['label'],day(d['as_of'] if k in ('draw','spread','crowd') else d['lag_date']),value,
                     f"{part['points']} / {part['max']}"])
    return rows


def blocks(stats,tables):
    d=stats['today']
    x=d['readings']
    c=stats['coverage']
    score='暂停' if d['score'] is None else f"{d['score']:.0f} / 100"
    yield 'h', '下一次开盘'
    yield 'p',f"{day(d['as_of'])} 收盘为{d['light']}灯，温度 {score}，可用权重 {d['available']} 分。{d['trigger']}。"
    yield 'p',f"{day(d['next_session'])} 目标为{weight(d)}。{d['basis']}的小盘比例为 {pct(d['held_small'])}。{d['action']}。"
    yield 'p',f"小盘为中证 2000 ETF（563300.SH），大盘为沪深 300 ETF（510300.SH）。{d['recovery']}"
    yield 'p','执行前核对可卖份额、停牌、盘口和限价。先卖后买，按净款和整手约束下调买量。卖腿跌停、买腿涨停或任一腿无成交条件，暂停本次切换，下一交易日按最新有效信号复核。'
    ctx=stats['context']
    yield 'h','这次要防什么'
    yield 'p',f"近五日中证 2000 {pct(ctx['small5'],True)}，沪深 300 {pct(ctx['big5'],True)}。{ctx['note']}"
    if ctx['micro_mean'] is not None:
        yield 'p',f"按上个交易日市值最小的 400 只沪深 A 股观察，今天有 {int(ctx['count'])} 只有效，平均 {pct(ctx['micro_mean'],True)}，其中 {pct(ctx['micro_tail'])} 跌至少 5%。此项只作持仓风险对照，不参与计分。"
    else:
        yield 'p','微盘个股对照未覆盖或有效数不足 380。灯号仅反映宽基和市场指标。'
    if ctx['micro_mean'] is not None:
        if ctx['micro_mean']<=-.05:
            yield 'p','微盘均跌达到 5% 的单日压力线。今日损失已发生，切换只能影响后续风险。'
        elif d['light']=='红':
            yield 'p','微盘均跌尚未达到 5% 的单日压力线。当前红灯提示风格压力，不等于已发生微盘踩踏。'
    if d['light']=='红' and x['concentration_change'] is not None and x['concentration_change']<=0:
        yield 'p','成交额集中度并未高于过去 20 日均值，无法用这一项确认资金向头部集中。'
    yield 'p','若持有个股，请先逐只核对跌停、停牌和可卖数量。切至沪深 300 后仍是股票仓位。'
    yield 'h','温度分解'
    yield 'table',(['指标','观测截至','读数','分数'],measures(d))
    n=lambda k: '—' if x[k] is None else f'{x[k]:,.0f}'
    yield 'p',f"沪深 A 股中有成交的 {n('n_stock')} 只里，前 {n('n_top')} 只占总成交额 {pct(x['concentration'])}。上个交易日融资统计涉及 {n('n_margin_lag')} 只。缺项为{d['missing']}。未覆盖的指标不补分，0 分不代表零风险。"
    yield 'p','达到 60 分转红，达到 35 分转黄。回撤至少 8% 且五日落后至少 2 个百分点，或当日跌至少 5% 且落后至少 2 个百分点，直接转红。回撤至少 5% 且五日落后也触发黄灯。红灯解除需连续两日无触发，黄灯恢复需再连续三日无触发且低于 25 分。两融或 SIZE 缺失时暂停恢复。'
    tail=tables['signals'].tail(5)
    yield 'table',(['交易日','风险灯','分数','小盘目标','原因'],
                   [[day(t),r.light,'—' if pd.isna(r.score) else str(int(r.score)),pct(r.target_small),r.trigger] for t,r in tail.iterrows()])
    if stats['mode']=='verify':
        win=tables['windows']
        sw=win[win.rule=='switch'].set_index('window')
        ref=win[win.rule=='hold'].set_index('window')
        yield 'h','历史留出检验'
        yield 'p',stats['verdict']
        w=win[win.window=='留出全段'].set_index('rule')
        fixed=w.loc['half']
        chosen=w.loc['switch']
        vs_price=chosen['return']-w.loc['price','return']
        yield 'p',f"相对不调仓的各半组合，风险灯的净收益差为 {pp(chosen['return']-fixed['return'])} 个百分点，最大回撤改善为 {pp(chosen.mdd-fixed.mdd)} 个百分点。相对仅用价格的规则，净收益差为 {pp(vs_price)} 个百分点。"
        if chosen['return']<fixed['return'] and chosen.mdd<fixed.mdd:
            yield 'p','各半持有在全段的净收益更高、最大回撤更小。这组证据支持把灯号用作风险复核提示，尚不足以支持长期机械切换。'
        if '年初冲击' in sw.index:
            sub=tables['ledger'].loc['20240102':'20240208']
            red=sub[sub.light=='红']
            opening=sub.iloc[0]
            timing=f"期初沿用 {day(opening.signal_date)} 收盘的{opening.signal_light}灯，{day(sub.index[0])} 开盘后小盘占 {opening.s_after:.0%}。"
            if len(red):
                first_red=red.index[0]
                changed=sub[sub.trade & (sub.target==0) & (sub.signal_date>=first_red)]
                timing+=f'窗内首次红灯读数在 {day(first_red)} 收盘。'
                if len(changed):
                    timing+=f'此后首次全切大盘在 {day(changed.index[0])} 开盘。'
            else:
                timing+='压力窗内未出现红灯。'
            yield 'p',timing
        yield 'table',(['区间','起止','持有收益','切换收益','收益差 pp','持有回撤','切换回撤','回撤改善 pp','切换次数'],
                       [[k,day(r.start)+' 至 '+day(r.end),pct(ref.loc[k,'return']),pct(r['return']),pp(r.net_delta),
                         pct(ref.loc[k,'mdd']),pct(r.mdd),pp(r.mdd_saved),str(r.trades)] for k,r in sw.iterrows()])
        yield 'p','pp 为百分点，改善为正表示回撤收窄。各窗按窗前收盘归一，保留实际持仓。年初冲击和反弹窗固定，年表按实际首尾日统计。'
        yield 'h','净值、换手与对照'
        whole=win[win.window=='留出全段']
        yield 'table',(['方案','末净值','净收益','最大回撤','单边换手','成交次数','小盘均仓','受阻天数'],
            [[r.label,f'{r.nav:.4f}',pct(r['return']),pct(r.mdd),f'{r.turnover:.2f} 倍',str(r.trades),
              pct(r.avg_small),str(r.blocked)] for _,r in whole.iterrows()])
        yield 'p','以 2023-12-29 收盘已持小盘为起点。各半持有从两只 ETF 各半起步，随后不再平衡。每腿成本默认 10 bp。单边换手为每日买卖额之和除以开盘交易前资金再折半，之后跨日累加。删除分项时沿用原阈值，仅展示敏感性。'
        yield 'h','误报与踏空'
        e=stats['events']
        yield 'p',f"红灯入场 {e['entries']} 次，其中可评价 {e['evaluated']} 次，命中 {e['hits']} 次，误报 {e['false']} 次（{pct(e['false_rate'])}）。另有重叠剔除 {e['overlap']} 次、待观察 {e['censored']} 次、受阻撤销 {e['cancelled']} 次。"
        yield 'p',f"从红灯首次可交易开盘起，十日内小盘 ETF 最低收盘相对起点未跌满 6% 记误报。误报中有 {e['false_cost_count']} 次实际跑输，按全部误报平均的正部踏空为 {pct(e['mean_false_cost'])}，最大 {pct(e['worst_false_cost'])}。"
        if stats['initial_continuation']:
            alt=stats['events_including_initial']
            yield 'p',f"期初的红灯从预热段延续，换仓收益照计，未视为新亮灯。若把首日换仓也当新红灯并重新去重，可评价 {alt['evaluated']} 次，其中误报 {alt['false']} 次，平均正部踏空 {pct(alt['mean_false_cost'])}。"
        yield 'p',f"从实际首次调出到恢复开盘，共 {e['closed']} 个完整防御回合，{e['won']} 个跑赢，{e['lost']} 个跑输，另有 {e['unfinished']} 个未恢复。完整回合平均相对收益 {pct(e['avg_excess'],True)}。回合与十日事件不相加。"
        closed=tables['episodes'].query("status == '已恢复'").sort_values('excess')
        if not closed.empty:
            yield 'table',(['踏空最大的回合','恢复开盘','持有收益','切换收益','踏空 pp'],
                           [[day(r.start),day(r.end),pct(r.baseline),pct(r.strategy),pp(r.missed)]
                             for _,r in closed[closed.missed>0].head(3).iterrows()] or [['无','—','—','—','—']])
        yield 'p',f"留出期共 {c['days']} 日。"+'、'.join(f"{x}灯 {n} 日" for x,n in c['lights'].items())+'。'+(
            '估值分位可用 {value} 日，融资变化可用 {credit} 日，SIZE 分位可用 {size} 日，成交额集中度变化可用 {crowd} 日。'.format(**c['usable_days']))
        yield from risk_check(stats,tables)
    yield 'h','口径与限制'
    yield 'p','数据来自 PandaData 国内接口。T 日收盘信号最早在下一交易日开盘执行，融资、SIZE 和中证 1000 相对沪深 300 的 PB 只读至 T−1。历史快照可能有修订。若指定旧日期，以上仅为当时可见窗口的历史回放。'
    yield 'p','策略切换大小盘风格，仍承担股票市场风险。ETF 与最小市值个股的流动性、涨跌幅和净值不同。开盘估值允许非整手份额，未模拟排队、冲击容量与最低佣金。年初冲击由任务预先指定，历史时间留出不能替代未来独立跟踪。仅供研究，不自动下单。'



def risk_check(stats,tables):
    from review import VARIANTS
    d=stats['diagnostics']
    e=stats['events']
    m=tables['regimes'].set_index('window')
    bars=tables['timing']
    yield 'h','暴跌前已经减仓了吗'
    yield 'p','下表按实际发生的单日下跌反查。前收灯号决定下一次开盘的指令，开盘前跳空损益归旧仓。相邻急跌可属于同一轮冲击，不将天数当作独立事件。'
    data=[]
    for label,key,sample in [('小盘 ETF','etf',len(bars)),('前日市值最小 400 只','micro',d['micro_days'])]:
        x=d[key]
        data.append([label,str(sample),str(x['days']),str(x['prior_red']),str(x['prior_yellow']),str(x['prior_green']),
                     str(x['prior_gray']),str(x['cut_before']),str(x['cut_at_open'])])
    yield 'table',(['单日跌至少 5%','可观测日','急跌日','前红','前黄','前绿','前灰','前收已减','开盘后已减'],data)
    yield 'p','微盘截面按前一交易日正市值升序选取沪深 A 股，含 ST，等权算当日有效涨跌，少于 380 只不计。仓位列为 ETF 模型实际暴露，未假设能按同价卖完个股。'
    yield 'p','将间隔不足十个交易日的同类急跌归为一轮，只看每轮第一个急跌日。以下轮次按已观测数据划分，缺数可能把同一轮拆开。'
    rows=[]
    for label,key in [('小盘 ETF','etf'),('前日市值最小 400 只','micro')]:
        x=d[key]
        rows.append([label,*[str(x[k]) for k in ['onsets','onset_red','onset_yellow','onset_green','onset_gray','onset_before']]])
    yield 'table',(['每轮首次急跌','轮数','前红','前黄','前绿','前灰','前收已减'],rows)
    missed=bars.loc[(bars.micro_stress.fillna(False)|bars.etf_stress)&(bars.prior_light=='绿')]
    if len(missed):
        yield 'p','下面这些急跌日前一晚仍为绿灯。收盘后才发出的提醒不能抵消本日亏损。'
        yield 'table',(['急跌日','微盘均值','小盘 ETF','切换组合','前收小盘','收盘灯'],
                       [[day(r.date),pct(r.mc_mean),pct(r.etf_return),pct(r.strategy_return),pct(r.prior_weight),r.close_light] for r in missed.itertuples()])
    checks=bars[bars.mc_limit_n.notna()]
    if len(checks):
        yield 'p','以下为预选日期中有完整原价字段的日线样本。最高价仍在跌停价的股票可能全天排队，日线无法判定一笔委托是否成交。'
        yield 'table',(['日期','前灯 → 收灯','小盘 ETF','切换组合','微盘均值','有原价及限价','开盘跌停','收盘跌停','全天跌停'],
            [[day(r.date),r.prior_light+' → '+r.close_light,pct(r.etf_return),pct(r.strategy_return),pct(r.mc_mean),
              str(int(r.mc_limit_n)),str(int(r.mc_limit_open)),str(int(r.mc_limit_close)),str(int(r.mc_limit_all))] for r in checks.itertuples()])
    if d['normal_n'] and e['evaluated']:
        a=e['hits']/e['evaluated']
        all_rate=d['normal_hits']/d['normal_n']
        rates=[x['rate'] for x in d['offsets'] if x['windows']]
        yield 'h','红灯后继续下跌有多常见'
        yield 'p',f"新红灯的 {e['evaluated']} 个完整十日窗口中有 {e['hits']} 个下探至少 6%（{pct(a)}）。所有可观察开盘中为 {d['normal_hits']} / {d['normal_n']}（{pct(all_rate)}）。"
        yield 'p',f"全体窗口彼此重叠。将起点平移 0 至 9 个交易日，每隔十日抽一次，各组比例从 {pct(min(rates))} 到 {pct(max(rates))}。仅为频率参照，样本小且波动聚集，无法据此断定统计显著或预测下一次概率。"
        events=tables['red_windows']
        rows=[]
        for label in ['命中','误报']:
            x=events[events.status==label]
            if len(x):
                rows.append([label,str(len(x)),pct(x.baseline.mean(),True),pct(x.strategy.mean(),True),pp(x.excess.mean()),str((x.excess>0).sum())])
        yield 'table',(['十日结果','次数','小盘平均','切换平均','平均差 pp','切换跑赢次数'],rows)
    yield 'h','上涨、普跌和反弹分别怎样'
    yield 'p','指数用收盘点位，ETF 用含复权因子的交易价格。无费列只将切换成本改为零。大盘持有和各半持有均从期初建好后不再调仓。各段沿用前一段的真实权重，完整逐月数字见 regimes.csv。'
    choose=m.loc[~m.index.str.fullmatch(r'\d{6}')]
    yield 'table',(['区间','中证 2000','沪深 300','小盘 ETF','大盘 ETF','各半','无费切换','扣费切换','换仓日'],
            [[k,*[pct(r[n],True) for n in ['idx_small','idx_large','hold','large','half','gross','switch']],str(int(r.trades))] for k,r in choose.iterrows()])
    full=m.loc['留出全段']
    yield 'p',f"全段从零费用改为买卖每腿 10 bp，累计收益下降 {full.fee_drag*100:.2f} 个百分点。提高至每腿 30 bp 后收益为 {pct(full.cost30,True)}。这是两条复利路径之差。"
    if '近两年' in m.index:
        last=m.loc['近两年']
        yield 'p',f"从 {day(last.start)} 到 {day(last.end)}，扣费切换相对小盘持有差 {pp(last['switch']-last.hold)} 个百分点，相对各半差 {pp(last['switch']-last.half)} 个百分点。"
    yield 'h','复盘后提出的改动 · 只作跟踪'
    yield 'p','原灯号和主账本保持冻结。R 在小盘连续两天的五日收益均为正且跑赢大盘时，允许红灯先回半仓。E 在绿灯直接转红的第一晚只降至半仓。ER 同时采用两条。黄灯只观察的对照在初次转黄时不动，红灯解除时仍回到半仓。'
    cost=tables['variants']
    full=cost[cost.window=='留出全段'].set_index('rule')
    labels={'switch':'冻结版',**VARIANTS}
    rows=[]
    for k,label in labels.items():
        one=full.loc[k]
        stress=full.loc['cost30' if k=='switch' else k+'_30']
        rows.append([label,pct(one['return'],True),pct(one.mdd),f'{one.turnover:.2f} 倍',str(int(one.trades)),pct(stress['return'],True),pct(stress.mdd)])
    yield 'table',(['方案','净收益','最大回撤','单边换手','换仓日','30 bp 收益','30 bp 回撤'],rows)
    yield 'table',(['区间','冻结版','R','E','ER','黄灯只观察','小盘持有'],
            [[k,*[pct(r[n],True) for n in ['switch','early','confirm','both','watch','hold']]] for k,r in choose.iterrows()])
    if '近两年' in m.index and '2025' in m.index:
        both=full.loc['both']
        half=full.loc['half']
        yield 'p',f"ER 与各半持有的净收益差为 {(both['return']-half['return'])*10000:+.2f} bp，最大回撤改善 {pp(both.mdd-half.mdd)} 个百分点，换仓 {int(both.trades)} 个交易日。先对照不动的成本，再评价额外交易。"
    yield 'p','这些改动来自看过上述历史后的复盘。历史改善可能来自少数事件，不改变当天主目标。可对照 variants.csv 检查各年回撤、交易次数及加费后的结果。'
    if 'forward' in tables:
        last=tables['forward'].iloc[-1]
        yield 'h','截至冻结日之后新增的交易日'
        yield 'p',f"截至 {day(last.date)} 有 {len(tables['forward'])} 个新增观察日。以 2026-12-28 收盘为 1，延续原持仓和未执行指令。没有逐日归档的信号只作事后回放。"
        yield 'table',(['小盘持有','各半','冻结版','R','E','ER','黄灯只观察'],[[pct(last[k]-1,True) for k in ['hold','half','switch','early','confirm','both','watch']]])


def markdown(stats,tables):
    result=['# 小微盘踩踏预警灯与大小盘防御切仓','']
    for typ,body in blocks(stats,tables):
        if typ=='table':
            head,rows=body
            result.extend(['| '+' | '.join(x)+' |' for x in [head,['---']*len(head)]+rows])
        else:
            result.append(('## ' if typ=='h' else '')+body)
        result.append('')
    return '\n'.join(result)


def spark(nav,stress=False):
    nav=nav[['hold','switch','half']].loc[:CUTOFF]
    if stress:
        nav=nav.loc[:'20240315']
    if len(nav)<2:
        return ''
    dates=['20231229',*list(nav.index)]
    series={k:[1.,*nav[k].tolist()] for k in nav}
    lo=min(map(min,series.values()))
    hi=max(map(max,series.values()))
    pad=max(.02,(hi-lo)*.08)
    lo,hi=lo-pad,hi+pad
    X=lambda i: 58+890*i/(len(dates)-1)
    Y=lambda v: 14+211*(hi-v)/(hi-lo)
    svg=['<svg class="plot" viewBox="0 0 970 262" role="img" aria-label="小盘持有、灯号切换、各半持有的扣费净值">']
    for i in range(5):
        v=lo+(hi-lo)*i/4
        y=Y(v)
        svg.append(f'<path d="M58 {y:.1f}H948" stroke="#dfe8e7"/><text x="1" y="{y+4:.1f}">{v:.3f}</text>')
    for j in range(5):
        i=round(j*(len(dates)-1)/4)
        anchor='start' if j==0 else ('end' if j==4 else 'middle')
        svg.append(f'<text class="date-tick index-{j}" x="{X(i):.1f}" y="250" text-anchor="{anchor}">{day(dates[i])}</text>')
    for name,color,width in [('half','#93a2b5',1.5),('hold','#bb6a26',2.1),('switch','#0b766b',2.6)]:
        path=' '.join(f'{X(i):.1f},{Y(v):.2f}' for i,v in enumerate(series[name]))
        svg.append(f'<polyline fill="none" stroke="{color}" stroke-width="{width}" points="{path}" stroke-linejoin="round"/>')
    svg.append('<g class="cursor" visibility="hidden"><line y1="12" y2="226" stroke="#142f47" stroke-dasharray="5 3"/></g></svg>')
    packed=[[day(t),*[round(series[k][i],4) for k in ['switch','hold','half']]] for i,t in enumerate(dates)]
    caption='年初冲击及节后反弹' if stress else '历史留出净值'
    return f'''<figure data-values='{json.dumps(packed,separators=(",",":"))}'><figcaption>{caption} <span class="key">风险灯切换</span> <span class="base">小盘持有</span> <span class="half">各半持有</span></figcaption><div class="plot-wrap">{''.join(svg)}</div><output>起点为 1 · 在独立浏览器中可移动光标查看当日净值</output></figure>'''


JS="""
function revealSection(){
 const target=document.getElementById(location.hash.slice(1));
 if(target&&target.tagName==="DETAILS")target.open=true;
}
window.addEventListener("hashchange",revealSection);
revealSection();
for(const f of document.querySelectorAll("figure[data-values]")){
 const a=JSON.parse(f.dataset.values),s=f.querySelector("svg"),c=s.querySelector(".cursor"),o=f.querySelector("output");
 s.addEventListener("pointermove",e=>{
 const p=s.createSVGPoint();p.x=e.clientX;p.y=e.clientY;
 const x=p.matrixTransform(s.getScreenCTM().inverse()).x;
 const i=Math.max(0,Math.min(a.length-1,Math.round((x-58)*(a.length-1)/890)));
 c.setAttribute("visibility","visible");c.setAttribute("transform","translate("+(58+890*i/(a.length-1))+" 0)");
 o.textContent=a[i][0]+"　切换 "+a[i][1].toFixed(4)+"　持有 "+a[i][2].toFixed(4)+"　各半 "+a[i][3].toFixed(4);
 });
 s.addEventListener("pointerleave",()=>c.setAttribute("visibility","hidden"));
}
"""


# Offline report. All controls needed for review also work in the scriptless workbench.
STYLE = """
:root{--ink:#122b3a;--secondary:#4a6070;--muted:#5e7382;--line:#dfe7eb;--teal:#087568;--paper:#fff;
--number:"Avenir Next","DIN Alternate","Helvetica Neue","PingFang SC",sans-serif}
*{box-sizing:border-box}html{scroll-padding-top:16px}body{margin:0;background:#f1f5f7;color:var(--ink);
font:15px/1.65 "PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1140px;margin:auto;padding:24px 26px 44px}
a{color:var(--teal);text-decoration:none}a:hover{text-decoration:underline}a:focus-visible,summary:focus-visible,.scroll:focus-visible{outline:3px solid #5db3be;outline-offset:3px}
h1,h2,h3,p,figure,ul{margin:0}h1{font-size:26px;letter-spacing:.015em;line-height:1.35;font-weight:650}
h2{font-size:18px;line-height:1.4;font-weight:650}p{color:var(--secondary);margin-top:10px;overflow-wrap:anywhere}
small,.caption{font-size:13px;color:var(--muted)}.row,.mast,.brand,.section-head,.status,.ruler,.trow,.facts,.track,.navlinks{display:flex;align-items:center}
.mast,.row,.section-head,.ruler{justify-content:space-between;gap:10px}.brand{gap:12px}
.mark{flex-shrink:0;background:#0b756c;border-radius:11px;width:43px;height:43px;padding:7px}
.eyebrow{font:650 11px/1.5 var(--number);color:var(--teal);letter-spacing:.14em}
.meta{text-align:right;color:var(--muted);font-size:12px}.meta time{font:600 16px var(--number);color:var(--ink);margin-right:5px}
nav{display:flex;gap:24px;align-items:center;padding:14px 0 13px;font-size:13px;flex-wrap:wrap}
nav a{color:#44606f}nav a:first-child{font-weight:650;color:var(--teal)}nav span{color:#697c88;margin-left:auto}
.hero{background:#102c3e;border-radius:16px;overflow:hidden;color:white}
.hero-main{display:grid;grid-template-columns:28% 1fr;align-items:center;padding:26px 0}
.gauge{text-align:center;padding:0 20px;display:grid;justify-items:center;gap:5px}
.status{color:var(--light);font-size:17px;gap:8px;font-weight:650}
.lamp{width:10px;height:10px;border-radius:50%;display:inline-block;background:currentColor}
.status .lamp{box-shadow:0 0 0 4px #ffffff13}.meter{width:min(226px,100%);display:block}
.meter text{fill:white;font:650 44px var(--number)}.meter .unit{fill:#bad0db;font:500 13px var(--number)}
.gauge .why{font-size:13px;color:#c5d8e1}.allocation{min-width:0;padding:0 34px;border-left:1px solid #ffffff2b}
.hero .label{font-size:13px;color:#b6ceda}.hero .label time{font-family:var(--number);font-weight:600;color:#d7e8ed}
.intent{font-size:23px;font-weight:650;line-height:1.35;margin:6px 0 12px;letter-spacing:.01em}
.leg{display:grid;align-items:center;grid-template-columns:minmax(155px,1fr) 18% 9% 18%;gap:5px;font-size:14px}
.leg+.leg{border-top:1px solid #ffffff21;padding:8px 0}.leg .num,.leg .dest,.leg.head{font-family:var(--number);text-align:right}
.leg.head{font-size:12px;padding-bottom:5px;color:#afc8d5}.leg.head span:first-child{text-align:left}
.leg .num{color:#d4e2e9;font-size:16px}.leg .dest{font-weight:650;font-size:20px}.arrow{text-align:center;color:#91b6c3;font-size:18px}
.code{color:#a8c1ce;font:500 12px var(--number);margin-left:9px}
.order{font-size:14px;color:#cce0e8;margin-top:6px}.order b{color:white}
.recovery{display:flex;align-items:baseline;gap:15px;border-top:1px solid #ffffff14;padding:13px 26px;background:#19394a;color:#e3edf1;font-size:14px}
.recovery b{white-space:nowrap;color:#94e2d3}
section,.sheet,details{margin-top:16px;border-radius:14px;border:1px solid var(--line);background:var(--paper);padding:21px 24px;min-width:0}
.pair{display:grid;grid-template-columns:minmax(0,1.17fr) minmax(0,1fr);gap:16px}
.section-head{margin-bottom:13px;flex-wrap:wrap}.section-head h2{display:flex;align-items:center;gap:9px}
.section-head h2:before{content:"";display:inline-block;background:#0e8576;width:4px;height:17px;border-radius:2px}
.measure{display:grid;grid-template-columns:minmax(120px,1.18fr) minmax(96px,1fr) 104px;align-items:center;gap:10px;min-height:44px;padding:6px 0;border-top:1px solid #e8eef1;font-size:14px}
.measure small{display:block;font:500 12px/1.5 var(--number)}.measure .val{text-align:right;line-height:1.5}
.measure .val small{font-size:12px;color:#637685}.measure .points{display:grid;grid-template-columns:1fr 44px;align-items:center;gap:8px}
.points b{font:600 13px var(--number);text-align:right;white-space:nowrap}.points i{font-style:normal;color:#657989;font-weight:400}
.bar{height:6px;background:#e6ecef;border-radius:4px;overflow:hidden}.fill{height:100%;background:#168a7d;border-radius:4px}
.missing{color:#9a510b;background:#fff4df;border-radius:5px;padding:2px 7px;font-size:12px}
.caption{line-height:1.6;margin-top:9px}.metrics{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:15px 10px;border-block:1px solid var(--line);padding:14px 0}
.metrics span{font-size:13px;color:var(--muted);display:block}.metrics strong,.facts strong{display:block;font:600 24px/1.3 var(--number);letter-spacing:-.015em}
.market{display:flex;flex-direction:column}.market .caption{margin-top:auto;padding-top:12px}.reading{color:var(--ink);font-weight:600;margin-top:15px}.interpret{font-size:14px}.tagline{font-weight:600;color:var(--teal);font-size:13px}
.track{gap:10px;align-items:stretch}.tick{flex:1 1 0;border-radius:8px;background:var(--wash);padding:10px 12px;min-width:0}
.tick time{font:500 13px var(--number);color:#45606a}.tick .light-name{font-size:13px;color:var(--signal);font-weight:600;white-space:nowrap}
.tick strong{font:600 21px var(--number)}.tick p{margin-top:3px;font-size:12px;color:#415967}.tick .lamp{margin-right:6px;width:8px;height:8px}
details{padding:0;overflow:hidden}summary{font-size:15px;font-weight:600;cursor:pointer;list-style:none;padding:16px 23px}
summary::-webkit-details-marker{display:none}summary:after{content:"＋";float:right;color:var(--teal);font-size:16px}
details[open]>summary:after{content:"−"}details[open]>summary{border-bottom:1px solid var(--line)}
details>div{padding:6px 23px 18px}summary:hover{background:#f4f9f9}
.rule-list{margin:10px 0;padding-left:18px;color:var(--secondary)}.rule-list li{margin:5px 0}.rule-list b{color:#203b4a}
.part{margin:30px 0 0;display:flex;justify-content:space-between;gap:10px;align-items:baseline;flex-wrap:wrap}.part h2{font-size:22px}.part small{font:500 14px var(--number)}
.facts{align-items:stretch;gap:10px;display:grid;grid-template-columns:repeat(4,minmax(0,1fr));margin-top:14px}
.facts>div{background:#edf5f4;border-radius:8px;padding:12px 15px}.facts strong{color:#126a61;margin-top:4px}
.facts span{font-size:13px;color:#496b70}.verdict{margin:0;font-size:16px;color:#122d3f;font-weight:600}
.scroll{overflow-x:auto;margin-top:14px;border-radius:8px;border:1px solid #e1e9ed}
table{border-collapse:separate;border-spacing:0;width:100%;text-align:right;white-space:nowrap;font-size:14px}
td,th{border-bottom:1px solid #e6edef;padding:9px 12px}th{background:#eef4f6;color:#47606d;font-size:13px;font-weight:600}
td:first-child,th:first-child{text-align:left;position:sticky;left:0;z-index:1}td:first-child{background:#fff}
tr:last-child td{border-bottom:0}.strong td{background:#e7f5f1;color:#075e54;font-weight:600}tr:hover td{background:#f0f7f8}
.scroll+p{font-size:13px;color:var(--muted)}figure{margin:18px auto 6px;padding:15px 0 0;border-top:1px solid var(--line)}
.plot{width:100%;display:block;touch-action:pan-y}.plot text{fill:#526b79;font:13px var(--number)}
figcaption{font-weight:600;margin:0 0 9px}figcaption span{font-size:13px;margin-left:12px}figcaption span:before{content:"━ "}
.key{color:#08675d}.base{color:#a65113}.half{color:#64758e}output{display:block;font:13px/1.6 var(--number);min-height:22px;color:#46606f}
footer{display:flex;flex-wrap:wrap;justify-content:space-between;gap:8px;color:var(--muted);font-size:12px;margin-top:20px}
@media(max-width:970px){main{padding:18px}.pair{grid-template-columns:1fr}.metrics{grid-template-columns:repeat(4,minmax(0,1fr))}
.allocation{padding:0 22px}.hero-main{grid-template-columns:30% 1fr}.gauge{padding:0 13px}.tick .row{flex-wrap:wrap;gap:1px 7px}}
@media(max-width:740px){main{padding:14px}.hero-main{grid-template-columns:1fr;padding:0}.gauge{display:grid;grid-template-columns:155px 1fr;grid-template-rows:auto auto;gap:0 14px;justify-items:start;padding:14px 20px 10px;text-align:left}
.meter{grid-column:1;grid-row:1/3;width:155px}.status{grid-column:2;grid-row:1;align-self:end}.why{grid-column:2;grid-row:2;align-self:start;margin-top:3px}
.allocation{border-left:0;border-top:1px solid #ffffff21;padding:15px 18px}.intent{font-size:20px}.recovery{padding:12px 18px;gap:10px;font-size:13px}
.mast{align-items:flex-start}.mark{width:36px;height:36px;border-radius:9px}.brand{gap:8px}h1{font-size:21px}.eyebrow{font-size:10px}
nav{gap:15px;padding-block:12px}.meta time{font-size:14px}nav>span{display:none}
section,.sheet{padding:18px}.track{gap:6px}.tick{padding:9px 6px}.tick .row{display:block}.tick strong{font-size:18px;display:block}.tick .light-name{display:block;font-size:12px}
.tick p{display:none}.facts,.metrics{grid-template-columns:1fr 1fr}.facts>div{padding:10px}.facts strong,.metrics strong{font-size:21px}.metrics{gap:12px}
summary{padding:14px 16px}details>div{padding:5px 15px 14px}.plot text{font-size:21px}.plot .index-1,.plot .index-3{display:none}.plot-wrap{overflow:hidden}.plot{overflow:visible}.plot text:not(.date-tick){font-size:17px}
figcaption span{font-size:12px;margin-left:6px}figcaption{font-size:14px}.part h2{font-size:19px}.part{margin-top:20px}}
@media(max-width:510px){body{font-size:14px}main{padding:12px}nav{font-size:13px;justify-content:space-between;gap:6px;flex-wrap:nowrap}nav a span{display:none}nav a:first-child span{display:inline}nav a{padding:3px 1px}.brand{gap:8px}h1{font-size:19px}.meta{font-size:11px;line-height:1.5}.meta time{display:block;margin-right:0;font-size:13px}
.eyebrow{font-size:9px}.label{font-size:12px}.leg{grid-template-columns:minmax(100px,1fr) 21% 6% 20%;gap:3px}
.leg .num{font-size:14px}.leg .dest{font-size:18px}.leg .code{display:block;margin:0;font-size:11px}.leg{font-size:13px;line-height:1.4}.order{font-size:13px}
section,.sheet{padding:15px 13px}section,details,.sheet{margin-top:12px;border-radius:12px}.pair{gap:0}.measure{grid-template-columns:1.16fr 1fr 54px;gap:5px;font-size:12px}
.measure .points{display:flex;flex-direction:column-reverse;gap:4px;align-items:end}.bar{width:48px;height:4px}.measure small,.measure .val small{font-size:11px}
h2{font-size:16px}.section-head{gap:6px}.section-head small{font-size:12px}.tick .lamp{margin-right:4px}.tick{text-align:center}.tick time{font-size:12px}
td,th{padding:8px 10px;font-size:12px}.status{font-size:16px}.mast .meta div{display:none}.caption{font-size:12px}
.gauge{grid-template-columns:136px 1fr;padding:12px 16px;gap:0 16px}.meter{width:136px}.hero{border-radius:12px}
.allocation{padding:13px 15px}.ruler{gap:6px}.recovery{display:block;padding:11px 15px}.recovery b{margin-right:8px}.part small{font-size:12px}}
@media(max-width:354px){.mark{display:none}.leg{grid-template-columns:1fr 58px 16px 55px}.gauge{grid-template-columns:92px 1fr}.meter{width:92px}.tick .lamp{display:none}.measure .val{font-size:11px}nav{gap:5px}}
@media print{body{background:white;font-size:12px}main{padding:0}.hero,.tick,.facts{print-color-adjust:exact;-webkit-print-color-adjust:exact}nav,output,footer a,summary:after{display:none}
section,.sheet,details{padding:9px 0;border:none}.pair{display:block}.scroll,.plot-wrap{overflow:visible;border:none}.plot{min-width:0}.plot text{font-size:14px}
td,th{font-size:9px;padding:5px 3px}tr,figure,.hero,.tick,.measure{break-inside:avoid}h2,summary{break-after:avoid}
details>div,details::details-content{display:block!important;content-visibility:visible!important}summary{padding:10px 0}a{color:inherit}}
"""


COLORS = {'红':('#ff9289','#ad302c','#fcedea'), '黄':('#ffce68','#875400','#fff3d6'),
          '绿':('#6ae2bb','#086653','#e9f6f0'), '灰':('#c1cfda','#465c6a','#edf1f4')}


def esc(value):
    return html.escape(str(value))


def dial(d):
    """分数落在温度刻度上，实际灯号由完整状态机给出。"""
    def xy(v,r=90):
        angle=math.pi*(v/100-1)
        return f'{113+r*math.cos(angle):.2f} {108+r*math.sin(angle):.2f}'
    v=d['score']
    display='—' if v is None else f'{v:.0f}'
    svg=['<svg class="meter" viewBox="0 0 226 123" role="img" aria-label="风险温度 '+display+' 分，满分 100 分">']
    for start,end,color in [(0,34.35,'#5ad3af'),(35.65,59.35,'#f5c760'),(60.65,100,'#f9867e')]:
        stroke=color if v is not None else '#577281'
        svg.append(f'<path d="M{xy(start)} A90 90 0 0 1 {xy(end)}" stroke="{stroke}" stroke-width="10" fill="none"/>')
    if v is not None:
        x,y=xy(v).split()
        svg.append(f'<circle cx="{x}" cy="{y}" r="8" fill="white" stroke="#102c3e" stroke-width="3"/>')
    svg.append(f'<text x="113" y="85" text-anchor="middle">{display}</text>')
    svg.append('<text class="unit" x="113" y="106" text-anchor="middle">风险温度 / 100</text></svg>')
    return ''.join(svg)


def trade_card(d):
    current=d['held_small']
    delta=d['delta_small']
    if d['paused']:
        headline='暂停调仓，核对缺失数据'
    elif abs(delta)<1e-6:
        headline='维持当前仓位'
    elif delta<0:
        headline='切换至沪深 300 ETF' if d['target_small']==0 else '小盘仓位降至 50%'
    else:
        headline='恢复至全仓小盘' if d['target_small']==1 else '小盘仓位恢复至 50%'
    def leg(name,code,held,target):
        destination='保持' if d['paused'] else f'{target:.0%}'
        return f'<div class="leg"><span>{name} ETF<span class="code">{code}</span></span><span class="num">{pct(held)}</span><span class="arrow">→</span><span class="dest">{destination}</span></div>'
    legs=leg('中证 2000','563300.SH',current,d['target_small'])+leg('沪深 300','510300.SH',1-current,d['target_large'])
    caution=d['paused'] and d['light']!='灰'
    recovery='行情或滞后指标不完整，补齐数据后重新核对。' if caution else d['recovery']
    return f"""<header class="hero" id="today" style="--light:{COLORS[d['light']][0]}">
    <div class="hero-main"><div class="gauge"><div class="status"><i class="lamp"></i>{d['light']}灯</div>{dial(d)}
    <div class="why">{esc(d['trigger'])}</div></div>
    <div class="allocation"><div class="ruler label"><span><time>{day(d['next_session'])}</time>　开盘计划</span><span>{esc(d['basis'])}</span></div>
    <div class="intent">{headline}</div><div class="leg head"><span>交易标的</span><span>当前仓位</span><span></span><span>目标档位</span></div>{legs}
    <div class="order">{esc(d['action'])}。</div></div></div>
    <div class="recovery"><b>{'恢复条件' if d['light']!='绿' else '防御条件'}</b><span>{esc(recovery)}</span></div></header>"""


def heading(title,side=''):
    return f'<div class="section-head"><h2>{esc(title)}</h2>{side}</div>'


def breakdown(d):
    result=['<section id="signals">',heading('风险温度分解', f'<small>可用权重 {d["available"]} / 100</small>')]
    for row,part in zip(measures(d),d['breakdown'].values()):
        name,date,reading,_=row
        pts,cap=part['points'],part['max']
        val,_,rank=reading.partition(' · ')
        if val.startswith('—'):
            val='—'
        result.append(f"""<div class="measure"><div>{esc(name)}<small>{date}</small></div>
        <div class="val">{esc(val)}<small>{esc(rank)}</small></div>
        <div class="points"><div class="bar"><div class="fill" style="width:{100*pts/cap:.2f}%"></div></div>
        <b>{pts}<i> / {cap}</i></b></div></div>""")
    if d['missing']!='无':
        result.append(f'<p class="caption"><span class="missing">缺项　{esc(d["missing"])}</span>　缺失项不补分。</p>')
    else:
        result.append('<p class="caption">六项数据齐全。黄灯阈值 35 分，红灯 60 分。急跌与恢复条件另计。</p>')
    return ''.join(result)+'</section>'


def environment(stats):
    ctx=stats['context']
    d=stats['today']
    m=ctx['micro_mean']
    if m is None:
        label='个股对照不足'
    else:
        label=f"微盘样本 {int(ctx['count'])} / 400 只"
    values=[('中证 2000 · 近 5 日',pct(ctx['small5'],True)),('沪深 300 · 近 5 日',pct(ctx['big5'],True)),
            ('微盘均值 · 当日',pct(m,True)),('跌幅 ≥ 5% 的样本占比',pct(ctx['micro_tail']))]
    result=['<section class="market">',heading('市场与微盘压力',f'<small>{label}</small>'),'<div class="metrics">']
    result.extend(f'<div><span>{k}</span><strong>{v}</strong></div>' for k,v in values)
    result.append(f'</div><p class="reading">{esc(ctx["note"])}</p>')
    if m is None:
        result.append('<p class="interpret">微盘截面未覆盖或有效数不足 380 只，当前仅评估宽基风险。</p>')
    elif m<=-.05:
        result.append('<p class="interpret">微盘均跌已达 5% 压力线。收盘信号只能改变下一次开盘之后的风险。</p>')
    elif d['light']=='红':
        result.append('<p class="interpret">微盘均跌未达到 5% 的单日压力线，红灯提示风格风险。</p>')
    if d['light']=='红' and (d['readings']['concentration_change'] is not None and d['readings']['concentration_change']<=0):
        result.append('<p class="interpret">成交额集中度未高于此前 20 日均值，尚未确认资金向头部集中。</p>')
    result.append('<p class="caption">微盘样本为上个交易日市值最小的 400 只沪深 A 股。该对照不参与计分。</p></section>')
    return ''.join(result)


def signal_strip(tables):
    rows=tables['signals'].tail(5)
    result=['<section>',heading('近期灯号','<small>收盘读数 · 下一次开盘生效</small>'),'<div class="track">']
    for t,r in rows.iterrows():
        score='—' if pd.isna(r.score) else f'{int(r.score)}'
        _,color,bg=COLORS[r.light]
        target='暂停' if pd.isna(r.target_small) else f'小盘 {r.target_small:.0%}'
        result.append(f"""<div class="tick" title="{esc(r.trigger)}" style="--wash:{bg};--signal:{color}">
        <div class="row"><time>{day(t)[5:].replace('-','/')}</time><span class="light-name"><i class="lamp"></i>{r.light}灯</span></div>
        <div class="row"><strong>{score}</strong><p>{target}</p></div></div>""")
    return ''.join(result)+'</div></section>'


def html_table(content):
    head,rows=content
    tr=['<div class="scroll" tabindex="0" role="region" aria-label="'+esc(head[0])+'对照表"><table><thead><tr>']
    tr.extend(f'<th scope="col">{esc(k)}</th>' for k in head)
    tr.append('</tr></thead><tbody>')
    for row in rows:
        cls=' class="strong"' if row[0] in ('留出全段','风险灯切换','冻结版') else ''
        tr.append(f'<tr{cls}>'+''.join(f'<td>{esc(k)}</td>' for k in row)+'</tr>')
    return ''.join(tr)+'</tbody></table></div>'


def performance(stats,tables):
    w=tables['windows']
    r=w[(w.rule=='switch') & (w.window=='留出全段')].iloc[0]
    e=stats['events']
    metrics=[('切换净收益',pct(r['return'],True)),('最大回撤',pct(r.mdd)),
             ('单边累计换手',f'{r.turnover:.2f} 倍'),('红灯误报率',pct(e['false_rate']))]
    line=''.join(f'<div><span>{name}</span><strong>{v}</strong></div>' for name,v in metrics)
    out=[f'<div class="part" id="history"><h2>历史留出检验</h2><small>{day(r.start)} — {day(r.end)}　·　{int(r.days)} 个交易日</small></div>',
         '<section><p class="verdict">'+esc(stats['verdict'])+'</p><div class="facts">'+line+'</div>',
         f'<p class="caption">相对小盘持有，收益差 {pp(r.net_delta)} 个百分点，最大回撤改善 {pp(r.mdd_saved)} 个百分点。'
         f'误报 {e["false"]} / {e["evaluated"]} 次，另有 {e["censored"]} 次待观察。</p>',spark(tables['nav'])]
    if len(tables['nav'])>60:
        out.append(spark(tables['nav'],True))
    return ''.join(out)+'</section>'


def webpage(stats,tables):
    d=stats['today']
    verify=stats['mode']=='verify'
    title='盘后风险灯 · 历史检验' if verify else '盘后风险灯'
    links='<a href="#history"><span>历史</span>检验</a><a href="#alarms">误报<span>与踏空</span></a><a href="#trials">候选<span>对照</span></a>' if verify else ''
    result=[f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <link rel="icon" href="data:,"><title>小微盘踩踏预警灯 · {day(d['as_of'])}</title><style>{STYLE}</style></head><body>
    <main id="top"><div class="mast"><div class="brand"><svg class="mark" aria-hidden="true" viewBox="0 0 32 32">
    <path d="M3 17h6l4-11 6 20 4-13 3 4h3" fill="none" stroke="white" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/></svg>
    <div><div class="eyebrow">QUANTSKILLS　 /　A 股风格防御</div><h1>小微盘踩踏预警灯</h1></div></div>
    <div class="meta"><time>{day(d['as_of'])}</time>收盘<div>{title}</div></div></div>
    <nav aria-label="报告目录"><a href="#today">开盘<span>计划</span></a><a href="#signals">指标<span>明细</span></a><a href="#rules"><span>交易</span>条件</a>{links}<span>研究用途 · 不自动下单</span></nav>""",
    trade_card(d),'<div class="pair">',breakdown(d),environment(stats),'</div>',signal_strip(tables)]
    sections={}
    for typ,value in blocks(stats,tables):
        if typ=='h':
            sections[value]=[]
            group=sections[value]
        else:
            group.append((typ,value))
    def render(items):
        return ''.join(html_table(v) if k=='table' else '<p>'+esc(v)+'</p>' for k,v in items)
    def fold(title,items,anchor='',opened=False):
        attr=f' id="{anchor}"' if anchor else ''
        return f'<details{attr}{" open" if opened else ""}><summary>{esc(title)}</summary><div>{render(items)}</div></details>'
    result.append(fold('交易条件、恢复规则与数据覆盖',
                    [sections['下一次开盘'][-1],sections['这次要防什么'][-1],*sections['温度分解'][1:]],'rules',True))
    if verify:
        result.extend([performance(stats,tables),
            fold('冲击期、反弹期与年度表现',sections['历史留出检验'][1:],opened=True),
            fold('净值、换手与成本对照',sections['净值、换手与对照'],opened=True),
            fold('误报与踏空',sections['误报与踏空'],'alarms',True),
            fold('暴跌前已经减仓了吗',sections['暴跌前已经减仓了吗'],opened=True)])
        for name in ('红灯后继续下跌有多常见','上涨、普跌和反弹分别怎样'):
            if name in sections:
                result.append(fold(name,sections[name]))
        result.append(fold('复盘后提出的改动 · 只作跟踪',sections['复盘后提出的改动 · 只作跟踪'],'trials'))
        if '截至冻结日之后新增的交易日' in sections:
            result.append(fold('冻结日后的新增交易日',sections['截至冻结日之后新增的交易日'],opened=True))
    result.extend([fold('数据口径与使用限制',sections['口径与限制']),
        '<footer><span>PandaData CN　·　TS20261207D2D556　·　v1.1.1　·　仅供研究，不自动下单</span><a href="#top">返回顶部 ↑</a></footer>',
        '</main><script>',JS,'</script></body></html>'])
    return ''.join(result)
