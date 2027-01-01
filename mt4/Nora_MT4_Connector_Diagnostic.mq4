// Nora MT4 Connector - demo-only execution edition
// DEMO AUTO-TRADING: enabled by default; IsDemo() guard blocks every non-demo account. Attach to one chart; signals route by broker symbol.
// Add https://nora-mt5-bridge.onrender.com to MT4:
// Tools > Options > Expert Advisors > Allow WebRequest for listed URL.
#property strict

extern string BridgeBaseUrl = "https://nora-mt5-bridge.onrender.com";
extern string BridgeToken = "";
extern bool EnableTrading = true;        // DEMO AUTO-TRADING: IsDemo() guard blocks every non-demo account.
extern double RiskPercent = 0.25;        // Risk per trade as % of account equity.
extern double MaxLot = 0.10;             // Hard volume cap.
extern int MaxOpenPositions = 4;         // Positions for this EA's magic number.
extern int MagicNumber = 26121601;
extern int PollSeconds = 15;              // Lower polling load on the free database.
extern int SlippagePoints = 30;
extern string SymbolSuffix = "";         // Example: ".a" if broker uses EURUSD.a
extern string AllowedSymbols = "EURUSD,BTCUSD"; // Demo execution allowlist; BTC symbol is resolved against broker Market Watch.

string lastProcessedId = "";
string lastResultId = "";
string lastResultStatus = "";
string lastResultDetails = "";
bool lastResultSent = true;
bool configWarningShown = false;
datetime lastEmptyQueueLog = 0;

string JsonValue(string json, string key)
{
   string needle = "\"" + key + "\"";
   int p = StringFind(json, needle, 0);
   if(p < 0) return "";
   p += StringLen(needle);
   while(p < StringLen(json) && StringGetCharacter(json, p) == ' ') p++;
   if(p >= StringLen(json) || StringGetCharacter(json, p) != ':') return "";
   p++;
   while(p < StringLen(json) && StringGetCharacter(json, p) == ' ') p++;
   if(p >= StringLen(json)) return "";
   if(StringGetCharacter(json, p) == '"')
   {
      int e = StringFind(json, "\"", p + 1);
      if(e < 0) return "";
      return StringSubstr(json, p + 1, e - p - 1);
   }
   int e = p;
   while(e < StringLen(json) && StringGetCharacter(json, e) != ',' && StringGetCharacter(json, e) != '}' && StringGetCharacter(json, e) != ' ') e++;
   return StringSubstr(json, p, e - p);
}
string ResolveSymbol(string raw)
{
   // Brokers may display crypto symbols as BTCUSD, BTC USD, or BTC/USD.
   // Try the feed symbol and common broker spellings without guessing a suffix.
   string candidates[3];
   candidates[0] = raw;
   candidates[1] = raw;
   candidates[2] = raw;
   StringReplace(candidates[1], "/", "");
   StringReplace(candidates[2], "/", " ");
   for(int i = 0; i < 3; i++)
   {
      string candidate = candidates[i] + SymbolSuffix;
      if(MarketInfo(candidate, MODE_POINT) > 0) return candidate;
   }
   return "";
}
string ProcessedKey(string id)
{
   string safe = id;
   StringReplace(safe, "-", "_");
   StringReplace(safe, "/", "_");
   return "NORA_" + IntegerToString(MagicNumber) + "_" + StringSubstr(safe, 0, 32);
}

int ResultStatusCode(string status)
{
   if(status == "executed") return 1;
   if(status == "placed") return 2;
   if(status == "rejected") return 3;
   if(status == "failed") return 4;
   if(status == "dry_run") return 5;
   return 0;
}

string ResultStatusText(int code)
{
   if(code == 1) return "executed";
   if(code == 2) return "placed";
   if(code == 3) return "rejected";
   if(code == 4) return "failed";
   if(code == 5) return "dry_run";
   return "";
}

