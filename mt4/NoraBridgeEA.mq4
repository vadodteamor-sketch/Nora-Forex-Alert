// Nora MT4 Bridge Expert Advisor
// DEMO-FIRST: EnableTrading defaults to false. Attach to ONE chart only.
// Add https://nora-mt5-bridge.onrender.com to MT4:
// Tools > Options > Expert Advisors > Allow WebRequest for listed URL.
#property strict

extern string BridgeBaseUrl = "https://nora-mt5-bridge.onrender.com";
extern string BridgeToken = "SET_THE_SAME_LONG_RANDOM_TOKEN";
extern bool EnableTrading = false;       // SAFE DEFAULT: dry-run until explicitly enabled on demo.
extern double RiskPercent = 0.25;        // Risk per trade as % of account equity.
extern double MaxLot = 0.10;             // Hard volume cap.
extern int MaxOpenPositions = 4;         // Positions for this EA's magic number.
extern int MagicNumber = 26121601;
extern int PollSeconds = 5;
extern int SlippagePoints = 30;
extern string SymbolSuffix = "";         // Example: ".a" if broker uses EURUSD.a

string lastProcessedId = "";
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
   StringReplace(raw, "/", "");
   string s = raw + SymbolSuffix;
   if(MarketInfo(s, MODE_POINT) > 0) return s;
   return "";
}
bool AlreadyProcessed(string id)
{
   if(id == "" || id == lastProcessedId) return true;
   string prefix = StringSubstr(id, 0, 24);

   // Check both live trades and account history. A broker may append text to
   // order comments, and a closed order must never be replayed after an EA restart.
   for(int pool = 0; pool < 2; pool++)
   {
      int total = (pool == 0) ? OrdersTotal() : OrdersHistoryTotal();
      int mode = (pool == 0) ? MODE_TRADES : MODE_HISTORY;
      for(int i = total - 1; i >= 0; i--)
      {
         if(!OrderSelect(i, SELECT_BY_POS, mode)) continue;
         if(OrderMagicNumber() != MagicNumber) continue;
         if(StringFind(OrderComment(), prefix, 0) == 0) return true;
      }
   }
   return false;
}
double NormalizeLots(string symbol, double lots)
{
   double step = MarketInfo(symbol, MODE_LOTSTEP);
   double minLot = MarketInfo(symbol, MODE_MINLOT);
   double maxLot = MathMin(MarketInfo(symbol, MODE_MAXLOT), MaxLot);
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
double CalculateLots(string symbol, int type, double entry, double sl)
{
   double riskMoney = AccountEquity() * RiskPercent / 100.0;
   double tickValue = MarketInfo(symbol, MODE_TICKVALUE);
   double tickSize = MarketInfo(symbol, MODE_TICKSIZE);
   if(tickValue <= 0 || tickSize <= 0) return 0;
   double lossPerLot = MathAbs(entry - sl) / tickSize * tickValue;
   if(lossPerLot <= 0) return 0;
   return NormalizeLots(symbol, riskMoney / lossPerLot);
}
void ReportResult(string id, string status, string details)
{
   string url = BridgeBaseUrl + "/result";
   string body = "{\"id\":\"" + id + "\",\"status\":\"" + status + "\",\"details\":\"" + details + "\"}";
   char post[], result[];
   int n = StringToCharArray(body, post, 0, WHOLE_ARRAY, CP_UTF8);
   if(n > 0) ArrayResize(post, n - 1);
   string headers = "Content-Type: application/json\r\nAuthorization: Bearer " + BridgeToken + "\r\n";
   string responseHeaders;
   int code = WebRequest("POST", url, headers, 5000, post, result, responseHeaders);
   if(code != 200) Print("Nora result report failed. HTTP=", code, " err=", GetLastError());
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
   if(id == "" || AlreadyProcessed(id)) return;
   string symbol = ResolveSymbol(JsonValue(signalJson, "symbol"));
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
   int age = (int)(TimeGMT() - issuedAt);
   if(issuedAt <= 0 || maxAge <= 0 || age < -60 || age > maxAge)
   {
      ReportResult(id, "rejected", "Stale or invalid signal timestamp; no order sent");
      lastProcessedId = id;
      Print("Nora safety block: stale/invalid signal ", id, " age=", age);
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
   if(openCount >= MaxOpenPositions)
   {
      ReportResult(id, "rejected", "MaxOpenPositions reached");
      lastProcessedId = id;
      return;
   }
   RefreshRates();
   double point = MarketInfo(symbol, MODE_POINT);
   int digits = (int)MarketInfo(symbol, MODE_DIGITS);
   double price = (direction == "BUY") ? MarketInfo(symbol, MODE_ASK) : MarketInfo(symbol, MODE_BID);
   sl = NormalizeDouble(sl, digits);
   tp = NormalizeDouble(tp, digits);
   if(point <= 0 || price <= 0)
   {
      ReportResult(id, "rejected", "Invalid broker quote or point size");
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
         ReportResult(id, "rejected", "Price moved beyond signal SL/TP geometry");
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
         ReportResult(id, "rejected", "Price moved beyond signal SL/TP geometry");
         lastProcessedId = id;
         return;
      }
      if(sl - price < minStopDistance) sl = NormalizeDouble(price + minStopDistance, digits);
      if(price - tp < minStopDistance) tp = NormalizeDouble(price - minStopDistance, digits);
   }
   Print("Nora broker stop check: min_distance=", DoubleToString(minStopDistance, digits),
         " adjusted_SL=", DoubleToString(sl, digits), " adjusted_TP=", DoubleToString(tp, digits));
   int orderType = (direction == "BUY") ? OP_BUY : OP_SELL;
   double lots = CalculateLots(symbol, orderType, price, sl);
   if(lots <= 0)
   {
      ReportResult(id, "rejected", "Calculated volume below broker minimum or invalid");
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
   if(PollSeconds < 2) return(INIT_PARAMETERS_INCORRECT);
   EventSetTimer(PollSeconds);
   bool configured = (StringFind(BridgeBaseUrl, "YOUR-BRIDGE") < 0 && BridgeToken != "" && StringFind(BridgeToken, "SET_THE_SAME") != 0);
   Print("Nora MT4 Bridge initialized. EnableTrading=", EnableTrading, " (false=dry-run), Bridge settings configured=", configured, ". Allow WebRequest for ", BridgeBaseUrl);
   return(INIT_SUCCEEDED);
}
void OnDeinit(const int reason) { EventKillTimer(); }
void OnTimer() { PollBridge(); }
