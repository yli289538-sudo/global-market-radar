import unittest
from backend.engine import analyze_bars, validate_bars, DataQualityError

def sample_bars(n=40):
    rows=[]
    for i in range(n):
        close=100+i*.3
        if i==39: close=113.0
        rows.append({'timestamp':f'2026-01-{(i//24)+1:02d}T{i%24:02d}:00:00Z','open':close-.1,'high':close+.2,'low':close-.2,'close':close,'volume':1000 if i<39 else 2200})
    return rows
class EngineTests(unittest.TestCase):
    def test_valid_analysis_returns_directional_scores(self):
        r=analyze_bars('TEST','US',sample_bars()); self.assertIn(r['score'],range(101)); self.assertIn('confidence_note',r); self.assertFalse(r['live_data'])
    def test_insufficient_bars_rejected(self):
        with self.assertRaises(DataQualityError): validate_bars(sample_bars(10))
    def test_invalid_ohlc_rejected(self):
        x=sample_bars(); x[-1]['high']=1
        with self.assertRaises(DataQualityError): validate_bars(x)
    def test_duplicate_time_rejected(self):
        x=sample_bars(); x[-1]['timestamp']=x[-2]['timestamp']
        with self.assertRaises(DataQualityError): validate_bars(x)
    def test_naive_timestamp_rejected(self):
        x=sample_bars(); x[-1]['timestamp']='2026-01-02T10:00:00'
        with self.assertRaises(DataQualityError): validate_bars(x)
    def test_nan_rejected(self):
        x=sample_bars(); x[-1]['close']=float('nan')
        with self.assertRaises(DataQualityError): validate_bars(x)
    def test_numeric_timestamp_order(self):
        x=sample_bars();
        for i,row in enumerate(x): row['timestamp']=i
        self.assertEqual(len(validate_bars(x)),40)
if __name__=='__main__': unittest.main()
