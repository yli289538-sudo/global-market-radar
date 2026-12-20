"""Global Market Radar API. Live feeds remain disabled until independently verified."""
from datetime import datetime, timezone
import os, time, hmac
from typing import Any
from fastapi import FastAPI, HTTPException, Header
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, ConfigDict
from backend.engine import analyze_bars, DataQualityError
from backend.providers import normalize_quote, compare_quotes, ProviderError, ProviderUnavailable, AShareDataAdapter, TwelveDataAdapter, FinnhubAdapter

APP_VERSION='2.3.1-alpha'
app=FastAPI(title='Global Market Radar API',version=APP_VERSION,description='Research support only; optional provider adapters require explicit configuration.')
origins=[x.strip() for x in os.getenv('CORS_ORIGINS','http://localhost:8000,http://127.0.0.1:8000').split(',') if x.strip()]
app.add_middleware(CORSMiddleware,allow_origins=origins,allow_methods=['GET','POST'],allow_headers=['Content-Type','Authorization'])
MARKETS=[{'id':'CN','name':'A股','priority':'primary','timezone':'Asia/Shanghai','status':'provider_required'},{'id':'US','name':'美股','priority':'primary','timezone':'America/New_York','status':'provider_required'},{'id':'HK','name':'港股','priority':'secondary','timezone':'Asia/Hong_Kong','status':'provider_required'}]
def utc_now(): return datetime.now(timezone.utc).isoformat()
class AnalysisRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    symbol:str=Field(min_length=1,max_length=32,pattern=r'^[A-Za-z0-9.\-^_]+$')
    market:str=Field(pattern='^(CN|US|HK)$')
    source:str=Field(default='user_supplied',max_length=100)
    delay_seconds:int|None=Field(default=None,ge=0,le=86400)
    bars:list[dict[str,Any]]=Field(min_length=30,max_length=1000)
class QuoteInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    symbol:str=Field(min_length=1,max_length=32)
    market:str=Field(pattern='^(CN|US|HK)$')
    price:float=Field(gt=0)
    currency:str=Field(min_length=3,max_length=3)
    exchange_time:str|None=None
    received_at:str|None=None
    source:str=Field(min_length=1,max_length=100)
    upstream_source:str|None=Field(default=None,max_length=100)
    data_state:str=Field(default='unverified',max_length=20)
    unit:str=Field(default='price_per_share',max_length=40)
class CrossCheckRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    quotes:list[QuoteInput]=Field(min_length=1,max_length=10)
    tolerance_pct:float=Field(default=0.5,ge=0,le=20)
    max_age_seconds:int=Field(default=900,ge=0,le=86400)
@app.get('/health')
def health(): return {'status':'ok','version':APP_VERSION,'utc':utc_now()}
@app.get('/api/v1/status')
def status(): return {'version':APP_VERSION,'phase':'P1_provider_adapter_groundwork','mode':'adapters_available_not_enabled','live_data':False,'signals_enabled':False,'updated_at':utc_now(),'markets':MARKETS,'message':'已提供可选供应商适配器；尚未配置密钥或完成外部实时连通性验证，不能发布实时信号。'}
@app.get('/api/v1/markets')
def markets(): return {'items':MARKETS,'live_data':False,'as_of':utc_now()}
@app.get('/api/v1/signals')
def signals(): return {'items':[],'count':0,'live_data':False,'mode':'no_verified_provider','note':'无经验证的实时行情输入，不发布真实信号。'}
@app.get('/api/v1/news')
def news(): return {'items':[],'live_data':False,'note':'新闻供应商尚未配置。'}
@app.post('/api/v1/data/normalize-quote')
def quote_normalize(req:QuoteInput):
    try: return normalize_quote(req.model_dump())
    except ProviderError as exc: raise HTTPException(status_code=422,detail=str(exc))
@app.post('/api/v1/data/cross-check')
def quote_cross_check(req:CrossCheckRequest):
    try: return compare_quotes([q.model_dump() for q in req.quotes],req.tolerance_pct,req.max_age_seconds)
    except ProviderError as exc: raise HTTPException(status_code=422,detail=str(exc))
@app.post('/api/v1/analyze')
def analyze(req:AnalysisRequest):
    try:
        result=analyze_bars(req.symbol,req.market,req.bars,req.source,req.delay_seconds)
        result['mode']='user_supplied_bars_unverified'; return result
    except DataQualityError as exc: raise HTTPException(status_code=422,detail=str(exc))


@app.get('/api/v1/providers/diagnostics')
async def provider_diagnostics(x_diagnostics_token: str | None = Header(default=None)):
    """On-demand upstream smoke test. Protected to prevent public quota abuse."""
    expected = os.getenv('DIAGNOSTICS_TOKEN', '')
    if not expected:
        raise HTTPException(status_code=503, detail='Provider diagnostics are disabled: set DIAGNOSTICS_TOKEN on the server.')
    if not x_diagnostics_token or not hmac.compare_digest(x_diagnostics_token, expected):
        raise HTTPException(status_code=401, detail='Invalid diagnostics token.')

    checks = []
    async def probe(name: str, call):
        started = time.perf_counter()
        try:
            quote = await call()
            elapsed = round((time.perf_counter() - started) * 1000, 1)
            checks.append({'provider': name, 'status': 'reachable_unverified', 'latency_ms': elapsed,
                           'market': quote.get('market'), 'symbol': quote.get('symbol'),
                           'has_exchange_time': bool(quote.get('exchange_time')),
                           'data_state': quote.get('data_state'),
                           'note': 'HTTP响应成功不等于行情实时性或授权已验证。'})
        except Exception as exc:
            checks.append({'provider': name, 'status': 'failed',
                           'latency_ms': round((time.perf_counter() - started) * 1000, 1),
                           'error_type': type(exc).__name__,
                           'note': str(exc)[:240]})

    await probe('ashareapi_CN_600519', lambda: AShareDataAdapter().get_quote('sh600519','600519','CN','CNY'))
    await probe('ashareapi_HK_00700', lambda: AShareDataAdapter().get_quote('hk00700','00700','HK','HKD'))
    await probe('ashareapi_US_AAPL', lambda: AShareDataAdapter().get_quote('usAAPL','AAPL','US','USD'))
    if os.getenv('TWELVEDATA_API_KEY'):
        await probe('twelvedata_US_AAPL', lambda: TwelveDataAdapter().get_quote('AAPL'))
    else:
        checks.append({'provider':'twelvedata_US_AAPL','status':'not_configured','note':'需要服务器端TWELVEDATA_API_KEY。'})
    if os.getenv('FINNHUB_API_KEY'):
        await probe('finnhub_US_AAPL', lambda: FinnhubAdapter().get_quote('AAPL'))
    else:
        checks.append({'provider':'finnhub_US_AAPL','status':'not_configured','note':'需要服务器端FINNHUB_API_KEY。'})
    return {'phase':'P1.2_provider_smoke_test','checked_at':utc_now(),'live_data_enabled':False,
            'high_confidence_enabled':False,'checks':checks,
            'summary':{'reachable':sum(x['status']=='reachable_unverified' for x in checks),
                       'failed':sum(x['status']=='failed' for x in checks),
                       'not_configured':sum(x['status']=='not_configured' for x in checks)},
            'warning':'此接口只验证连接与响应结构，不会自动启用交易信号；还需验证交易所时间、授权、上游独立性及交易时段。'}
