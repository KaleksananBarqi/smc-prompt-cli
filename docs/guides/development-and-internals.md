# Panduan Pengembangan, Struktur Proyek & Internal

Dokumentasi untuk kontributor dan pengembang `smc-prompt`: arsitektur modul, konstanta konfigurasi, pengujian, dan ringkasan mekanisme Layer A. Spesifikasi desain lengkap tersedia di [`docs/DESIGN_SPEC.md`](../DESIGN_SPEC.md), glosarium domain di [`GLOSSARY.md`](../../GLOSSARY.md), dan keputusan arsitektur di [`docs/adr/`](../adr/).

## Struktur Proyek

```text
smc_prompt/
├── __init__.py            # konstanta versi paket
├── __main__.py            # memungkinkan `python -m smc_prompt`
├── bitunix_cfd_source.py  # data source Bitunix CFD/TradFi publik (OHLC-only + spread)
├── bitunix_source.py      # data source Bitunix USDT-M Futures publik (fapi.bitunix.com)
├── cli.py                 # entrypoint Click CLI & shell terminal tipis
├── config.py              # default imutabel, preset trading, re-export formatting & catalog
├── csv_source.py          # adapter CSV lokal offline deterministik (--input-csv)
├── data_fetcher.py        # klien REST Binance (klines/ticker/exchangeInfo/time)
├── env_loader.py          # pemuat .env opsional (prioritas flag > env > .env)
├── errors.py              # hierarki exception (exit code) + warning non-fatal
├── formatting.py          # primitif pemformatan byte-stable (PriceFormat, tickSize, harga/ATR/vol)
├── gate_source.py         # data source Gate.io USDT-M Futures publik
├── interactive.py         # Terminal Interactive Wizard (-i) di balik seam WizardIO
├── market_acquisition.py  # snapshot multi-timeframe terisolasi & failover chain
├── market_context.py      # pengayaan derivatif (Funding/OI), BTC benchmark, & Auto-SSMT
├── mexc_source.py         # data source MEXC USDT-M Futures publik
├── models.py              # dataclass / kontrak payload bertipe
├── mt5_source.py          # data source MetaTrader 5 Lokal berbasis file bridge
├── ny_session.py          # kalender sesi NY (DST-aware), Killzone, Silver Bullet, Chaos guard
├── oanda_source.py        # data source OANDA v20 (XAU_USD, H4 native, flag `complete`)
├── outlook_pipeline.py    # akuisisi multi-simbol 2-tier & renderer mode Market Outlook
├── outlook_state.py       # parser, validator, & renderer read-only smc_outlook_state.v1
├── output.py              # tulis berkas .md + salin clipboard (best-effort)
├── pipeline.py            # orkestrasi pipeline eksekusi (prepare_plan, execute_plan) lintas 3 mode
├── provider_base.py       # scaffolding provider bersama: ProviderHttp, MarketDataSource
├── provider_factory.py    # factory tunggal membangun & mengkloning adapter sumber data
├── providers_catalog.py   # katalog URL host, pemetaan simbol, & pemetaan interval
├── qt_bridge.py           # jembatan JSON dua arah smc_qt_state.v1 (Pine <-> CLI)
├── qt_clock.py            # evaluator waktu, jadwal preset, & status siklus QT (DST-aware)
├── qt_context.py          # ekstraktor konteks harga QT (True Opens, Asia Q1, Guard Waktu)
├── quarterly_theory.py    # facade kompatibilitas QT (qt_clock, qt_context, ssmt_detector)
├── request.py             # kontrak RunRequest, RunResult, & AcquisitionMode
├── review_renderer.py     # perender laporan post-trade review & ekskursi MFE/MAE
├── setup_validator.py     # analisis validasi setup & deteksi front-run (--validate-setup)
├── skill_exporter.py      # render & ekspor template kanonis SKILL.md (--export-skill)
├── ssmt_detector.py       # detektor Sequential SMT (Normal/Hidden) & Cracks (PSP/PC/PG/Fill/MSS)
├── structure_analyzer.py  # deteksi swing, dealing range, OB, FVG/IFVG, Turtle Soup, regime, ATR
├── template_renderer.py   # pembangun placeholder + render Jinja2 (full, compact, payload-only)
├── trade_plan.py          # domain model TradePlan & kalkulasi metrik MFE/MAE
├── twelvedata_source.py   # data source Twelve Data (XAU/USD, 4h native)
└── templates/
    ├── analyst_skill_template.md.j2    # single source of truth SKILL.md
    ├── outlook_compact.j2              # template Market Outlook ringkas mandiri
    ├── outlook_payload_only.j2         # payload Market Outlook murni untuk smc-outlook
    ├── outlook_skill_template.md.j2    # single source of truth skill smc-outlook
    ├── prompt_template.j2              # template prompt SMC/ICT v2 (byte-frozen, full)
    ├── prompt_template_compact.j2      # template ringkas + conditional regime pruning
    ├── prompt_template_payload_only.j2 # payload data pasar murni untuk SKILL.md
    ├── validate_setup_template.j2      # template validasi setup (full/compact)
    └── validate_setup_payload_only.j2  # payload validasi setup murni untuk SKILL.md

integrations/
├── calendar/              # berkas .ics jadwal killzone & Quarterly Theory
├── mt5/SmcPromptBridge.mq5
├── pinescript/QuarterlyTheory.pine
└── skill/
    ├── smc-analyst/SKILL.md
    └── smc-outlook/SKILL.md

docs/
├── DESIGN_SPEC.md         # spesifikasi desain beku
├── adr/                   # Architecture Decision Records (0001–0013)
├── agents/                # panduan agen AI (domain, issue tracker, triage labels)
├── guides/                # panduan pengguna detail
├── plans/                 # rencana implementasi
└── research/              # riset mendalam berbasis sumber primer
```

