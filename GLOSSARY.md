# Glossary

### Render Tail
Jumlah candlestick tertutup (*closed candles*) paling akhir yang dicetak ke dalam tabel prompt CSV (default: 20 HTF, 30 MTF, 40 LTF). Berbeda dari *Fetch Window*, Render Tail bertujuan membatasi konsumsi token LLM tanpa mengorbankan akurasi perhitungan indikator teknis.

### Fetch Window
Jumlah candlestick tertutup yang ditarik dari penyedia data (*data provider*) dan diproses oleh mesin analisis struktur (*Layer-A structure analyzer*) (default: 90 HTF, 186 MTF, 192 LTF). Histori penuh ini diperlukan agar perhitungan ATR(14), sekuens fraktal swing, dan deteksi Fair Value Gap tetap stabil dan tidak terdistorsi.

### Unfilled FVG
Fair Value Gap mekanis (pola 3-candle) yang belum pernah tersentuh atau tertembus penuh oleh rentang harga candle-candle berikutnya dalam deret data tertutup.

### Recently Mitigated FVG
Fair Value Gap yang telah tertembus (*filled*), namun penembusannya terjadi baru saja pada $\le 3$ candle terakhir dari deret data tertutup. Informasi ini dipertahankan sebagai konteks mitigasi likuiditas terkini bagi model AI.

### Consequent Encroachment (CE)
Titik tengah (level 50%) dari rentang suatu Fair Value Gap (`ce = (lower + upper) / 2`). Berfungsi sebagai level keseimbangan internal inefisiensi harga dan acuan penempatan *Moderate Entry* (`Entry 2`).
_Avoid_: FVG Midpoint, Gap Halfway, 50% Gap.

### Compact Timestamp
Format penulisan waktu ringkas tanpa prefiks tahun yang ditentukan berdasarkan durasi interval: `MM-DD` untuk timeframe harian ke atas ($\ge 1\text{d}$) dan `MM-DD HH:MM` untuk seluruh timeframe intraday ($< 1\text{d}$, termasuk `4h`, `1h`, `15m`). Tahun referensi utama tetap tercatat di header dokumen (`Waktu generate (UTC)`).

### Dealing Range
Rentang kerja harga aktif pada suatu timeframe yang dibentuk secara mekanis oleh pasangan *Recent Swing Low* dan *Recent Swing High* terakhir yang terdeteksi fraktal.
_Avoid_: Trading Range, Price Channel, Consolidation Box.

### Equilibrium (EQ)
Titik tengah (level 50%) dari suatu *Dealing Range* (`eq = (recent_low + recent_high) / 2`) yang membagi rentang harga menjadi zona *Premium* (di atas EQ, ideal untuk mencari peluang *Short*) dan zona *Discount* (di bawah EQ, ideal untuk mencari peluang *Long*).
_Avoid_: Midpoint, Fair Price, Halfway Level.

### Inducement (IDM)
Likuiditas internal (*Internal Range Liquidity*) berupa klaster Stop Loss ritel terdekat atau level swing minor yang menjadi target sapuan manipulatif (*sweep zone*). Berfungsi sebagai syarat pemicu wajib sebelum konfirmasi *entry* pada skema *Sweep / Reversal* (saat struktur LTF belum searah), namun bersifat opsional untuk dilompati pada skema *Trend Continuation* ketika struktur MTF dan LTF sudah selaras dengan bias HTF dan memiliki POI dekat yang belum termitigasi.
_Avoid_: Entry Pool, Minor Support/Resistance, Trap Level.

### Draw on Liquidity (DOL)
Likuiditas eksternal (*External Range Liquidity*) atau inefisiensi harga di sisi berlawanan—mencakup klaster Stop Loss ritel mayor, *Equal Highs/Lows*, batas *Dealing Range*, atau *Unfilled FVG*—yang menjadi magnet tujuan akhir harga sekaligus target *Take Profit* (TP1/TP2).
_Avoid_: Final Target, Resistance/Support Target, Exit Zone.

### Market Structure Shift (MSS)
Perubahan arah struktur pasar awal (*Change of Character / CHoCH*) yang terkonfirmasi ketika candlestick berhasil *close* melampaui level swing berlawanan terakhir setelah terjadinya *liquidity sweep* pada zona *Inducement*.
_Avoid_: Trend Reversal, Early BOS.

