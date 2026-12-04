//+------------------------------------------------------------------+
//|                                              SmcPromptBridge.mq5 |
//|     Jembatan File-Based Lokal untuk smc-prompt-cli (MQL5 Service)|
//+------------------------------------------------------------------+
#property service
#property copyright "smc-prompt-cli"
#property link      "https://github.com/KaleksananBarqi/smc-prompt-cli"
#property version   "1.00"

#define BRIDGE_DIR           "smc_bridge"
#define HEARTBEAT_FILE       "smc_bridge\\bridge_heartbeat.json"
#define HEARTBEAT_TMP        "smc_bridge\\bridge_heartbeat.tmp"
#define POLL_SLEEP_MS        100
#define HEARTBEAT_INTERVAL_S 2
#define HISTORY_SYNC_MAX_MS  5000
#define STALE_FILE_AGE_S     60

//+------------------------------------------------------------------+
//| Konversi string interval (M1..MN1) menjadi ENUM_TIMEFRAMES       |
//+------------------------------------------------------------------+
ENUM_TIMEFRAMES ParseTimeframe(const string tf)
{
   if(tf == "M1")  return PERIOD_M1;
   if(tf == "M5")  return PERIOD_M5;
   if(tf == "M15") return PERIOD_M15;
   if(tf == "M30") return PERIOD_M30;
   if(tf == "H1")  return PERIOD_H1;
   if(tf == "H2")  return PERIOD_H2;
   if(tf == "H4")  return PERIOD_H4;
   if(tf == "H6")  return PERIOD_H6;
   if(tf == "H8")  return PERIOD_H8;
   if(tf == "H12") return PERIOD_H12;
   if(tf == "D1")  return PERIOD_D1;
   if(tf == "W1")  return PERIOD_W1;
   if(tf == "MN1") return PERIOD_MN1;
   return WRONG_VALUE;
}

//+------------------------------------------------------------------+
//| Escape karakter khusus agar aman ditulis sebagai string JSON     |
//+------------------------------------------------------------------+
string JsonEscape(const string text)
{
   string out = text;
   StringReplace(out, "\\", "\\\\");
   StringReplace(out, "\"", "\\\"");
   StringReplace(out, "\r", "\\r");
   StringReplace(out, "\n", "\\n");
   StringReplace(out, "\t", "\\t");
   return out;
}

//+------------------------------------------------------------------+
//| Baca seluruh isi file UTF-8/ASCII ke dalam string                |
//+------------------------------------------------------------------+
bool ReadFileUtf8(const string rel_path, string &content)
{
   content = "";
   int handle = FileOpen(rel_path, FILE_READ | FILE_BIN);
   if(handle == INVALID_HANDLE)
      return false;

   ulong size = FileSize(handle);
   if(size == 0)
   {
      FileClose(handle);
      return true;
   }
   if(size > 1048576) // Batas aman 1 MB untuk file request
   {
      FileClose(handle);
      return false;
   }

   uchar buf[];
   ArrayResize(buf, (int)size);
   uint read_bytes = FileReadArray(handle, buf, 0, (int)size);
   FileClose(handle);
   if(read_bytes == 0)
      return false;

   content = CharArrayToString(buf, 0, (int)read_bytes, CP_UTF8);
   return true;
}

//+------------------------------------------------------------------+
//| Tulis string UTF-8 secara atomik (.tmp lalu FileMove FILE_REWRITE)|
//+------------------------------------------------------------------+
bool WriteFileAtomic(const string tmp_path, const string final_path, const string content)
{
   int handle = FileOpen(tmp_path, FILE_WRITE | FILE_BIN);
   if(handle == INVALID_HANDLE)
      return false;

   uchar buf[];
   int len = StringToCharArray(content, buf, 0, WHOLE_ARRAY, CP_UTF8);
   if(len > 0 && buf[len - 1] == 0)
      len--;

   if(len > 0)
      FileWriteArray(handle, buf, 0, len);
   FileFlush(handle);
   FileClose(handle);

   if(!FileMove(tmp_path, 0, final_path, FILE_REWRITE))
   {
      FileDelete(tmp_path);
      return false;
   }
   return true;
}

