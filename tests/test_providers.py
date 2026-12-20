import unittest
from datetime import datetime, timezone
from backend.providers import normalize_quote, compare_quotes, ProviderError

NOW='2026-12-20T10:00:00Z'
def q(source, price=100.0, upstream=None, time=NOW, state='delayed'):
    return {'symbol':'AAPL','market':'US','price':price,'currency':'USD','exchange_time':time,
            'received_at':NOW,'source':source,'upstream_source':upstream,'data_state':state}
class ProviderTests(unittest.TestCase):
    def test_normalize_and_delay(self):
        x=normalize_quote(q('feed-a',time='2026-12-20T09:59:00Z'))
        self.assertEqual(x['delay_seconds'],60); self.assertEqual(x['market'],'US')
    def test_reject_naive_timestamp(self):
        with self.assertRaises(ProviderError): normalize_quote(q('a',time='2026-12-20T09:59:00'))
    def test_reject_nonpositive_price(self):
        with self.assertRaises(ProviderError): normalize_quote(q('a',price=0))
    def test_consistent_independent_sources(self):
        r=compare_quotes([q('a',100),q('b',100.2)])
        self.assertEqual(r['status'],'consistent'); self.assertTrue(r['allow_high_confidence'])
    def test_same_upstream_not_independent(self):
        r=compare_quotes([q('api-a',100,'vendor-x'),q('api-b',100,'vendor-x')])
        self.assertEqual(r['status'],'not_independent'); self.assertFalse(r['allow_high_confidence'])
    def test_price_conflict_blocks_confidence(self):
        r=compare_quotes([q('a',100),q('b',103)])
        self.assertEqual(r['status'],'conflict_or_stale'); self.assertFalse(r['allow_high_confidence'])
    def test_mismatched_symbols_rejected(self):
        b=q('b'); b['symbol']='MSFT'
        with self.assertRaises(ProviderError): compare_quotes([q('a'),b])
if __name__=='__main__': unittest.main()

class AdapterContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_finnhub_requires_key(self):
        from backend.providers import FinnhubAdapter, ProviderUnavailable
        with self.assertRaises(ProviderUnavailable):
            await FinnhubAdapter(api_key='').get_quote('AAPL')
    async def test_twelvedata_requires_key(self):
        from backend.providers import TwelveDataAdapter, ProviderUnavailable
        with self.assertRaises(ProviderUnavailable):
            await TwelveDataAdapter(api_key='').get_quote('AAPL')
    async def test_ashare_adapter_marks_date_only_not_live_verified(self):
        from unittest.mock import patch, AsyncMock
        from backend.providers import AShareDataAdapter
        payload={'ok':True,'data':[{'date':'2026-12-18','last':123.4,'volume':88,'amount':9999}]}
        with patch('backend.providers._get_json', new=AsyncMock(return_value=payload)):
            q=await AShareDataAdapter().get_quote('sh600519','600519','CN','CNY')
        self.assertEqual(q['data_state'],'timestamp_unverified')
        self.assertIsNone(q['exchange_time'])
        self.assertEqual(q['volume_unit'],'lots')
    async def test_ashare_stale_flag_preserved(self):
        from unittest.mock import patch, AsyncMock
        from backend.providers import AShareDataAdapter
        payload={'ok':True,'stale':True,'stale_age_s':320,'data':[{'date':'2026-12-18','last':123.4}]}
        with patch('backend.providers._get_json', new=AsyncMock(return_value=payload)):
            q=await AShareDataAdapter().get_quote('sh600519','600519','CN','CNY')
        self.assertTrue(q['raw_flags']['stale'])

class TimestampSafetyTests(unittest.TestCase):
    def test_unverified_quote_may_preserve_missing_exchange_time(self):
        raw={'symbol':'AAPL','market':'US','price':100,'currency':'USD','source':'feed','exchange_time':None,'data_state':'unverified'}
        x=normalize_quote(raw)
        self.assertIsNone(x['exchange_time'])
        self.assertIsNone(x['delay_seconds'])
    def test_missing_timestamp_cannot_claim_realtime(self):
        raw={'symbol':'AAPL','market':'US','price':100,'currency':'USD','source':'feed','exchange_time':None,'data_state':'realtime'}
        with self.assertRaises(ProviderError): normalize_quote(raw)
    def test_unverified_quotes_never_enable_high_confidence(self):
        a={'symbol':'AAPL','market':'US','price':100,'currency':'USD','source':'feed-a','exchange_time':None,'data_state':'unverified'}
        b={**a,'source':'feed-b'}
        r=compare_quotes([a,b])
        self.assertFalse(r['allow_high_confidence'])
        self.assertEqual(r['status'],'conflict_or_stale')


class DiagnosticsSecurityTests(unittest.TestCase):
    def test_diagnostics_disabled_without_server_token(self):
        import os
        from fastapi.testclient import TestClient
        from backend.main import app
        old=os.environ.pop('DIAGNOSTICS_TOKEN',None)
        try:
            response=TestClient(app).get('/api/v1/providers/diagnostics')
            self.assertEqual(response.status_code,503)
        finally:
            if old is not None: os.environ['DIAGNOSTICS_TOKEN']=old

    def test_diagnostics_rejects_wrong_token(self):
        import os
        from fastapi.testclient import TestClient
        from backend.main import app
        old=os.environ.get('DIAGNOSTICS_TOKEN')
        os.environ['DIAGNOSTICS_TOKEN']='test-secret'
        try:
            response=TestClient(app).get('/api/v1/providers/diagnostics',headers={'X-Diagnostics-Token':'wrong'})
            self.assertEqual(response.status_code,401)
        finally:
            if old is None: os.environ.pop('DIAGNOSTICS_TOKEN',None)
            else: os.environ['DIAGNOSTICS_TOKEN']=old