### Killzone
Jendela waktu sesi perdagangan institusional berbasis waktu `America/New_York` (otomatis *DST-aware* `EST`/`EDT`) tempat manipulasi likuiditas (*judas swing*) dan ekspansi harga paling sering terjadi, dipetakan secara deterministik menjadi: *Asia Session* (`19:00–02:00 NY`), *London Open Killzone* (`02:00–05:00 NY`), *London Session / Pre-NY* (`05:00–07:00 NY`), *New York Open Killzone* (`07:00–10:00 NY`), *London Close Killzone* (`10:00–12:00 NY`), *NY Afternoon* (`12:00–16:00 NY`), dan *Off-Session / Rollover* (`16:00–19:00 NY`).
_Avoid_: Trading Hours, Market Open, Timezone Window.

### SMT Divergence
Ketidakselarasan struktur swing (*Smart Money Technique Divergence*) antara aset yang dianalisis (seperti altcoin) dan aset acuan berkorelasi tinggi (`BTCUSDT`) pada titik waktu yang setara—misalnya ketika satu aset mencetak *Higher High* sementara aset acuan gagal menembus *Swing High* sebelumnya—yang mengindikasikan kejenuhan tren atau sapuan likuiditas.
_Avoid_: Indicator Divergence, Correlation Lag.

### Order Block (OB)
Candlestick berbasis zona penumpukan likuiditas institusional (*base candle*) sebelum terjadinya *rally* atau *drop* eksplosif (*displacement*). Ditetapkan secara deterministik hanya jika diikuti oleh terbentuknya Fair Value Gap (FVG-Linked OB) dengan ukuran gap $\ge 0.1 \times \text{ATR}$.

### Mean Threshold (MT)
Titik tengah (level 50%) dari rentang suatu Order Block (`mt = (low + high) / 2`). Berfungsi sebagai batas reaksi kritis di mana penetrasi harga melebihi MT mengindikasikan melemahnya kekuatan penolakan zona OB.

### Proximal Edge
Batas terluar dari suatu zona Point of Interest (FVG atau Order Block) yang paling dekat dengan harga pasar saat ini—yaitu batas atas (`upper`) pada zona *Bullish* dan batas bawah (`lower`) pada zona *Bearish*—yang menjadi titik acuan dasar bagi penempatan *Aggressive Entry* (`Entry 1`).
_Avoid_: Outer Boundary, Near Edge, Upper/Lower Lip.

### Front-Run Buffer
Bantalan harga berbasis volatilitas (`0.10 × ATR(14) LTF`) yang ditambahkan di depan *Proximal Edge* suatu zona POI (ditambahkan di atas `upper` untuk *Long*, dikurangkan di bawah `lower` untuk *Short*) guna mengantisipasi pembalikan harga prematur (*front-run*) sebelum menyentuh batas mekanis zona.
_Avoid_: Spread Padding, Entry Offset, Fudge Factor.

### Blended Entry
Harga masuk rata-rata tertimbang (`(0.4 × Entry 1) + (0.6 × Entry 2)`) dari skema dua tingkat harga (*Aggressive* dan *Moderate*) yang digunakan sebagai titik acuan tunggal dalam perhitungan jarak risiko (`1R`) dan kelayakan *Risk-to-Reward Ratio* (RRR) menuju target *Draw on Liquidity* (TP1/TP2).
_Avoid_: Average Fill, Split Midpoint, Composite Entry.

### Wick Sweep
Penolakan manipulatif 1-candle (*1-Candle Rejection*) di mana *wick* candlestick sempat menembus level Swing High atau Swing Low terdahulu, tetapi *body close* kembali ke dalam rentang level tersebut.

### Reclaim Sweep
Manipulasi likuiditas 2-candle (*2-Candle Stop Hunt*) di mana candlestick pertama sempat *close* tipis di luar level swing, namun candlestick berikutnya langsung *close* kembali ke dalam rentang level swing.

### Break of Structure (BOS)
Penembusan struktural riil (*Structural Break*) di mana harga menembus level swing dan berhasil bertahan dengan *close* di luar level tersebut selama minimal 2 candlestick berturut-turut ($\ge 2$ consecutive closes). Membedakan kelanjutan tren dari manipulasi likuiditas (*sweep*).