int FindExistingOrderTicket(string id)
{
   if(id == "") return -1;
   string prefix = StringSubstr(id, 0, 24);

   // Check live trades and history. If the result POST was lost after a fill,
   // report the existing ticket instead of submitting a second order.
   for(int pool = 0; pool < 2; pool++)
   {
      int total = (pool == 0) ? OrdersTotal() : OrdersHistoryTotal();
      int mode = (pool == 0) ? MODE_TRADES : MODE_HISTORY;
      for(int i = total - 1; i >= 0; i--)
      {
         if(!OrderSelect(i, SELECT_BY_POS, mode)) continue;
         if(OrderMagicNumber() != MagicNumber) continue;
         if(StringFind(OrderComment(), prefix, 0) == 0) return OrderTicket();
      }
   }
   return -1;
}

string NormalizeSymbolKey(string value)
{
   StringToUpper(value);
   StringReplace(value, "/", "");
   StringReplace(value, " ", "");
   StringReplace(value, "-", "");
   return value;
}
bool IsAllowedSymbol(string symbol)
{
   string normalized = symbol;
   if(SymbolSuffix != "") StringReplace(normalized, SymbolSuffix, "");
   normalized = NormalizeSymbolKey(normalized);
   string items[];
   int count = StringSplit(AllowedSymbols, ',', items);
   for(int i = 0; i < count; i++)
   {
      string allowed = NormalizeSymbolKey(items[i]);
      if(allowed != "" && allowed == normalized) return true;
   }
   return false;
}

double NormalizeLots(string symbol, double lots)
{
   double step = MarketInfo(symbol, MODE_LOTSTEP);
   double minLot = MarketInfo(symbol, MODE_MINLOT);
   // Hard cap: configuration can lower volume, never raise it above 0.10 lot.
   double maxLot = MathMin(MarketInfo(symbol, MODE_MAXLOT), MathMin(MaxLot, 0.10));
   if(step <= 0 || maxLot < minLot) return 0;
   lots = MathFloor(lots / step) * step;
   lots = MathMin(lots, maxLot);
   if(lots < minLot) return 0;
   int digits = 2;
   if(step >= 1.0) digits = 0;
   else if(step >= 0.1) digits = 1;
   else if(step >= 0.01) digits = 2;
   else if(step >= 0.001) digits = 3;
   else digits = 4;
   return NormalizeDouble(lots, digits);
}
double CalculateLots(string symbol, int type, double entry, double sl,
                     double &riskMoney, double &lossPerLot, double &rawLots)
{
   // Hard cap at 0.25% risk per trade. Users may choose a lower percentage,
   // but changing the input cannot increase risk above the system ceiling.
   double effectiveRiskPercent = MathMin(MathMax(RiskPercent, 0.0), 0.25);
   if(RiskPercent > 0.25)
      Print("Nora risk input capped at 0.25%; requested=", DoubleToString(RiskPercent, 2));
   riskMoney = AccountEquity() * effectiveRiskPercent / 100.0;
   lossPerLot = 0.0;
   rawLots = 0.0;
   double tickValue = MarketInfo(symbol, MODE_TICKVALUE);
   double tickSize = MarketInfo(symbol, MODE_TICKSIZE);
   if(tickValue <= 0 || tickSize <= 0) return 0;
   lossPerLot = MathAbs(entry - sl) / tickSize * tickValue;
   if(lossPerLot <= 0) return 0;
   rawLots = riskMoney / lossPerLot;
   return NormalizeLots(symbol, rawLots);
}

bool ReportResult(string id, string status, string details)
{
   lastResultId = id;
   lastResultStatus = status;
   lastResultDetails = details;
   lastResultSent = false;
   int statusCode = ResultStatusCode(status);
   if(statusCode > 0)
   {
      GlobalVariableSet(ProcessedKey(id), statusCode);
      }
   string url = BridgeBaseUrl + "/result";
   string body = "{\"id\":\"" + id + "\",\"status\":\"" + status + "\",\"details\":\"" + details + "\"}";
   char post[], result[];
   int n = StringToCharArray(body, post, 0, WHOLE_ARRAY, CP_UTF8);
   if(n > 0) ArrayResize(post, n - 1);
   string headers = "Content-Type: application/json\r\nAuthorization: Bearer " + BridgeToken + "\r\n";
   string responseHeaders;
   ResetLastError();
   int code = WebRequest("POST", url, headers, 5000, post, result, responseHeaders);
   if(code == 200)
   {
      lastResultSent = true;
      return true;
   }
   Print("Nora result report failed. HTTP=", code, " err=", GetLastError(), ". Will retry when queue redelivers.");
   return false;
}