//+------------------------------------------------------------------+
//| Cari posisi awal nilai setelah "key": dalam JSON datar           |
//+------------------------------------------------------------------+
int FindJsonValueStart(const string json, const string key)
{
   string pattern = "\"" + key + "\"";
   int key_pos = StringFind(json, pattern);
   if(key_pos < 0)
      return -1;

   int colon_pos = StringFind(json, ":", key_pos + StringLen(pattern));
   if(colon_pos < 0)
      return -1;

   int n = StringLen(json);
   int idx = colon_pos + 1;
   while(idx < n)
   {
      ushort ch = StringGetCharacter(json, idx);
      if(ch == ' ' || ch == '\t' || ch == '\r' || ch == '\n')
      {
         idx++;
         continue;
      }
      break;
   }
   return (idx < n) ? idx : -1;
}

//+------------------------------------------------------------------+
//| Ekstrak nilai string dari JSON datar ("key":"value")             |
//+------------------------------------------------------------------+
string ExtractJsonString(const string json, const string key)
{
   int idx = FindJsonValueStart(json, key);
   if(idx < 0 || StringGetCharacter(json, idx) != '"')
      return "";

   int n = StringLen(json);
   idx++; // Lewati tanda kutip pembuka
   string result = "";
   while(idx < n)
   {
      ushort ch = StringGetCharacter(json, idx);
      if(ch == '\\' && idx + 1 < n)
      {
         ushort next_ch = StringGetCharacter(json, idx + 1);
         result += ShortToString(next_ch);
         idx += 2;
         continue;
      }
      if(ch == '"')
         break;
      result += ShortToString(ch);
      idx++;
   }
   return result;
}

//+------------------------------------------------------------------+
//| Ekstrak nilai integer dari JSON datar ("key":123)                |
//+------------------------------------------------------------------+
long ExtractJsonInt(const string json, const string key, const long default_val)
{
   int idx = FindJsonValueStart(json, key);
   if(idx < 0)
      return default_val;

   // Jika ternyata berupa string angka, parse bagian dalamnya
   if(StringGetCharacter(json, idx) == '"')
      return StringToInteger(ExtractJsonString(json, key));

   int n = StringLen(json);
   string num_str = "";
   while(idx < n)
   {
      ushort ch = StringGetCharacter(json, idx);
      if((ch >= '0' && ch <= '9') || ch == '-')
      {
         num_str += ShortToString(ch);
         idx++;
         continue;
      }
      break;
   }
   if(num_str == "")
      return default_val;
   return StringToInteger(num_str);
}

//+------------------------------------------------------------------+
//| Hitung offset waktu server broker terhadap GMT (kelipatan 15 mnt)|
//+------------------------------------------------------------------+
long ComputeUtcOffsetSeconds(datetime &server_now, datetime &gmt_now)
{
   gmt_now = TimeGMT();
   server_now = TimeTradeServer();
   if(server_now <= 0)
      server_now = TimeCurrent();

   long raw_offset = (long)(server_now - gmt_now);
   // Bulatkan ke kelipatan 900 detik (15 menit) terdekat agar bebas drift 1-2 detik
   long rounded = (raw_offset >= 0)
      ? ((raw_offset + 450) / 900) * 900
      : ((raw_offset - 450) / 900) * 900;
   return rounded;
}

//+------------------------------------------------------------------+
//| Cek apakah simbol benar-benar tersedia di broker terminal        |
//+------------------------------------------------------------------+
bool SymbolExists(const string sym)
{
   if(sym == "")
      return false;
   if(SymbolInfoInteger(sym, SYMBOL_EXIST))
      return true;
   return SymbolSelect(sym, true);
}