### Crypto Failover Chain
Mekanisme pengalihan otomatis berurutan antar-exchange kripto publik (`binance` ➔ `bitunix` ➔ `mexc` ➔ `gate`) saat terjadi kegagalan koneksi jaringan (`NetworkError`), guna menjamin kontinuitas penarikan data pasar tanpa interupsi manual.
_Avoid_: Provider Fallback, Exchange Redundancy, Network Retry.

### Strict Provider Mode
Mode eksekusi di mana pengalihan penyedia data otomatis dinonaktifkan (`--no-fallback`), memaksa perintah gagal seketika jika exchange yang diminta secara eksplisit tidak dapat dihubungi.
_Avoid_: Hard Mode, Fail-Fast Flag, No-Failover.

### Partial Fill
Kondisi eksekusi perdagangan di mana hanya sebagian alokasi order yang terisi di bursa—khususnya pada skema *Dual-Entry* di mana *Entry 1 (Aggressive / 40% size)* telah terisi dan aktif berjalan, sementara *Entry 2 (Moderate / 60% size)* masih berstatus *pending limit order*.

### Maximum Favorable Excursion (MFE)
Puncak keuntungan harga menguntungkan terbesar (*peak unrealized profit*) yang sempat dicapai oleh pergerakan pasar setelah titik masuk perdagangan terpicu, dinyatakan dalam nominal poin harga dan kelipatan risiko terencana ($+X.XX\text{R}$).

### Maximum Adverse Excursion (MAE)
Penetrasi kerugian berlawanan terdalam (*peak unrealized drawdown*) yang sempat ditahan oleh posisi perdagangan sebelum berbalik arah atau menyentuh target/stop loss, dinyatakan dalam nominal poin harga dan kelipatan risiko terencana ($-X.XX\text{R}$).

### First-Touch Sequence
Kronologi urutan pertama kali harga menyentuh level-level kritis perdagangan (*entry*, *Stop Loss*, *TP1*, *TP2*) yang dievaluasi secara sekuensial candle-demi-candle guna membuktikan apakah target tercapai sebelum stop loss tersentuh tanpa bias observasi visual.

### Trading Style Preset
Konfigurasi terstandardisasi untuk analisis multi-timeframe 3-Tier (HTF, MTF, LTF) yang diselaraskan dengan ritme eksekusi dan durasi holding trading, mencakup preset `intraday` (default: 1d/1h/15m), `sniper` (4h/1h/5m), `balanced` (4h/1h/15m), `swing` (1d/4h/1h), dan `scalp` (1h/15m/5m).
_Avoid_: Timeframe Profile, Strategy Mode, Chart Template.

### Market Regime
Klasifikasi kondisi pasar mekanis di Layer A yang memisahkan struktur menjadi lima status baku secara otomatis (`Trending`, `Horizontal Range`, `Contraction/Squeeze`, `Broadening/Chop`, dan `Breakout/Transition`) terlepas dari `StructureClass` agar LLM dapat memilih playbook eksekusi yang tepat.
_Avoid_: Market Bias, Market Mood, Trend State.

### Horizontal Range
Regime pasar sideways teratur yang memiliki minimal $\ge 2$ *touch* pada batas atas dan $\ge 2$ *touch* pada batas bawah dalam toleransi `0.35 × ATR` yang belum berstatus `broken` atau `pending_break`.
_Avoid_: Sideways Chop, Dead Market.

### Range Box
Peta batas konsolidasi aktif (`Low–High`) yang diekstrak dari klaster pantulan *range swings* terkini beserta titik tengah `EQ (50%)`, posisi persentase harga (`0%–100%`), lebar dalam `%` dan `×ATR` (ditandai `Too Narrow` bila `< 2.0 × ATR`), serta *touch count* masing-masing batas.
_Avoid_: Consolidation Box, Price Channel.

### Middle Chop Zone
Area tengah *Range Box* pada rentang persentase `25%–75%` di sekitar `EQ (50%)` yang dilarang untuk eksekusi *entry fresh* pada *Mode Range Mean-Reversion* karena rasio risiko-imbalan buruk dan rawan *whipsaw*.
_Avoid_: Mid-Range Noise, Neutral Band.

