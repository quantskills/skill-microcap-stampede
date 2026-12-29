"""人工构造的边界条件。测试用例不参与任何报告的行情或收益。"""
import sys
import unittest
import tempfile
from pathlib import Path
import numpy as np
import pandas as pd
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from data_cn import normalize, QualityError, sha
from lights import features, decide, historical_rank
from analysis_cn import evaluate
from run import archive, load_snapshot


def toy(n=50):
    dates=[*pd.bdate_range('20230814','20231229'),*pd.bdate_range('20240102',periods=n)]
    date_list=[d.strftime('%Y%m%d') for d in dates]
    d=pd.DataFrame(index=pd.Index(date_list,name='date'))
    d['next_trade_date']=date_list[1:]+['20990101']
    for field,value in dict(idx_s=100.,idx_b=100.,pb_s=2.,pb_b=1.3,n_stock=5100,
         n_top=255,amount=1e12,concentration=.4,n_margin=3000,margin=1.3e12,size=.0).items():
        d[field]=value
    for leg in ['s','b']:
        for k,x in dict(open=100.,close=100.,volume=1e7,amount=1e9,limit_down=90.,limit_up=110.,cum_adj_factor=1.).items():
            d[leg+'_'+k]=x
    return d


class TestRisk(unittest.TestCase):
    def test_rank_is_trailing(self):
        x=pd.Series([0.]*39+[1.,.5,3.])
        rank=historical_rank(x)
        self.assertTrue(pd.isna(rank.iloc[39]))
        self.assertEqual(rank.iloc[40],39/40)
        self.assertEqual(rank.iloc[41],1.)

    def test_red_recovery_and_missing(self):
        f=features(toy()).tail(9).copy()
        f['value_pts']=0
        f.loc[f.index[0],['ret1','rel1']]=[-.05,-.02]
        f.loc[f.index[2],'size_ready']=False
        f.loc[f.index[6],'price_ready']=False
        a=decide(f)
        self.assertEqual(''.join(a.light),'红红红红黄黄灰黄黄')
        self.assertTrue(np.isnan(a.score.iloc[6]) and np.isnan(a.target_small.iloc[6]))
        f['size_ready']=f['price_ready']=True
        self.assertEqual(''.join(decide(f).light[:6]),'红红黄黄黄绿')

    def test_price_gate_and_tier_boundary(self):
        f=features(toy()).tail(4).copy()
        f['value_pts']=0
        f.iloc[0,f.columns.get_loc('spread_pts')]=25
        f.iloc[0,f.columns.get_loc('credit_pts')]=10
        f.loc[f.index[1],['draw_pts','spread_pts','credit_pts']]=[25,25,10]
        self.assertEqual(''.join(decide(f).light[:2]),'黄红')
        f.loc[f.index[0],['loss20','rel5']]=[.08,-.02]
        self.assertEqual(decide(f).light.iloc[0],'红')

    def test_no_forward_information(self):
        d=toy()
        d.loc['20240111','idx_s']=89
        first=decide(features(d))
        n=d.index.get_loc('20240112')
        d.loc['20240112':,['pb_s','margin','size']]=[11.,1e12,.01]
        d.loc['20240115':,['idx_s','concentration']]=[42.,.9]
        new=decide(features(d))
        pd.testing.assert_frame_equal(first.iloc[:n+1],new.iloc[:n+1])
        self.assertAlmostEqual(new.loc['20240115','size3'],.01)
        pd.testing.assert_frame_equal(new.iloc[:n+1],decide(features(d.iloc[:n+1])))

    def test_invalid_last_trading_date(self):
        for value in [None,'NaN','20240230','20200101']:
            d=toy()
            d.loc[d.index[-1],'next_trade_date']=value
            with self.assertRaises(QualityError):
                features(d)

    def test_coverage_and_shrinkage(self):
        d=toy()
        d.loc[d.index[-2],['margin','size']]=np.nan
        self.assertEqual(decide(features(d)).light.iloc[-1],'灰')
        d=toy()
        d.loc[d.index[-1],'n_stock']=4000
        self.assertEqual(decide(features(d)).light.iloc[-1],'灰')
        d=toy()
        d['pb_s']=np.nan
        r=decide(features(d)).iloc[-1]
        self.assertEqual(r.available,90)
        self.assertTrue(r.value_pts==0 and '估值' in r.missing)
        with self.assertRaises(QualityError):
            features(d.drop(index=d.index[-2]))

    def test_real_amount_and_universe(self):
        d=pd.DataFrame({'date':['20240102']*23,
          'symbol':[f'600{i:03d}.SH' for i in range(21)]+['510300.SH','920001.BJ'],
          'amount':[10.]*19+[30.,60.,100.,200.]})
        tmp=normalize('stock',d).iloc[0]
        self.assertEqual(tmp.n_stock,21)
        self.assertEqual(tmp.n_top,2)
        self.assertAlmostEqual(tmp.concentration,90/280)
        with self.assertRaises(QualityError):
            normalize('stock',pd.concat([d,d]))
        with self.assertRaises(QualityError):
            normalize('stock',d.drop(columns='amount'))
        m=d.rename(columns={'amount':'margin_balance'})
        m['margin_type']='cash'
        audit={}
        self.assertEqual(normalize('margin',pd.concat([m,m]),audit).iloc[0].margin,280)
        self.assertEqual(audit['identical_margin_rows_removed'],{'20240102':21})
        with self.assertRaises(QualityError):
            normalize('margin',pd.concat([m,m.assign(margin_balance=11.)]))

    def test_size_column_and_snapshot_tamper(self):
        for col in ['dly_return','return']:
            d=pd.DataFrame({'date':['20240201'],'factor':['SIZE'],col:[.01]})
            self.assertEqual(normalize('size',d)['size'].iloc[0],.01)
        d=toy()
        with tempfile.TemporaryDirectory() as temp:
            proof={'provider':'PandaData CN','through':d.index[-1]}
            folder=archive(d,proof,Path(temp))
            s,_=load_snapshot(folder,proof['input_sha256'])
            self.assertEqual(s.shape,d.shape)
            path=folder/'panel.csv'
            path.write_bytes(path.read_bytes()+b'\n')
            with self.assertRaises(QualityError):load_snapshot(folder)

    def test_manual_increase_blocked_when_factor_is_missing(self):
        d=toy()
        d.loc[d.index[-2],'size']=np.nan
        stats,_=evaluate(d,'daily',100000,0)
        self.assertEqual(stats['today']['target_small'],1.)
        self.assertEqual(stats['today']['delta_small'],0.)
        self.assertTrue(stats['today']['paused'])

    def test_manual_allocation_and_empty_events(self):
        d=toy()
        s,_=evaluate(d,'daily',100000,0)
        self.assertEqual(s['today']['delta_small'],1.)
        self.assertIn('100,000',s['today']['action'])
        a,t=evaluate(d,'verify')
        self.assertIsNone(a['events']['false_rate'])
        self.assertTrue(t['red_windows'].empty)
        self.assertTrue(t['nav'].eq(1.).all().all())


if __name__=='__main__':
    unittest.main()
