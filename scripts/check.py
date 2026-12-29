"""无网络复核快照、脚本版本、输出文件和资金勾稽。"""
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
from data_cn import sha,require,CUTOFF
from run import ROOT,load_snapshot
from lights import features,decide
from analysis_cn import evaluate


def check(out,snapshot):
    meta=json.loads((out/'meta.json').read_text(encoding='utf8'))
    for base,files in [(ROOT,meta['code_sha256']),(out,meta['output_sha256'])]:
        for key,digest in files.items():
            path=(base/key).resolve()
            require(base.resolve() in path.parents and sha(path.read_bytes())==digest,f'指纹不一致 {key}')
    panel,_=load_snapshot(snapshot,meta['input_sha256'])
    reads=json.loads((out/'sources.json').read_text(encoding='utf8'))
    require(reads['input_sha256']==meta['input_sha256'],'数据指纹不一致')
    opts=meta['parameters']
    expected,tables=evaluate(panel,meta['mode'],opts['capital'],opts['current_small_pct'])
    report=json.loads((out/'report.json').read_text(encoding='utf8'))
    require(report==expected,'报告与重算不符')
    for name,t in tables.items():
        regenerated=t.to_csv(index=name in ('signals','nav','ledger','trades'),float_format='%.12g',
                             lineterminator='\n').encode('utf-8-sig')
        require(sha(regenerated)==meta['output_sha256'][name+'.csv'],name+' 重算不符')
    from review import trial_lights
    full_lights=decide(features(panel))
    trial=trial_lights(panel,full_lights)
    prefix=0
    for end in ('20240110','20240208','20241231','20250630','20260925',CUTOFF):
        if end>=panel.index[-1]:
            continue
        earlier=decide(features(panel.loc[:end])).loc['20231229':]
        pd.testing.assert_frame_equal(earlier,tables['signals'].loc[:end],check_exact=True)
        sub=panel.loc[:end]
        pd.testing.assert_frame_equal(trial_lights(sub,decide(features(sub))),trial.loc[:end],check_exact=True)
        prefix+=1
    if meta['mode']=='verify':
        b=tables['ledger']
        f=panel.loc['20231229':]
        # 独立按初始 ETF 等值份额复核基线和各半净值。
        paths=[]
        for leg in ('s','b'):
            mark=f[leg+'_close']*f[leg+'_cum_adj_factor']
            paths.append((mark/mark.iloc[0]).iloc[1:].to_numpy())
        same=lambda left,right: np.testing.assert_allclose(left,right,rtol=2e-11,atol=2e-12)
        same(paths[0],b.base_nav)
        same((paths[0]+paths[1])/2,tables['nav'].half)
        same(b.open_nav-b.sold+b.bought,b.after_nav)
        same((b.sold+b.bought)*.001,b.fee)
        same(b.after_nav+b.fee,b.open_nav)
        same((1+b.ret).cumprod(),b.nav)
        same(tables['episodes'].turnover.sum(),b.loc[:CUTOFF].turnover.sum())
        bars=tables['timing']
        same(bars.prior_weight,b.s_weight.shift(fill_value=1.).loc[:CUTOFF])
        same(bars.open_weight,b.s_after.loc[:CUTOFF])
        same(bars.etf_return,(b.base_nav/b.base_nav.shift(fill_value=1.)-1).loc[:CUTOFF])
        # 直接以 10 个收盘切片交叉校验滚动标签，尾端不得偷用截止日之后的数据。
        independent=[b.base_nav.iloc[i:i+10].min()/b.base_open.iloc[i]-1 for i in range(len(bars)-9)]
        same(bars.next10_low.dropna(),independent)
        for row in tables['windows'].itertuples():
            v=tables['nav'][row.rule]
            before=v.loc[v.index<row.start]
            path=np.r_[float(before.iloc[-1]) if len(before) else 1.,v.loc[row.start:row.end]]
            same(path[-1]/path[0],row.nav)
            same(min(path/np.maximum.accumulate(path)-1),row.mdd)
    return dict(verified=True,mode=meta['mode'],as_of=meta['as_of'],snap=meta['input_sha256'],
                unchanged_prefixes=prefix,outputs=len(meta['output_sha256']),recomputed_tables=len(tables))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--snapshot',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    a=p.parse_args()
    print(json.dumps(check(a.out.expanduser(),a.snapshot.expanduser()),ensure_ascii=False))