### Deviation Sweep
Sapuan likuiditas manipulatif (`wick_sweep` atau `reclaim_sweep`) yang menembus sesaat keluar dari batas `0%` atau `100%` *Range Box* lalu berbalik masuk kembali (*reclaim*), berfungsi sebagai syarat wajib (*Deviation-First*) sebelum konfirmasi entry *Mode Range Mean-Reversion*.
_Avoid_: Fake Breakout Trade, S/R Bounce.

### Sweep Recency
Umur terjadinya `wick_sweep` atau penyelesaian `reclaim_sweep` terakhir yang diukur dalam jumlah candle tertutup (`Nc`, di mana `0c` berarti baru terjadi pada candle tertutup terakhir). Dianggap masih segar apabila `<= 5c` pada MTF atau `<= 8c` pada LTF.
_Avoid_: Sweep Age Flag, Freshness Timer.

### Volatility Compression (ATR Ratio)
Metrik perbandingan `ATR(14)` saat ini terhadap rata-rata `ATR(14)` 50 bar terakhir pada seri tertutup yang sama untuk mendeteksi fase penyempitan energi (`Compressed < 0.75x`), kondisi wajar (`Normal 0.75x–1.25x`), atau ekspansi (`Expanding > 1.25x`).
_Avoid_: Volatility Squeeze Score, ATR Momentum.

### Boundary Exhaustion
Kondisi kejenuhan batas *Range Box* akibat pengujian berulang kali (`>= 4` *touch*, ditandai `[Exhaustion Risk]`) tanpa pantulan kuat menuju `EQ`, yang meningkatkan probabilitas tembusnya batas tersebut oleh *breakout*.
_Avoid_: Weak Support, Over-Tested Line.

### True Day Open (TDO)
Harga pembukaan pukul `00:00` waktu New York (`America/New_York`, DST-aware) yang menandai awal Q2 siklus Daily dalam *Quarterly Theory* dan berfungsi sebagai garis acuan *Discount/Premium* waktu (bersama `TWO` Senin `18:00`, `TLO 01:30`, dan `TNYO 07:30 NY`).
_Avoid_: Midnight UTC Open, Broker Midnight.

### Asia Q1 Range
Rentang harga tinggi–rendah selama Q1 siklus Daily (`18:00–00:00 NY`) yang bertindak sebagai barometer awal (`Tight`, `Normal`, `Overextended` terhadap `ATR(14)` harian) sekaligus kolam likuiditas sasaran *Judas Swing* pada sesi London (`Q2`) dan New York (`Q3`).
_Avoid_: Tokyo Box Statis, Asian Drift.

### Inverse FVG (IFVG)
Fair Value Gap (`FVG`) mekanis yang ditembus penuh oleh penutupan *body candle* ke arah berlawanan (`close < lower` untuk Bullish FVG menjadi `inverted_bear`, atau `close > upper` untuk Bearish FVG menjadi `inverted_bull`) sehingga berbalik fungsi menjadi zona konfirmasi pembalikan atau lanjutan.
_Avoid_: Broken Gap, Invalidated Wick FVG.

### Clean Turtle Soup
Sinyal sapuan likuiditas segar (`wick_sweep` atau `reclaim_sweep` dalam `<= 3` candle) pada swing high/low yang ditutup dengan penolakan *body candle* kuat ke arah berlawanan.
_Avoid_: Any Wick Rejection, Blind Fade.

### Sequential SMT (SSMT)
Divergensi *Smart Money Technique* antara dua aset berkorelasi positif maupun invers (mis. altcoin terhadap `BTCUSDT`, pasangan non-altcoin `XAUUSD↔XAGUSD`, `EURUSD↔GBPUSD`, atau `EURUSD↔DXY` invers) yang diukur secara eksplisit antar dua kuartal *Quarterly Theory* berurutan (`90m` pada `5m`, `Daily` 6-jam pada `15m`, `Weekly` pada `1h`, atau `Monthly` pada `4h`), terdiri atas **Normal SSMT** (satu aset menyapu *high/low* kuartal sebelumnya, pasangan gagal) dan **Hidden SSMT** (keduanya menyapu *wick*, tetapi hanya satu yang menutup *body candle* melampaui *highest/lowest close* kuartal sebelumnya).
_Avoid_: Random Divergence, Non-Time-Aligned SMT.

