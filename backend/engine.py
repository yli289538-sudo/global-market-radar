"""Deterministic OHLCV research rules. Scores are not probabilities or advice."""
from __future__ import annotations
from statistics import mean
from typing import Any
from datetime import datetime

REQUIRED = ("timestamp", "open", "high", "low", "close", "volume")
class DataQualityError(ValueError): pass

def _num(v: Any, field: str) -> float:
    try: n = float(v)
    except (TypeError, ValueError): raise DataQualityError(f"字段 {field} 不是有效数字")
    if not (float('-inf') < n < float('inf')): raise DataQualityError(f"字段 {field} 不是有限数字")
    return n

def _time_key(v: Any):
    if isinstance(v, (int, float)): return (0, float(v))
    s = str(v).strip()
    try:
        d = datetime.fromisoformat(s.replace('Z', '+00:00'))
        if d.tzinfo is None: raise DataQualityError("时间戳必须包含时区")
        return (0, d.timestamp())
    except ValueError:
        raise DataQualityError("时间戳必须是 Unix 时间或带时区的 ISO-8601")

def validate_bars(bars: list[dict[str, Any]], min_bars: int = 30) -> list[dict[str, float]]:
    if not isinstance(bars, list) or len(bars) < min_bars: raise DataQualityError(f"至少需要 {min_bars} 根K线")
    out=[]; prev=None
    for i, raw in enumerate(bars):
        if not isinstance(raw, dict): raise DataQualityError(f"第 {i+1} 根K线格式错误")
        missing=[k for k in REQUIRED if k not in raw]
        if missing: raise DataQualityError(f"第 {i+1} 根K线缺少字段: {', '.join(missing)}")
        key=_time_key(raw['timestamp'])
        if prev is not None and key <= prev: raise DataQualityError("K线时间必须严格递增且不能重复")
        prev=key
        row={k:_num(raw[k],k) for k in REQUIRED if k!='timestamp'}; row['timestamp']=raw['timestamp']
        if row['low'] <= 0 or row['close'] <= 0 or row['volume'] < 0: raise DataQualityError(f"第 {i+1} 根K线价格或成交量无效")
        if row['low'] > min(row['open'],row['close']) or row['high'] < max(row['open'],row['close']) or row['high'] < row['low']: raise DataQualityError(f"第 {i+1} 根K线 OHLC 关系错误")
        out.append(row)
    return out

def sma(values, period): return mean(values[-period:])
def rsi(closes, period=14):
    diffs=[closes[i]-closes[i-1] for i in range(len(closes)-period,len(closes))]
    gains=sum(max(x,0) for x in diffs)/period; losses=sum(max(-x,0) for x in diffs)/period
    if losses == 0: return 100.0 if gains else 50.0
    return 100-100/(1+gains/losses)

def analyze_bars(symbol, market, bars, source='user_supplied', delay_seconds=None):
    b=validate_bars(bars); c=[x['close'] for x in b]; v=[x['volume'] for x in b]; h=[x['high'] for x in b]; l=[x['low'] for x in b]
    last=b[-1]; ma20=sma(c,20); ma30=sma(c,30); avgv=mean(v[-21:-1]); rv=last['volume']/avgv if avgv else 0
    chg=(c[-1]/c[-2]-1)*100; hi=max(h[-21:-1]); lo=min(l[-21:-1]); strength=rsi(c)
    breakout=last['close']>hi; breakdown=last['close']<lo
    trend_up=last['close']>ma20 and ma20>ma30; trend_down=last['close']<ma20 and ma20<ma30
    vol_ok=rv>=1.5; momentum_up=chg>0 and strength>=55; momentum_down=chg<0 and strength<=45
    # Scores are transparent rule points, not calibrated probabilities.
    bull=(30 if breakout else 0)+(25 if trend_up else 0)+(25 if vol_ok else 0)+(20 if momentum_up else 0)
    bear=(30 if breakdown else 0)+(25 if trend_down else 0)+(25 if vol_ok else 0)+(20 if momentum_down else 0)
    if breakout and trend_up and vol_ok: signal='放量趋势突破观察'
    elif breakdown and trend_down and vol_ok: signal='放量趋势跌破观察'
    elif last['close']>ma20 and c[-2]<=ma20: signal='站回SMA20观察（反转候选）'
    elif last['close']<ma20 and c[-2]>=ma20: signal='跌破SMA20观察（转弱候选）'
    else: signal='暂不触发'
    triggered=signal!='暂不触发'
    evidence=[]
    if breakout: evidence.append(f'收盘价突破前20根K线高点 {hi:.4f}')
    if breakdown: evidence.append(f'收盘价跌破前20根K线低点 {lo:.4f}')
    if trend_up: evidence.append('价格高于SMA20且SMA20高于SMA30')
    if trend_down: evidence.append('价格低于SMA20且SMA20低于SMA30')
    if vol_ok: evidence.append(f'成交量为前20根均量的 {rv:.2f} 倍')
    if momentum_up or momentum_down: evidence.append(f'单根涨跌幅 {chg:.2f}%，RSI(14)={strength:.1f}')
    return {'symbol':symbol,'market':market,'as_of':last['timestamp'],'source':source,'delay_seconds':delay_seconds,'data_bars':len(b),
      'data_quality':'结构校验通过；数据来源真实性、授权及完整性未验证','last_close':last['close'],'change_pct':round(chg,3),'rsi14':round(strength,2),
      'sma20':round(ma20,4),'sma30':round(ma30,4),'relative_volume':round(rv,3),'prior_20_high':round(hi,4),'prior_20_low':round(lo,4),
      'bull_score':bull,'bear_score':bear,'score':max(bull,bear),'score_type':'规则分，不是概率','signal':signal,'triggered':triggered,'evidence':evidence,
      'counter_evidence':(['RSI偏高，注意短线过热'] if strength>=75 else [])+(['RSI偏低，注意急跌后的波动'] if strength<=25 else [])+(['成交量未达前20根均量1.5倍'] if not vol_ok else [])+(['未满足突破/跌破与趋势共振条件'] if not (breakout and trend_up or breakdown and trend_down) else []),
      'watch_level':round(hi if bull>=bear else lo,4),'invalidation_level':round(ma20,4),
      'confidence_note':'规则分不代表上涨/下跌概率；尚未进行样本外回测校准，不可单独作为交易依据。','live_data':False}
