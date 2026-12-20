# 全球智能行情与交易机会雷达 V2.1 Alpha

> 研究辅助工具，不构成投资建议。当前版本没有连接任何真实行情或新闻供应商；不会生成实时交易信号。

## 本版完成内容
- 延续 V2 Alpha 的 PWA 前端、FastAPI 后端和容器部署结构。
- K线校验加强：有限数值、OHLC关系、非负成交量、带时区ISO-8601/Unix时间戳、严格递增、数量上限。
- 规则引擎增加多空方向分项评分、放量突破/跌破候选、SMA20穿越观察；分数明确不是概率。
- API 限制输入字段、代码格式、K线条数和延迟值；CORS 默认不再允许任意来源，可通过环境变量配置。
- 修复首页信号数初始值、前端自选代码格式校验及输出转义。
- 加入边界测试。移除压缩包中的 Python 缓存文件。

## 运行方式
需要 Python 3.11+。

```bash
python -m venv .venv
# macOS/Linux
source .venv/bin/activate
# Windows PowerShell: .venv\\Scripts\\Activate.ps1
pip install -r requirements.txt
python -m uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

打开 `http://127.0.0.1:8000/docs` 查看 API。API 启动后端，但前端静态文件需由静态服务器托管；本地可在项目目录另开终端执行 `python -m http.server 8080`，再访问 `http://127.0.0.1:8080`。

## 测试
```bash
python -m unittest discover -s tests -v
```

## API
- `GET /health`
- `GET /api/v1/status`
- `GET /api/v1/markets`
- `GET /api/v1/signals`（无验证数据时固定空列表）
- `GET /api/v1/news`（新闻供应商未配置时固定空列表）
- `POST /api/v1/analyze`（用户提交K线分析；结果 `live_data=false`）

## 环境变量
- `CORS_ORIGINS`：逗号分隔的允许来源。生产环境必须填写实际前端域名，例如 `https://your-site.example`。不要使用 `*`。

## 数据与功能边界
- CN/A股、US/美股为主要市场，HK/港股为辅助市场；目前只有市场元数据，不代表已连接交易所。
- 没有实时行情、全市场扫描、新闻抓取、公告解析、机构订单流、期权Gamma、AI多角色分析、推送或历史回测。
- `source` 是调用者提供的来源标签，不构成供应商真实性证明。
- 用户提交的K线可能是历史、缓存或实时数据；后端统一标记为未验证输入，禁止据此宣称实时。
- 相对成交量使用输入K线中最近20根之前的20根均量作基准；RSI为简单平均涨跌幅版本，并非Wilder平滑RSI。信号仅为规则候选。
- “规则分”是条件点数，不是上涨/下跌概率、胜率或收益预测。未完成样本外回测与校准。

## 下一阶段工程任务
1. 选定并核实A股、美股、港股数据供应商的授权、覆盖、延迟、配额和历史数据能力。
2. 适配统一行情/新闻数据模型，保存source、exchange_time、received_at、delay、currency、adjustment和状态。
3. 建立交易日历、停牌/除权处理、全市场股票池与扫描任务。
4. 增加多周期/板块相对强弱/跨市场联动与新闻证据关联。
5. 建立无未来函数的训练/验证/样本外回测，披露样本量、交易成本、滑点、胜率、盈亏比、最大回撤。
6. 完成前端与后端API连接、告警通道和权限保护。

## 部署安全
上线前设置精确CORS域名、HTTPS、访问鉴权、速率限制、密钥管理、日志脱敏和监控。不要把数据供应商密钥提交到GitHub。

## P0 (2.2.0-alpha): normalized data and cross-source validation

This phase adds a common quote schema and deterministic quote cross-checking:

- Required provenance: symbol, market, currency, exchange timestamp, receive timestamp, source, upstream source, delay, data state and unit.
- Quote comparison rejects mixed symbols/markets/currencies/units, flags common upstream dependencies, checks price spread and timestamp/receive delay, and never averages conflicting prices.
- `/api/v1/data/normalize-quote` validates one normalized quote.
- `/api/v1/data/cross-check` compares 1–10 candidate quotes. `allow_high_confidence` is true only when at least two independent sources pass the configured checks.
- No external provider is connected in P0. `/api/v1/status` continues to report `live_data=false`; the system must not present sample or user-supplied data as live market data.