### Breaker Block
Order Block yang gagal menahan harga setelah membentuk ekstensi atau *liquidity sweep*, lalu ditembus penuh oleh penutupan *body candle* sehingga berbalik fungsi menjadi zona *retest* (`BULL_BREAKER` atau `BEAR_BREAKER`).
_Avoid_: Failed OB, Flipped Support/Resistance.

### Balanced Price Range (BPR)
Zona irisan harga (*overlap*) antara *Bullish FVG* dan *Bearish FVG* berlawanan arah yang terbentuk berdekatan secara kronologis dan berfungsi sebagai magnet atau zona keseimbangan reaksi tinggi.
_Avoid_: Double FVG, Crossed Gap.

### Optimal Trade Entry (OTE)
Zona *retracement* Fibonacci `0.618–0.786` (dengan titik manis `0.705`) di dalam *Dealing Range* aktif yang digunakan untuk menyaring titik masuk di *Deep Discount* (Long) atau *Deep Premium* (Short).
_Avoid_: Golden Pocket Only, Deep Pullback Zone.

### Change in State of Delivery (CISD)
Konfirmasi perubahan aliran pengiriman harga paling awal ketika *body candle* menutup melampaui harga *Open* dari rangkaian candle searah terakhir sebelum terjadinya *liquidity sweep*.
_Avoid_: Early Candle Flip, Momentum Candle.

### Silver Bullet Window
Tiga jendela waktu eksklusif berdurasi 60 menit berbasis waktu New York (`03:00–04:00` London, `10:00–11:00` NY AM, `14:00–15:00` NY PM) di mana pembentukan *Fair Value Gap* pasca-*sweep* ditandai dengan `[SB-LDN]`, `[SB-AM]`, atau `[SB-PM]`.
_Avoid_: Hourly FVG Window, NY Breakout Hour.

### New Day / Week Opening Gap (NDOG / NWOG)
Celah harga antara penutupan sesi sebelumnya dan pembukaan sesi berikutnya pada rollover harian (`NDOG`) atau akhir pekan (`NWOG`), beserta titik tengah `CE (50%)` yang bertindak sebagai acuan magnet likuiditas dan ketidakseimbangan.
_Avoid_: Rollover Slippage, Weekend Jump.

### Precision Swing Point (PSP)
Salah satu dari *Cracks in Correlation* pada *Quarterly Theory* berupa pola swing 3-candle selaras waktu antar-aset Triad dengan arah penutupan candle puncak/dasar yang saling berlawanan arah.
_Avoid_: Swing Mismatch, Candle Divergence.

### FVG Killzone Tagging
Penanda waktu sesi New York DST-aware pada baris *Fair Value Gap* intraday (`1m`–`30m`): `[KZ-LDN]` (`02:00–05:00 NY`), `[KZ-NYO]` (`07:00–10:00 NY`), dan `[KZ-LC]` (`10:00–12:00 NY`), yang dapat berkombinasi dengan tag *Silver Bullet Window* (`[SB-LDN]`, `[SB-AM]`, `[SB-PM]`).
_Avoid_: Static UTC FVG Tag, Unfiltered Session Gap.

### QT JSON Bridge (`smc_qt_state.v1`)
Kontrak pertukaran state *Quarterly Theory* dua arah berformat JSON tervalidasi antara [QuarterlyTheory.pine](integrations/pinescript/QuarterlyTheory.pine) (`--qt-json`) dan CLI (`--export-qt-json`) untuk menambal *True Opens* / *Asia Q1 Range* yang kosong serta mengaudit paritas siklus antar-platform secara offline.
_Avoid_: Live Pine Polling, Unvalidated Indicator Dump.

### Triad Correlation
Evaluasi konfluensi *Sequential SMT* dan *Cracks in Correlation* secara serempak terhadap dua aset pembanding dalam satu kelompok berkorelasi (mis. `EURUSD` terhadap `GBPUSD` dan `DXY` invers), dengan skor konfirmasi `X/2` untuk membedakan kelemahan/kekuatan struktural aset tunggal dari noise sesaat.
_Avoid_: Multi-Pair Scan, Basket Divergence.

### Point of Gapping (PG)
Salah satu *Cracks in Correlation* di mana salah satu aset dalam pasangan berkorelasi mencetak *Fair Value Gap* (*displacement*) pada jendela candle yang sama sementara pasangannya tidak membentuk gap, menandakan ketidakseimbangan aliran order yang kuat.
_Avoid_: One-Sided FVG, Asymmetric Gap.