void PollBridge()
{
   if(StringFind(BridgeBaseUrl, "YOUR-BRIDGE") >= 0 || BridgeToken == "" || StringFind(BridgeToken, "SET_THE_SAME") == 0)
   {
      if(!configWarningShown)
      {
         Print("Nora bridge NOT configured: check BridgeBaseUrl and BridgeToken in EA Inputs. Token value is never printed.");
         configWarningShown = true;
      }
      return;
   }
   char data[], result[];
   string responseHeaders;
   string headers = "Authorization: Bearer " + BridgeToken + "\r\n";
   ResetLastError();
   int code = WebRequest("GET", BridgeBaseUrl + "/next", headers, 5000, data, result, responseHeaders);
   if(code != 200)
   {
      Print("Nora bridge GET failed: HTTP=", code, " err=", GetLastError());
      return;
   }
   string json = CharArrayToString(result, 0, -1, CP_UTF8);
   int signalPos = StringFind(json, "\"signal\":", 0);
   if(signalPos < 0)
   {
      if(TimeCurrent() - lastEmptyQueueLog >= 60)
      {
         Print("Nora bridge connected: queue is empty; waiting for signal.");
         lastEmptyQueueLog = TimeCurrent();
      }
      return;
   }
   int objectStart = StringFind(json, "{", signalPos);
   if(objectStart < 0) return;
   int objectEnd = StringFind(json, "}", objectStart);
   if(objectEnd < 0) return;
   string signalJson = StringSubstr(json, objectStart, objectEnd-objectStart+1);
   string id = JsonValue(signalJson, "id");
   if(id == "") return;
   if(id == lastProcessedId)
   {
      if(lastResultId == id && !lastResultSent)
         ReportResult(id, lastResultStatus, lastResultDetails);
      return;
   }
   string processedKey = ProcessedKey(id);
   if(GlobalVariableCheck(processedKey))
   {
      string previousStatus = ResultStatusText((int)GlobalVariableGet(processedKey));
      if(previousStatus != "")
      {
         lastProcessedId = id;
         ReportResult(id, previousStatus, "Recovered previous MT4 result after reconnect; no new order sent");
         return;
      }
   }
   int existingTicket = FindExistingOrderTicket(id);
   if(existingTicket > 0)
   {
      lastProcessedId = id;
      ReportResult(id, "executed", "Existing demo order found after reconnect; ticket=" + IntegerToString(existingTicket));
      return;
   }
   string rawSymbol = JsonValue(signalJson, "symbol");
   string symbol = ResolveSymbol(rawSymbol);
   string direction = JsonValue(signalJson, "direction");
   string timeframe = JsonValue(signalJson, "timeframe");
   double sl = StrToDouble(JsonValue(signalJson, "stop_loss"));
   double tp = StrToDouble(JsonValue(signalJson, "take_profit"));
   datetime issuedAt = (datetime)StrToInteger(JsonValue(signalJson, "issued_at"));
   if(symbol == "" || (direction != "BUY" && direction != "SELL") || sl <= 0 || tp <= 0)
   {
      ReportResult(id, "rejected", "Invalid symbol, direction or SL/TP");
      lastProcessedId = id;
      return;
   }
   int maxAge = 0;
   if(timeframe == "5min") maxAge = 900;
   else if(timeframe == "15min") maxAge = 2100;
   else if(timeframe == "1h") maxAge = 7200;
   // Use bridge UTC time, not the Windows PC clock.
   datetime serverNow = (datetime)StrToInteger(JsonValue(json, "server_time_utc"));
   if(serverNow <= 0) serverNow = TimeGMT(); // compatibility with older bridge responses
   int age = (int)(serverNow - issuedAt);
   if(issuedAt <= 0 || maxAge <= 0 || age < -60 || age > maxAge)
   {
      ReportResult(id, "rejected", "Stale or invalid signal timestamp; no order sent");
      lastProcessedId = id;
      Print("Nora safety block: stale/invalid signal ", id, " age=", age);
      return;
   }
   if(!IsAllowedSymbol(symbol))
   {
      ReportResult(id, "rejected", "Symbol is not in AllowedSymbols; no order sent");
      lastProcessedId = id;
      return;
   }
   if(!EnableTrading)
   {
      Print("NORA MT4 DRY RUN: ", id, " ", symbol, " ", direction, " SL=", DoubleToString(sl, Digits), " TP=", DoubleToString(tp, Digits));
      ReportResult(id, "dry_run", "MT4 connected; EnableTrading=false; no order sent");
      lastProcessedId = id;
      return;
   }
   if(!IsDemo())
   {
      ReportResult(id, "rejected", "Trading blocked: demo account required");
      lastProcessedId = id;
      Print("Nora safety block: demo account required.");
      return;
   }
   int openCount = 0;
   for(int i=OrdersTotal()-1; i>=0; i--)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES)) continue;
      if(OrderMagicNumber() == MagicNumber && (OrderType() == OP_BUY || OrderType() == OP_SELL)) openCount++;
   }
   int effectiveMaxPositions = (int)MathMin(MaxOpenPositions, 4);
   if(openCount >= effectiveMaxPositions)
   {
      ReportResult(id, "rejected", "MaxOpenPositions reached");
      lastProcessedId = id;
      return;
   }
   // Select the routed symbol explicitly. RefreshRates() alone refreshes the chart symbol,
   // which may be EURUSD while this queued signal is for BTCUSD.
   if(!SymbolSelect(symbol, true))
   {
      string selectError = "SymbolSelect failed for broker symbol " + symbol +
                           "; raw_signal_symbol=" + rawSymbol;
      Print("Nora symbol selection block: ", selectError);
      ReportResult(id, "rejected", selectError);
      lastProcessedId = id;
      return;
   }
   RefreshRates();

   double point = MarketInfo(symbol, MODE_POINT);
   int digits = (int)MarketInfo(symbol, MODE_DIGITS);
   double bid = MarketInfo(symbol, MODE_BID);
   double ask = MarketInfo(symbol, MODE_ASK);
   datetime quoteTime = (datetime)MarketInfo(symbol, MODE_TIME);
   int quoteAge = (quoteTime > 0) ? (int)(TimeCurrent() - quoteTime) : 2147483647;
   double price = (direction == "BUY") ? ask : bid;

   sl = NormalizeDouble(sl, digits);
   tp = NormalizeDouble(tp, digits);

   string quoteDetails = StringFormat(
      "raw_symbol=%s; broker_symbol=%s; direction=%s; bid=%.8f; ask=%.8f; used_price=%.8f; quote_time=%s; quote_age_sec=%d; point=%.10f; digits=%d; signal_SL=%.8f; signal_TP=%.8f",
      rawSymbol, symbol, direction, bid, ask, price,
      (quoteTime > 0 ? TimeToString(quoteTime, TIME_DATE|TIME_SECONDS) : "unavailable"),
      quoteAge, point, digits, sl, tp
   );
   Print("Nora broker quote diagnostic: ", quoteDetails);

   if(point <= 0 || bid <= 0 || ask <= 0 || price <= 0 || quoteTime <= 0)
   {
      string invalidQuote = "Invalid broker quote or point size; " + quoteDetails;
      ReportResult(id, "rejected", invalidQuote);
      lastProcessedId = id;
      return;
   }
   // Do not execute against an old BTC quote when the EA is attached to another chart.
   if(quoteAge < -60 || quoteAge > 180)
   {
      string staleQuote = "Broker quote is stale or clock-inconsistent; no order sent; " + quoteDetails;
      Print("Nora stale quote safety block: ", staleQuote);
      ReportResult(id, "rejected", staleQuote);
      lastProcessedId = id;
      return;
   }

   // Respect broker stop/freeze distances. If a valid signal level is too close,
   // widen it to the broker minimum; lot sizing below is recalculated from the
   // adjusted SL so the configured percentage risk remains the upper bound.
   double stopLevel = MarketInfo(symbol, MODE_STOPLEVEL);
   double freezeLevel = MarketInfo(symbol, MODE_FREEZELEVEL);
   double minStopDistance = (MathMax(stopLevel, freezeLevel) + 2.0) * point;
   if(minStopDistance < 2.0 * point) minStopDistance = 2.0 * point;
   if(direction == "BUY")
   {
      if(!(sl < price && tp > price))
      {
         string geometryDetails = "Price moved beyond signal SL/TP geometry; " + quoteDetails;
         Print("Nora BUY geometry rejection: ", geometryDetails);
         ReportResult(id, "rejected", geometryDetails);
         lastProcessedId = id;
         return;
      }
      if(price - sl < minStopDistance) sl = NormalizeDouble(price - minStopDistance, digits);
      if(tp - price < minStopDistance) tp = NormalizeDouble(price + minStopDistance, digits);
   }
   else
   {
      if(!(tp < price && sl > price))
      {
         string geometryDetails = "Price moved beyond signal SL/TP geometry; " + quoteDetails;
         Print("Nora SELL geometry rejection: ", geometryDetails);
         ReportResult(id, "rejected", geometryDetails);
         lastProcessedId = id;
         return;
      }
      if(sl - price < minStopDistance) sl = NormalizeDouble(price + minStopDistance, digits);
      if(price - tp < minStopDistance) tp = NormalizeDouble(price - minStopDistance, digits);
   }
   Print("Nora broker stop check: min_distance=", DoubleToString(minStopDistance, digits),
         " adjusted_SL=", DoubleToString(sl, digits), " adjusted_TP=", DoubleToString(tp, digits));
   int orderType = (direction == "BUY") ? OP_BUY : OP_SELL;
   double riskMoney = 0.0, lossPerLot = 0.0, rawLots = 0.0;
   double lots = CalculateLots(symbol, orderType, price, sl, riskMoney, lossPerLot, rawLots);
   if(lots <= 0)
   {
      double minLot = MarketInfo(symbol, MODE_MINLOT);
      double lotStep = MarketInfo(symbol, MODE_LOTSTEP);
      double tickValue = MarketInfo(symbol, MODE_TICKVALUE);
      double tickSize = MarketInfo(symbol, MODE_TICKSIZE);
      string details = StringFormat(
         "Risk cap: risk=%.2f; raw_lots=%.5f; min_lot=%.5f; lot_step=%.5f; loss_per_lot=%.2f; tick_value=%.5f; tick_size=%.5f",
         riskMoney, rawLots, minLot, lotStep, lossPerLot, tickValue, tickSize
      );
      Print("Nora volume safety block: ", details);
      ReportResult(id, "rejected", details);
      lastProcessedId = id;
      return;
   }
   string comment = StringSubstr(id, 0, 30);
   int ticket = OrderSend(symbol, orderType, lots, price, SlippagePoints, sl, tp, comment, MagicNumber, 0, clrNONE);
   if(ticket > 0)
   {
      lastProcessedId = id;
      ReportResult(id, "executed", "Demo order opened; ticket=" + IntegerToString(ticket));
      Print("Nora demo order opened. Ticket=", ticket, " lots=", lots);
   }
   else
   {
      int err = GetLastError();
      lastProcessedId = id;
      ReportResult(id, "failed", "OrderSend failed; error=" + IntegerToString(err));
      Print("Nora OrderSend failed. Error=", err);
   }
}
int OnInit()
{
   int effectivePollSeconds = (int)MathMax(PollSeconds, 15);
   if(PollSeconds < 15)
      Print("Nora poll interval raised to 15 seconds to protect the free database.");
   EventSetTimer(effectivePollSeconds);
   bool configured = (StringFind(BridgeBaseUrl, "YOUR-BRIDGE") < 0 && BridgeToken != "" && StringFind(BridgeToken, "SET_THE_SAME") != 0);
   Print("Nora MT4 Bridge initialized. EnableTrading=", EnableTrading, " (false=dry-run), Bridge settings configured=", configured, ". Allow WebRequest for ", BridgeBaseUrl);
   return(INIT_SUCCEEDED);
}
void OnDeinit(const int reason) { EventKillTimer(); }
void OnTimer() { PollBridge(); }
