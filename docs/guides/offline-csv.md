# Mode Offline (Data Lokal CSV)

`smc-prompt` dapat dijalankan **tanpa akses jaringan sama sekali** menggunakan berkas CSV OHLCV lokal melalui `--input-csv`. Cocok untuk meninjau perubahan template secara **deterministik (byte-for-byte)** atau backtest snapshot historis. Untuk ringkasan utama, kembali ke [`README.md`](../../README.md).

## Schema CSV

Satu berkas per timeframe dengan **baris header wajib**:

```csv
open_time,open,high,low,close,volume[,close_time]
```

| Kolom | Wajib | Format |
| :--- | :--- | :--- |
| `open_time` | Ya | ISO-8601 UTC (`2026-07-15T00:00:00Z` / `+00:00` / `2026-07-15 00:00` / `2026-07-15`), atau integer murni (**epoch milidetik**). |
| `open`, `high`, `low`, `close` | Ya | String desimal (`Decimal`). |
| `volume` | Ya | String desimal (dirender via `fmt_volume`, byte-stable). |
| `close_time` | Opsional | Aturan sama dengan `open_time`; bila kosong diturunkan sebagai `open_time + delta` dari selang positif pertama. |

## Aturan Deterministik

- Nama kolom bersifat *case-insensitive*; kolom tambahan diabaikan; baris otomatis diurutkan kronologis.
- Seluruh baris dianggap **candle closed** (tidak bergantung pada jam host).
- `GENERATED_AT_UTC` diturunkan sebagai `max(close_time) + 1 detik`, sehingga nama berkas dan isi prompt menjadi fungsi murni dari input.
- Harga saat ini (`current_price`) = **close candle LTF terakhir**.
- `--htf-interval`, `--mtf-interval`, dan `--ltf-interval` harus **berbeda**.
- Cache snapshot OI lokal dan penarikan SSMT jaringan otomatis nonaktif (0 panggilan jaringan).

## Contoh Pemakaian

```bash
# Satu berkas CSV dipakai untuk ketiga timeframe
smc-prompt BTCUSDT --input-csv candles.csv

# Berkas CSV terpisah per timeframe (HTF, MTF, LTF)
smc-prompt BTCUSDT --input-csv candles_1d.csv \
  --htf-file candles_1d.csv --mtf-file candles_4h.csv --ltf-file candles_1h.csv

# Menambahkan pasangan SSMT secara offline (0 jaringan)
smc-prompt EURUSD --input-csv eurusd_15m.csv --smt-csv gbpusd_15m.csv
```

> Flag `--htf-file`, `--mtf-file`, `--ltf-file`, dan `--smt-csv` **wajib** disertai `--input-csv`; memakainya tanpa `--input-csv` gagal dengan exit code `2`.