## Konstanta Utama (`smc_prompt/config.py`)

| Konstanta | Default | Keterangan |
| :--- | :--- | :--- |
| `DEFAULT_PRESET` | `intraday` | Preset default (`1d / 1h / 15m`); pemetaan lengkap di `TIMEFRAME_PRESETS`. |
| `HTF_INTERVAL` / `MTF_INTERVAL` / `LTF_INTERVAL` | `1d` / `1h` / `15m` | Default interval 3-tier. |
| `DEFAULT_HTF_CANDLES` / `MTF` / `LTF` | `90` / `186` / `192` | Jendela kalkulasi indikator & struktur Layer A (`MIN_CANDLES = 10`). |
| `DEFAULT_HTF_RENDER_CANDLES` / `MTF` / `LTF` | `20` / `30` / `40` | Tail candle CSV pada mode `full` (`8 / 12 / 20` di mode `compact`/`payload-only`). |
| `DEFAULT_CONTEXT_BUFFER` / `FETCH_LIMIT_MAX` | `50` / `1000` | Buffer kiri untuk deteksi swing; `fetch_limit = min(candles + buffer, 1000)`. |
| `DEFAULT_SWING_LOOKBACK` / `MIN_SWING_LOOKBACK` | `5` / `3` | Window Williams Fractal `N` (ganjil). |
| `DEFAULT_SWING_MERGE_ATR_MULT` | `0.5` | Jarak minimum antar swing sejenis (`× ATR(14)`) sebelum digabung. |
| `DEFAULT_ATR_PERIOD` | `14` | Lookback ATR. |
| `DEFAULT_STRUCTURE_MIN_SWINGS` / `LAST_SWINGS` | `4` / `6` | Batas swing untuk klasifikasi struktur mekanis. |
| `DEFAULT_EQUAL_LEVELS_ATR_MULT` / `FVG_ATR_MULT` | `0.1` / `0.1` | Toleransi EQH/EQL dan ukuran minimum FVG (`× ATR(14)`). |
| `DEFAULT_SWINGS_TABLE_ROWS` / `FVG` / `OB` | `12` / `8` / `5` | Batas baris tabel per timeframe di prompt. |
| `DEFAULT_VOLUME_MEAN_PERIOD` / `SPIKE_MULT` | `20` / `1.5` | Periode rata-rata volume relatif & ambang flag spike. |
| `PROMPT_BYTES_WARN` / `PROMPT_BYTES_PER_TOKEN` | `120000` / `4` | Ambang peringatan lunak ukuran prompt & pembagi estimasi token. |
| `CRYPTO_FAILOVER_CHAIN` | `("binance", "bitunix", "mexc", "gate")` | Urutan failover otomatis bursa kripto publik. |
| `DEFAULT_LOCAL_TZ` / `ENV_LOCAL_TZ` | `Asia/Jakarta` / `SMC_LOCAL_TZ` | Zona waktu lokal default untuk QT. |
| `DEFAULT_REQUEST_TIMEOUT` / `RETRY_MAX` / `MT5_TIMEOUT` | `10.0` / `3` / `10.0` | Timeout & retry jaringan serta timeout bridge MT5. |
| `MAX_PRICE_DECIMALS` | `8` | Batas atas desimal dari `PRICE_FILTER.tickSize`. |