//+------------------------------------------------------------------+
//| Resolusi simbol: exact match -> symbol+suffix                    |
//+------------------------------------------------------------------+
bool ResolveBrokerSymbol(const string raw_symbol, const string suffix, string &resolved)
{
   resolved = "";
   if(raw_symbol == "")
      return false;

   // 1. Exact match sesuai input
   if(SymbolExists(raw_symbol))
   {
      SymbolSelect(raw_symbol, true);
      resolved = raw_symbol;
      return true;
   }

   // 2. Fallback dengan suffix broker (case-sensitive, mis. EURUSD + m -> EURUSDm)
   if(suffix != "")
   {
      string with_suffix = raw_symbol + suffix;
      if(SymbolExists(with_suffix))
      {
         SymbolSelect(with_suffix, true);
         resolved = with_suffix;
         return true;
      }
   }

   return false;
}

//+------------------------------------------------------------------+
//| Bangun JSON error standar                                        |
//+------------------------------------------------------------------+
string BuildErrorJson(const string req_id, const string code, const string message)
{
   return StringFormat(
      "{\"ok\":false,\"id\":\"%s\",\"error_code\":\"%s\",\"error\":\"%s\"}",
      JsonEscape(req_id),
      JsonEscape(code),
      JsonEscape(message)
   );
}

//+------------------------------------------------------------------+
//| Bangun JSON metadata simbol & kuotasi terkini                    |
//+------------------------------------------------------------------+
string HandleSymbolOrPrice(const string req_id, const string raw_symbol, const string suffix)
{
   string sym = "";
   if(!ResolveBrokerSymbol(raw_symbol, suffix, sym))
   {
      string hint = (suffix == "")
         ? "Jika broker memakai suffix (mis. EURUSDm), atur MT5_SYMBOL_SUFFIX di .env."
         : StringFormat("Sudah mencoba '%s' dan '%s%s'.", raw_symbol, raw_symbol, suffix);
      return BuildErrorJson(
         req_id,
         "SYMBOL_NOT_FOUND",
         StringFormat("Simbol '%s' tidak ditemukan di MetaTrader 5. %s", raw_symbol, hint)
      );
   }

   int digits = (int)SymbolInfoInteger(sym, SYMBOL_DIGITS);
   if(digits < 0 || digits > 12)
      digits = 5;

   double point = SymbolInfoDouble(sym, SYMBOL_POINT);
   double tick_size = SymbolInfoDouble(sym, SYMBOL_TRADE_TICK_SIZE);
   if(tick_size <= 0.0)
      tick_size = point;

   double bid = SymbolInfoDouble(sym, SYMBOL_BID);
   double ask = SymbolInfoDouble(sym, SYMBOL_ASK);
   long spread_pts = SymbolInfoInteger(sym, SYMBOL_SPREAD);

   // Tunggu sebentar jika simbol baru di-select dan tick belum masuk
   if(bid <= 0.0)
   {
      for(int attempt = 0; attempt < 20 && !IsStopped(); attempt++)
      {
         Sleep(50);
         bid = SymbolInfoDouble(sym, SYMBOL_BID);
         ask = SymbolInfoDouble(sym, SYMBOL_ASK);
         spread_pts = SymbolInfoInteger(sym, SYMBOL_SPREAD);
         if(bid > 0.0)
            break;
      }
   }

   datetime server_now = 0;
   datetime gmt_now = 0;
   long utc_offset = ComputeUtcOffsetSeconds(server_now, gmt_now);

   return StringFormat(
      "{\"ok\":true,\"id\":\"%s\",\"resolved_symbol\":\"%s\",\"digits\":%d,"
      "\"point\":\"%s\",\"tick_size\":\"%s\",\"bid\":\"%s\",\"ask\":\"%s\","
      "\"spread_points\":%I64d,\"server_time\":%I64d,\"gmt_time\":%I64d,"
      "\"utc_offset_seconds\":%I64d}",
      JsonEscape(req_id),
      JsonEscape(sym),
      digits,
      DoubleToString(point, digits + 2),
      DoubleToString(tick_size, digits + 2),
      DoubleToString(bid, digits),
      DoubleToString(ask, digits),
      spread_pts,
      (long)server_now,
      (long)gmt_now,
      utc_offset
   );
}