### Point of Convergence (PC)
Salah satu *Cracks in Correlation* di mana dua aset berkorelasi yang sebelumnya mengalami divergensi kembali menyelaraskan struktur penutupan atau arah momentumnya sebagai indikasi fase ekspansi lanjutan.
_Avoid_: Correlation Reset, Sync Recovery.

### SMT Fill
Salah satu *Cracks in Correlation* di mana satu aset berhasil mengisi penuh (*fill*) suatu *Fair Value Gap* atau inefisiensi sementara aset pembandingnya memantul sebelum menyentuh atau mengisi zona setara pada waktu yang sama.
_Avoid_: Partial Gap Mitigation, FVG Mismatch.

### SMT Market Structure Shift (SMT MSS)
Salah satu *Cracks in Correlation* di mana satu aset sudah mencetak penutupan *Market Structure Shift* (*MSS*) sementara aset pembandingnya belum berhasil menembus level swing setara pada titik waktu yang sama.
_Avoid_: Leading BOS, Early Structure Break.

### Prompt Mode
Pilihan format rendering keluaran prompt (`full`, `compact`, atau `payload-only`) yang dapat diatur lewat flag `--prompt-mode` atau variabel lingkungan `SMC_PROMPT_MODE` untuk menyeimbangkan kemandirian instruksi dengan efisiensi input token LLM tanpa mengubah *Fetch Window* analisis struktur.
_Avoid_: Compression Level, Token Preset, Template Tier.

### Payload-Only
Mode keluaran `--prompt-mode payload-only` yang hanya memancarkan 1 baris header protokol (`Protocol: smc-analyst/v2 | Mode: ANALYSIS|VALIDATE | Cost-Model: ... | FlowState-MCP: OPTIONAL|NONE`) beserta fakta pasar dinamis dan CSV terkompresi, tanpa prosa peran/metodologi/rubrik statis karena SOP analis dipasok terpisah lewat *Analyst Skill Template*.
_Avoid_: Raw Mode, Data Dump, No-Prompt Mode.

### Analyst Skill Template
Satu sumber kebenaran (*single source of truth*) SOP analis SMC/ICT & Quarterly Theory pada [`smc_prompt/templates/analyst_skill_template.md.j2`](smc_prompt/templates/analyst_skill_template.md.j2) yang dirender ke `SKILL.md` melalui `--export-skill` (atau `--no-frontmatter` untuk *System Instructions*) dan dijaga sinkron dengan payload lewat `SKILL_PROTOCOL_VERSION`.
_Avoid_: System Prompt Copy, Static Rules Doc.

### Market Outlook (`--outlook` / `--otl`)
Mode analisis makro/struktural tanpa eksekusi (tanpa tabel Entry, SL, TP, sizing, maupun RRR) untuk memetakan bias HTF/MTF, peta likuiditas, rotasi/crowding lintas aset, skenario arah (*Primary vs Alternate*), serta kandidat watchlist sebelum menurunkan simbol tertentu ke `Mode: ANALYSIS`. Default menggunakan `payload-only` (dengan opsi mandiri `compact`) dan 2-tier timeframe tanpa LTF.
_Avoid_: Signal Mode, Setup Preview, Trade Idea Generator.

### Outlook Horizon
Rentang waktu terpetakan pada mode *Market Outlook* melalui `--horizon`: `daily` (`1d` + `1h`, fokus Daily QT/Asia Q1/True Open) atau `weekly` (`1w` + `1d`, fokus Weekly QT/PWH–PWL/NWOG), dengan interval tetap dapat dioverride lewat `--htf-interval` / `--mtf-interval`.
_Avoid_: Outlook Preset, Timeframe Style.

### Asset-Class Basket
Alias target bawaan pada mode *Market Outlook* yang memetakan satu nama kelas aset ke sekumpulan simbol jangkar dan auto-provider: `crypto` (`BTCUSDT, ETHUSDT, SOLUSDT` via `binance` failover), `fx` (`EURUSD, GBPUSD, USDCHF` via `bitunix-cfd`), `metals` (`XAUUSD, XAGUSD` via `bitunix-cfd`), dan `indices` (`NAS100, US500, US30` via `bitunix-cfd`).
_Avoid_: Market Index, Portfolio Scan, Screener List.