## Ringkasan Mekanisme Layer A (`[FAKTA]`)

Seluruh metrik Layer A bersifat deterministik tanpa random/lookahead dan hanya memakai **candle closed** (candle setengah-terbentuk dikecualikan):

- **Deteksi Swing:** N-bar Williams Fractal (default `N=5`), penggabungan swing sejenis `< 0.5×ATR(14)`, lalu post-pass O(n) `enforce_alternation` untuk skeleton `H/L/H/L` murni.
- **Klasifikasi Struktur & Dealing Range:** `Bullish` (HH + HL dan HL belum `broken`/`pending_break`), `Bearish` (LH + LL dan LH belum `broken`/`pending_break`), `Equal Highs/Lows` (toleransi `0.1×ATR`), atau `Ranging/Mixed` (termasuk downgrade bila protected swing tertembus). `select_dealing_range_bounds()` mencari pasangan swing aktif yang mengapit `current_price` untuk menghitung `EQ (50%)` dan zona `DISCOUNT`/`PREMIUM`/`AT EQ`.
- **Market Regime & Range Box:** Klasifikasi otomatis 5 kelas (`Trending`, `Horizontal Range`, `Contraction/Squeeze`, `Broadening/Chop`, `Breakout/Transition`), kompresi volatilitas (`ATR Ratio` vs rata-rata 50 bar), serta deteksi Range Box multi-touch dengan guard `Too Narrow < 2.0×ATR` dan `[Exhaustion Risk]` bila `≥ 4` touch (lihat [`ADR-0006`](../adr/0006-market-regime-range-trading-playbook-and-sweep-recency.md)).
- **FVG, Order Block & Fakta ICT Tambahan:** FVG 3-candle (`≥ 0.1×ATR`) lengkap dengan 50% `ce`, status fill/IFVG, dan tag sesi intraday DST-aware (`[KZ-*]`, `[SB-*]`); OB berbasis pangkal impuls FVG dengan 50% `mt` (hanya `unmitigated`/`tapped`); serta Breaker/Mitigation/Rejection Block, BPR, CISD/MSS, OTE/SD, dan NDOG/NWOG (lihat [`ADR-0009`](../adr/0009-core-ict-breakers-cisd-mss-ote-and-gaps.md)).
- **Turunan ATR & Volume:** Jarak swing ternormalisasi `×ATR`, `ATR ≈ x% of price`, dan volume relatif `last / mean(20)` dengan flag spike (`≥ 1.5x`) dan guard bebas *divide-by-zero*.

## Pengujian (`pytest`) & Golden Fixture

Suite uji berbasis **pytest** berjalan 100% **tanpa jaringan** (seluruh test analisis & render memakai fixture CSV deterministik di `tests/fixtures/`):

```bash
pip install -e ".[dev]"
pytest
```

- **Golden Fixture:** `tests/fixtures/` (`htf_daily.csv`, `mtf_4h.csv`, `ltf_hourly.csv`). Hash golden aktif di [`tests/conftest.py`](../../tests/conftest.py) adalah `fa1df79fa1c4a7be3024b8d24babc78f82242e7e0acd2479ece8d48e581be5c2` (`32616` byte).
- Bila template atau placeholder berubah secara sengaja, regenerasi fixture dengan `python tests/fixtures/generate_fixtures.py`, tinjau diff byte-for-byte, lalu perbarui `GOLDEN_SHA256` dan `GOLDEN_BYTES` di [`tests/conftest.py`](../../tests/conftest.py).