//+------------------------------------------------------------------+
//| Bangun JSON array candlestick native dari MT5                    |
//+------------------------------------------------------------------+
string HandleKlines(
   const string req_id,
   const string raw_symbol,
   const string suffix,
   const string tf_str,
   const long raw_limit
)
{
   ENUM_TIMEFRAMES tf = ParseTimeframe(tf_str);
   if(tf == WRONG_VALUE)
   {
      return BuildErrorJson(
         req_id,
         "INVALID_REQUEST",
         StringFormat("Timeframe MT5 '%s' tidak valid.", tf_str)
      );
   }

   string sym = "";
   if(!ResolveBrokerSymbol(raw_symbol, suffix, sym))
   {
      return BuildErrorJson(
         req_id,
         "SYMBOL_NOT_FOUND",
         StringFormat("Simbol '%s' tidak ditemukan di MetaTrader 5.", raw_symbol)
      );
   }

   int limit = (int)MathMax(1, MathMin(raw_limit, 5000));
   int digits = (int)SymbolInfoInteger(sym, SYMBOL_DIGITS);
   if(digits < 0 || digits > 12)
      digits = 5;

   MqlRates rates[];
   ArraySetAsSeries(rates, false);

   int copied = 0;
   int waited_ms = 0;
   while(!IsStopped())
   {
      copied = CopyRates(sym, tf, 0, limit, rates);
      bool synced = (bool)SeriesInfoInteger(sym, tf, SERIES_SYNCHRONIZED);
      if(copied > 0 && synced)
         break;
      if(waited_ms >= HISTORY_SYNC_MAX_MS)
         break;
      Sleep(100);
      waited_ms += 100;
   }

   if(copied <= 0)
   {
      int err = GetLastError();
      return BuildErrorJson(
         req_id,
         "HISTORY_UNAVAILABLE",
         StringFormat(
            "Gagal mengambil history %s (%s) dari MT5 (CopyRates=%d, err=%d). "
            "Pastikan koneksi broker aktif.",
            sym, tf_str, copied, err
         )
      );
   }

   datetime server_now = 0;
   datetime gmt_now = 0;
   long utc_offset = ComputeUtcOffsetSeconds(server_now, gmt_now);
   int period_seconds = PeriodSeconds(tf);

   string header = StringFormat(
      "{\"ok\":true,\"id\":\"%s\",\"resolved_symbol\":\"%s\",\"timeframe\":\"%s\","
      "\"digits\":%d,\"bar_period_seconds\":%d,\"server_time\":%I64d,"
      "\"gmt_time\":%I64d,\"utc_offset_seconds\":%I64d,\"candles\":[",
      JsonEscape(req_id),
      JsonEscape(sym),
      JsonEscape(tf_str),
      digits,
      period_seconds,
      (long)server_now,
      (long)gmt_now,
      utc_offset
   );

   string rows = "";
   for(int i = 0; i < copied; i++)
   {
      string row = StringFormat(
         "{\"time\":%I64d,\"open\":\"%s\",\"high\":\"%s\",\"low\":\"%s\","
         "\"close\":\"%s\",\"real_volume\":%I64d,\"tick_volume\":%I64d}",
         (long)rates[i].time,
         DoubleToString(rates[i].open, digits),
         DoubleToString(rates[i].high, digits),
         DoubleToString(rates[i].low, digits),
         DoubleToString(rates[i].close, digits),
         rates[i].real_volume,
         rates[i].tick_volume
      );
      if(i > 0)
         rows += ",";
      rows += row;
   }

   return header + rows + "]}";
}

//+------------------------------------------------------------------+
//| Tulis heartbeat berkala agar CLI dapat deteksi status Service    |
//+------------------------------------------------------------------+
void WriteHeartbeat()
{
   datetime server_now = 0;
   datetime gmt_now = 0;
   long utc_offset = ComputeUtcOffsetSeconds(server_now, gmt_now);
   string broker_server = AccountInfoString(ACCOUNT_SERVER);

   string json = StringFormat(
      "{\"status\":\"ok\",\"server_time\":%I64d,\"gmt_time\":%I64d,"
      "\"utc_offset_seconds\":%I64d,\"account_server\":\"%s\"}",
      (long)server_now,
      (long)gmt_now,
      utc_offset,
      JsonEscape(broker_server)
   );
   WriteFileAtomic(HEARTBEAT_TMP, HEARTBEAT_FILE, json);
}