### Outlook Skill Template (`smc-outlook`)
Template SOP kanonis terpisah untuk *Market Outlook* pada `smc_prompt/templates/outlook_skill_template.md.j2` (artefak siap pakai `integrations/skill/smc-outlook/SKILL.md`), dikunci pada protokol `OUTLOOK_PROTOCOL_VERSION` (`smc-outlook/v1`) dan diekspor via `--export-skill [PATH] --outlook`, agar terbebas dari kontaminasi aturan Entry/SL/TP milik `smc-analyst`.
_Avoid_: Combined Analyst Skill, Outlook Prompt Copy.

### MCP-Optional Two-Layer
Arsitektur integrasi di mana CLI lokal tetap murni tanpa memanggil MCP server, melainkan menyematkan penanda `FlowState-MCP: OPTIONAL` (untuk kripto perpetual) atau `NONE` (untuk non-kripto / *offline CSV*) di header payload; saat payload diproses Agent yang memiliki akses FlowState Vault MCP, `smc-outlook` (`smc-outlook/v1`) memanggil `coin`/`levels`, `liquidations`, dan `screener`, sedangkan `smc-analyst` (`smc-analyst/v2`, pada `Mode: ANALYSIS` dan `Mode: VALIDATE`) memanggil `coin`, `hyperliquid`, serta `correlation` secara kondisional bila `SMT_CONTEXT_LINE` kosong. Di lingkungan tanpa MCP, analisis tetap berjalan penuh dari data OHLC/QT/SSMT di payload.
_Avoid_: Hard MCP Dependency, Direct MCP Client.

### Outlook Level State (`smc_outlook_state.v1`)
Kontrak pertukaran data kejadian harga berformat JSON tervalidasi (dibaca CLI secara *read-only* lewat `--outlook-state`) yang membawa fakta objektif tentang level kunci dari *Market Outlook* sebelumnya—mencakup jenis level (`BSL`, `SSL`, `EQ`, `PDH/PDL`, `PWH/PWL`, `INVALIDATION`, dll.), arah tembus (`above`/`below`), bias sebelumnya (`prior_bias`), serta status kejadian faktual (`untested`, `touched`, `closed_through`, `touch_count`, dan stempel waktu UTC) yang terpisah dari status notifikasi bot eksternal.
_Avoid_: Alert Log, Signal History, Bias Memory Dump.

### Tradability Verdict
Keputusan penilaian kelayakan kondisi pasar di awal/akhir *Market Outlook* yang membagi situasi basket menjadi tiga status tegas berbasis fakta mekanis (`[FAKTA]`), riwayat level (`[FAKTA-STATE]`), dan aliran derivatif opsional (`[FAKTA-MCP]`): `ACTIVE` (layak cari setup), `SELECTIVE` (tunggu reaksi/sweep di level kunci), dan `STAND ASIDE` (*Tutup Laptop* — kondisi chop/sempit/mati sehingga Bagian 5 secara eksplisit merekomendasikan 0 simbol untuk diturunkan ke `Mode: ANALYSIS`).
_Avoid_: Trade Signal, Market Score, Entry Permission.

### SL Magnet Risk
Peringatan risiko penempatan Stop Loss pada `smc-analyst` ketika level SL struktural berada tipis (`≤0,35%`) di depan klaster likuidasi signifikan pada peta likuidasi Hyperliquid (`[FAKTA-MCP]`), sehingga rawan tersapu *stop hunt* sebelum skenario utama berjalan; memicu saran pelebaran SL ke balik klaster (selama RRR `Blended → TP2 ≥ 1:2`) atau penurunan *confidence*.
_Avoid_: Guaranteed Stop Hunt, Full CEX Order Book.

### Confluence Modifier (MCP)
Peran data FlowState Vault (`[FAKTA-MCP]`) di `smc-analyst` sebagai penguat atau penurun skor konfluensi (Poin ke-4 rubrik `0–5`) serta *soft risk guardrail* (seperti `SL Magnet Risk` atau penurunan status `ACTIVE` → `PENDING` saat *dead market* / divergensi `taker_delta`), tanpa pernah menjadi *hard gate* tunggal yang menggugurkan struktur Layer A saat MCP offline atau koin tidak tersedia di Hyperliquid.
_Avoid_: MCP Hard Gate, Auto-Reject Filter.