Run tests with `python -m unittest discover -s tests -v`.

## Free provider adapters (P1 integration groundwork)

Optional adapters are available in `backend/providers.py`:

- `AShareDataAdapter`: anonymous A-Share Data API quote endpoint. It supports CN/HK/US code formats documented by the vendor. Free responses refresh on an approximately five-minute cycle; the returned `date` is treated as a session date, **not** an intraday exchange timestamp. CN volume is in lots (1 lot = 100 shares). Stale/degraded flags are preserved.
- `TwelveDataAdapter`: requires `TWELVEDATA_API_KEY`. Basic currently advertises 800 API credits/day and real-time US equity coverage only from venues representing roughly 5% of US volume; historical/EOD data has broader coverage. Free Basic is personal/internal use, not for redistribution or public display.
- `FinnhubAdapter`: requires `FINNHUB_API_KEY`. Free tier advertises 60 calls/minute and US quote access; international stock real-time quotes are not included in the free plan.

Set keys only as server environment variables. Never place keys in frontend code or commit them. The adapters are **not automatically enabled**. A response with no trustworthy exchange timestamp is marked `timestamp_unverified` and must not support a high-confidence intraday signal. Multiple API brands do not count as independent evidence unless their upstream feeds are verified independent. Confirm current provider terms and exchange licensing before public/commercial display.

### Provider smoke-test status

Network access from the build environment was unavailable during this build, so live HTTP connectivity and returned data could not be verified here. Automated tests use mocked provider responses and validate adapter contracts only. Do not interpret them as proof that the external services are currently reachable.


## P1.1 timestamp integrity patch (2026-12-20)

- Quote normalization now permits a missing exchange timestamp only when the quote is explicitly `unverified`; verified states (`realtime`, `delayed`, `close`, `historical`) require an exchange timestamp.
- Quotes without an exchange timestamp retain `delay_seconds=null` and can never pass cross-source validation for high confidence.
- Finnhub timestamps are retained, but its quote entitlement/session status is not inferred from the timestamp alone; adapter state remains `unverified` until entitlement and session rules are checked.
- Live endpoint smoke tests could not be completed in this build environment: outbound DNS resolution failed for `api.ashareapi.com`. No successful live quote is claimed.
- Current official provider terms checked: A-Share Data anonymous quote refreshes on an approximately five-minute cycle; Twelve Data Basic is 800 API credits/day for personal/internal use, with US real-time data from venues representing about 5% of US volume and broader historical/EOD coverage; Finnhub Free is 60 calls/minute and its real-time international quotes are Enterprise-only. Verify terms again before deployment or redistribution.


## P1.2 cloud provider smoke test

The protected endpoint `GET /api/v1/providers/diagnostics` probes A-Share Data for one representative CN, HK and US symbol, and probes Twelve Data / Finnhub US quotes when their server-side keys are configured. It reports reachability, latency, timestamp presence and adapter state. It does **not** turn on live signals.

Before using it on Render, set a long random `DIAGNOSTICS_TOKEN` in the service environment. Keep this token private. Also set `TWELVEDATA_API_KEY` and/or `FINNHUB_API_KEY` only if you choose to use those providers. Call the endpoint with the `X-Diagnostics-Token` header. If no diagnostics token is configured, the endpoint returns 503; a wrong token returns 401. Never put these values in frontend code or GitHub.

Example (run from a trusted terminal; replace the host and token):

```bash
curl -H "X-Diagnostics-Token: YOUR_PRIVATE_TOKEN" https://YOUR-RENDER-SERVICE.onrender.com/api/v1/providers/diagnostics
```

The diagnostics endpoint makes up to five upstream requests per run. Do not call it frequently: A-Share Data anonymous endpoints currently document a default limit of 5 requests/minute, 2,000 returned items/day, and a five-symbol batch cap; free quote snapshots refresh on an approximately five-minute cycle. Provider limits and terms can change.

**Important:** a successful HTTP response is only `reachable_unverified`. The A-Share Data quote endpoint returns a session date rather than an exchange timestamp in this adapter; this is not enough to certify intraday freshness. Twelve Data quote timestamps can be session/date-only depending on endpoint. Finnhub timestamp presence does not prove the account's market-data entitlement. Therefore `live_data_enabled` and `high_confidence_enabled` remain false.