//+------------------------------------------------------------------+
//| Bersihkan file request/response yatim yang sudah kadaluarsa      |
//+------------------------------------------------------------------+
void CleanupStaleFiles(const string pattern)
{
   string fname = "";
   long search = FileFindFirst(BRIDGE_DIR + "\\" + pattern, fname);
   if(search == INVALID_HANDLE)
      return;

   datetime now_local = TimeLocal();
   do
   {
      string full_rel = BRIDGE_DIR + "\\" + fname;
      long mtime = FileGetInteger(full_rel, FILE_MODIFY_DATE);
      if(mtime > 0 && (long)now_local - mtime > STALE_FILE_AGE_S)
         FileDelete(full_rel);
   }
   while(FileFindNext(search, fname) && !IsStopped());

   FileFindClose(search);
}

//+------------------------------------------------------------------+
//| Proses seluruh file request req_*.json yang masuk                |
//+------------------------------------------------------------------+
void ProcessPendingRequests()
{
   string fname = "";
   long search = FileFindFirst(BRIDGE_DIR + "\\req_*.json", fname);
   if(search == INVALID_HANDLE)
      return;

   string pending[];
   int count = 0;
   do
   {
      ArrayResize(pending, count + 1);
      pending[count] = fname;
      count++;
   }
   while(FileFindNext(search, fname) && !IsStopped());
   FileFindClose(search);

   for(int i = 0; i < count && !IsStopped(); i++)
   {
      string req_rel = BRIDGE_DIR + "\\" + pending[i];
      string body = "";
      if(!ReadFileUtf8(req_rel, body) || body == "")
         continue;

      string req_id = ExtractJsonString(body, "id");
      if(req_id == "")
      {
         // Ambil id dari nama file req_<id>.json sebagai fallback
         req_id = pending[i];
         StringReplace(req_id, "req_", "");
         StringReplace(req_id, ".json", "");
      }

      string action = ExtractJsonString(body, "action");
      string symbol = ExtractJsonString(body, "symbol");
      string suffix = ExtractJsonString(body, "suffix");
      string tf_str = ExtractJsonString(body, "timeframe");
      long limit = ExtractJsonInt(body, "limit", 200);

      string response = "";
      if(action == "symbol_info" || action == "price")
         response = HandleSymbolOrPrice(req_id, symbol, suffix);
      else if(action == "klines")
         response = HandleKlines(req_id, symbol, suffix, tf_str, limit);
      else
         response = BuildErrorJson(
            req_id,
            "INVALID_REQUEST",
            StringFormat("Action '%s' tidak dikenali.", action)
         );

      string res_tmp = StringFormat("%s\\res_%s.tmp", BRIDGE_DIR, req_id);
      string res_fin = StringFormat("%s\\res_%s.json", BRIDGE_DIR, req_id);
      WriteFileAtomic(res_tmp, res_fin, response);
      FileDelete(req_rel);
   }
}

//+------------------------------------------------------------------+
//| Entry point utama MQL5 Service                                   |
//+------------------------------------------------------------------+
void OnStart()
{
   FolderCreate(BRIDGE_DIR);
   Print("SmcPromptBridge aktif di MQL5\\Files\\", BRIDGE_DIR);

   datetime last_heartbeat = 0;
   datetime last_cleanup = 0;

   while(!IsStopped())
   {
      datetime now_local = TimeLocal();
      if((long)(now_local - last_heartbeat) >= HEARTBEAT_INTERVAL_S)
      {
         WriteHeartbeat();
         last_heartbeat = now_local;
      }

      ProcessPendingRequests();

      if((long)(now_local - last_cleanup) >= STALE_FILE_AGE_S)
      {
         CleanupStaleFiles("res_*.json");
         CleanupStaleFiles("req_*.json");
         CleanupStaleFiles("*.tmp");
         last_cleanup = now_local;
      }

      Sleep(POLL_SLEEP_MS);
   }

   FileDelete(HEARTBEAT_FILE);
   Print("SmcPromptBridge dihentikan.");
}
//+------------------------------------------------------------------+
