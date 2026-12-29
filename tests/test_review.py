"""人工序列仅验证实现。实际分析使用国内 PandaData。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from test_lights import toy
from analysis_cn import evaluate
from lights import features,decide
from microcap import cohort,limits,augment
from reporting import markdown,webpage
from review import trial_lights
from data_cn import CUTOFF


class Review(unittest.TestCase):
    def test_micro_lag_and_missing(self):
        base=pd.DataFrame({'market_cap':np.arange(1,4101),'close':100.,'volume':1.},
                          index=['%06d.SZ'%i for i in range(4100)])
        now=base.copy()
        now.market_cap=now.market_cap[::-1].to_numpy()
        now.iloc[:400,1]=90.
        now.iloc[:20,2]=0
        stats,idx=cohort(base,now)
        self.assertAlmostEqual(stats['mc_mean'],-.10)
        self.assertEqual(stats['mc_count'],380)
        self.assertEqual(idx.tolist(),base.index[:400].tolist())
        now.iloc[20,2]=0
        self.assertTrue(np.isnan(cohort(base,now)[0]['mc_mean']))

    def test_raw_limit_requires_volume(self):
        raw=pd.DataFrame(dict(symbol=['s1','s2','s3','s4'],date='20240205',
            open=[9,9,10,9],close=[9,10,9,9],high=[9,10,10,9],volume=[10,20,30,0],limit_down=9))
        info=limits(raw,['s1','s2','s3','s4','s5'],'20240205')
        self.assertEqual(list(info.values()),[3,2,2,1])

    def test_daily_cohort_uses_two_days(self):
        calls=[]
        class API:
            @staticmethod
            def get_factor(**params):
                calls.append(params)
                return pd.DataFrame({'symbol':['%06d.SZ'%i for i in range(4000)]*2,
                  'date':['20240301']*4000+['20240304']*4000,'volume':1.,'market_cap':1.,
                  'close':[1.]*4000+[1.1]*4000})
        with tempfile.TemporaryDirectory() as root:
            x,_=augment(API(),'test',root,pd.Index(['20240301','20240304']),False)
            self.assertEqual(x.index.tolist(),['20240304'])
            self.assertEqual(calls[0]['start_date'],'20240301')
            self.assertAlmostEqual(x.mc_mean.iloc[0],.1)

    def test_shadow_transition_and_missing(self):
        p=toy()
        p.idx_s=100.+np.arange(len(p))
        z=decide(features(p))
        z.loc[z.index[-5:],'light']=list('绿红红灰红')
        z.loc[z.index[-1],'credit_ready']=False
        s=trial_lights(p,z)
        self.assertEqual(''.join(s.confirm.iloc[-5:]),'绿黄红灰红')
        self.assertEqual(''.join(s.early.iloc[-5:]),'绿黄黄灰红')
        self.assertTrue(s.iloc[-2].eq('灰').all())
        short=trial_lights(p.iloc[:-2],z.iloc[:-2])
        pd.testing.assert_frame_equal(s.iloc[:-2],short)

    def test_does_not_change_original_light_or_book(self):
        p=toy()
        p.loc['20240111','idx_s']=90.
        s,t=evaluate(p,'verify')
        p['mc_mean']=0.
        p.loc[['20240110','20240111','20240130'],'mc_mean']=-.08
        p['mc_count']=400
        p['mc_missing']=0
        p['mc_tail']=.2
        s2,t2=evaluate(p,'verify')
        for name in ('signals','ledger','nav','windows','trades','red_windows','episodes'):
            pd.testing.assert_frame_equal(t[name],t2[name])
        self.assertEqual(s2['diagnostics']['micro']['days'],3)
        self.assertEqual(s2['diagnostics']['micro']['onsets'],2)
        self.assertEqual(s2['diagnostics']['normal_n'],41)
        self.assertEqual(t2['timing'].next10_low.isna().sum(),9)
        self.assertIn('复盘后提出',markdown(s2,t2))
        self.assertIn('急跌',webpage(s,t))
        json.dumps(s2,allow_nan=False)

    def test_no_data_in_very_short_verification(self):
        s,t=evaluate(toy(1),'verify')
        self.assertEqual(s['diagnostics']['normal_n'],0)
        self.assertIn('未覆盖',markdown(s,t))
        json.dumps(s,allow_nan=False)

    def test_future_rows_separate(self):
        p=toy(785)
        p.loc['20261229':,'idx_s']=60.
        stats,t=evaluate(p,'verify')
        self.assertEqual(t['forward'].iloc[0].date,'20261229')
        self.assertTrue(t['timing'].date.le(CUTOFF).all())
        self.assertTrue(t['variants'].end.le(CUTOFF).all())
        self.assertEqual(t['forward'].iloc[0].signal_date,CUTOFF)
        self.assertIn('新增观察日',markdown(stats,t))
        self.assertTrue(t['forward'].iloc[0]['switch']==1.)




class Retry(unittest.TestCase):
    def test_timeout_retries_once_without_reusing_old_results(self):
        from unittest.mock import patch
        from data_cn import _SlowBatch,safe_call,QualityError
        attempts=[]
        def calendar():
            attempts.append(1)
            if len(attempts)==1:
                raise _SlowBatch()
            return 'fresh'
        def pending():
            attempts.append(1)
            raise _SlowBatch()
        with patch('data_cn.time.sleep'):
            self.assertEqual(safe_call(calendar),'fresh')
            self.assertEqual(len(attempts),2)
            with self.assertRaises(QualityError):
                safe_call(pending)
            self.assertEqual(len(attempts),4)


if __name__=='__main__':
    unittest.main()
