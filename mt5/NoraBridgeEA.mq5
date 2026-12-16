// Nora MT5 Bridge Expert Advisor
// DEMO-FIRST: EnableTrading defaults to false. Attach to one chart only.
#property strict
#property version "1.00"
#include <Trade/Trade.mqh>

input string BridgeBaseUrl = "https://YOUR-BRIDGE.onrender.com";
input string BridgeToken = "SET_THE_SAME_LONG_RANDOM_TOKEN";
input bool EnableTrading = false;       // Keep false for initial connection test.
input double RiskPercent = 0.25;        // Risk per trade as % of equity.
input double MaxLot = 0.10;             // Hard volume cap.
input int MaxOpenPositions = 1;         // Across this EA's magic number.
input ulong MagicNumber = 26121601;
input int PollSeconds = 5;
input int SlippagePoints = 30;
input string SymbolSuffix = "";         // Example: ".a" if broker uses EURUSD.a

CTrade trade;
string lastProcessedId = "";

string JsonValue(string json, string key)
{
   string needle = "\"" + key + "\":";
   int p = StringFind(json, needle);
   if(p < 0) return "";
   p += StringLen(needle);
   while(p < StringLen(json) && StringGetCharacter(json, p) == ' ') p++;
   if(p < StringLen(json) && StringGetCharacter(json, p) == '"')
   {
      int e = StringFind(json, "\"", p + 1);
      if(e < 0) return "";
      return StringSubstr(json, p + 1, e - p - 1);
   }
   int e = p;
   while(e < StringLen(json) && StringGetCharacter(json, e) != ',' && StringGetCharacter(json, e) != '}') e++;
   return StringSubstr(json, p, e - p);
}

string ResolveSymbol(string raw)
{
   string s = raw;
   StringReplace(s, "/", "");
   s += SymbolSuffix;
   if(SymbolSelect(s, true)) return s;
   return "";
}

bool AlreadyProcessed(string id)
{
   if(id == "" || id == lastProcessedId) return true;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket > 0 && PositionGetInteger(POSITION_MAGIC) == (long)MagicNumber &&
         PositionGetString(POSITION_COMMENT) == id) return true;
   }
   return false;
}

double CalculateVolume(string symbol, ENUM_ORDER_TYPE type, double entry, double sl)
{
   double riskMoney = AccountInfoDouble(ACCOUNT_EQUITY) * RiskPercent / 100.0;
   double lossOneLot = 0.0;
   if(!OrderCalcProfit(type, symbol, 1.0, entry, sl, lossOneLot)) return 0.0;
   lossOneLot = MathAbs(lossOneLot);
   if(lossOneLot <= 0.0) return 0.0;
   double step = SymbolInfoDouble(symbol, SYMBOL_VOLUME_STEP);
   double minVol = SymbolInfoDouble(symbol, SYMBOL_VOLUME_MIN);
   double maxVol = MathMin(SymbolInfoDouble(symbol, SYMBOL_VOLUME_MAX), MaxLot);
   if(step <= 0.0 || maxVol < minVol) return 0.0;
   double volume = MathFloor((riskMoney / lossOneLot) / step) * step;
   volume = MathMin(volume, maxVol);
   if(volume < minVol) return 0.0;
   int volumeDigits = 0;
   double scaledStep = step;
   while(volumeDigits < 8 && MathAbs(scaledStep - MathRound(scaledStep)) > 0.00000001)
   {
      scaledStep *= 10.0;
      volumeDigits++;
   }
   return NormalizeDouble(volume, volumeDigits);
}

void PollBridge()
{
   if(StringFind(BridgeBaseUrl, "YOUR-BRIDGE") >= 0 || BridgeToken == "" ||
      StringFind(BridgeToken, "SET_THE_SAME") == 0) return;
   string url = BridgeBaseUrl + "/next";
   char data[], result[];
   string headers = "Authorization: Bearer " + BridgeToken + "\r\n";
   string responseHeaders;
   ResetLastError();
   int code = WebRequest("GET", url, headers, 5000, data, result, responseHeaders);
   if(code != 200) { Print("Nora bridge GET failed: HTTP ", code, " err=", GetLastError()); return; }
   string json = CharArrayToString(result);
   // The bridge wraps the payload as {"signal": {...}}; ignore an empty queue.
   int signalPos = StringFind(json, "\"signal\":");
   if(signalPos < 0) return;
   int objectStart = StringFind(json, "{", signalPos);
   if(objectStart < 0) return;
   int objectEnd = StringFind(json, "}", objectStart);
   if(objectEnd < 0) return;
   string signalJson = StringSubstr(json, objectStart, objectEnd - objectStart + 1);
   string id = JsonValue(signalJson, "id");
   if(id == "" || AlreadyProcessed(id)) return;
   string symbolRaw = JsonValue(signalJson, "symbol");
   string direction = JsonValue(signalJson, "direction");
   double sl = StringToDouble(JsonValue(signalJson, "stop_loss"));
   double tp = StringToDouble(JsonValue(signalJson, "take_profit"));
   string symbol = ResolveSymbol(symbolRaw);
   if(symbol == "" || (direction != "BUY" && direction != "SELL") || sl <= 0 || tp <= 0)
   {
      ReportResult(id, "rejected", "Invalid symbol, direction or SL/TP");
      lastProcessedId = id;
      return;
   }
   long issuedAt = (long)StringToInteger(JsonValue(signalJson, "issued_at"));
   string timeframe = JsonValue(signalJson, "timeframe");
   int maxAgeSeconds = 0;
   if(timeframe == "5min") maxAgeSeconds = 900;
   else if(timeframe == "15min") maxAgeSeconds = 2100;
   else if(timeframe == "1h") maxAgeSeconds = 7200;
   long signalAge = (long)TimeGMT() - issuedAt;
   if(issuedAt <= 0 || maxAgeSeconds <= 0 || signalAge < -60 || signalAge > maxAgeSeconds)
   {
      ReportResult(id, "rejected", "Stale or invalid signal timestamp; no order sent");
      lastProcessedId = id;
      Print("Nora safety block: stale/invalid signal ", id, " age=", signalAge);
      return;
   }
   if(!EnableTrading)
   {
      Print("Nora DRY RUN: ", id, " ", symbol, " ", direction, " SL=", sl, " TP=", tp);
      ReportResult(id, "dry_run", "EA connected; EnableTrading=false; no order sent");
      lastProcessedId = id;
      return;
   }
   // Hard safety gate: this EA is demo-only even if EnableTrading is switched on.
   if((ENUM_ACCOUNT_TRADE_MODE)AccountInfoInteger(ACCOUNT_TRADE_MODE) != ACCOUNT_TRADE_MODE_DEMO)
   {
      ReportResult(id, "rejected", "Trading blocked: demo account required");
      lastProcessedId = id;
      Print("Nora safety block: trading is permitted on demo accounts only.");
      return;
   }
   int openCount = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket > 0 && PositionGetInteger(POSITION_MAGIC) == (long)MagicNumber) openCount++;
   }
   if(openCount >= MaxOpenPositions)
   {
      ReportResult(id, "rejected", "MaxOpenPositions reached");
      lastProcessedId = id;
      return;
   }
   MqlTick tick;
   if(!SymbolInfoTick(symbol, tick)) { ReportResult(id, "failed", "No market tick"); return; }
   ENUM_ORDER_TYPE orderType = (direction == "BUY") ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
   double price = (direction == "BUY") ? tick.ask : tick.bid;
   int digits = (int)SymbolInfoInteger(symbol, SYMBOL_DIGITS);
   sl = NormalizeDouble(sl, digits);
   tp = NormalizeDouble(tp, digits);
   if((direction == "BUY" && !(sl < price && tp > price)) ||
      (direction == "SELL" && !(tp < price && sl > price)))
   {
      ReportResult(id, "rejected", "Price moved beyond signal SL/TP geometry");
      lastProcessedId = id;
      return;
   }
   double volume = CalculateVolume(symbol, orderType, price, sl);
   if(volume <= 0.0) { ReportResult(id, "rejected", "Calculated volume below broker minimum or invalid"); lastProcessedId = id; return; }
   trade.SetExpertMagicNumber(MagicNumber);
   trade.SetDeviationInPoints(SlippagePoints);
   trade.SetTypeFillingBySymbol(symbol);
   string comment = StringSubstr(id, 0, 30);
   bool ok = (direction == "BUY") ? trade.Buy(volume, symbol, 0.0, sl, tp, comment)
                                  : trade.Sell(volume, symbol, 0.0, sl, tp, comment);
   uint retcode = trade.ResultRetcode();
   if(ok && (retcode == TRADE_RETCODE_DONE || retcode == TRADE_RETCODE_DONE_PARTIAL))
   {
      lastProcessedId = id;
      ReportResult(id, "executed", "Trade completed; retcode=" + IntegerToString((int)retcode));
   }
   else if(ok && retcode == TRADE_RETCODE_PLACED)
   {
      lastProcessedId = id;
      ReportResult(id, "placed", "Broker accepted order placement; fill not yet confirmed");
   }
   else
   {
      lastProcessedId = id;
      ReportResult(id, "failed", "Trade not confirmed; retcode=" + IntegerToString((int)retcode));
   }
}

void ReportResult(string id, string status, string details)
{
   string url = BridgeBaseUrl + "/result";
   string body = "{\"id\":\"" + id + "\",\"status\":\"" + status + "\",\"details\":\"" + details + "\"}";
   char post[], result[];
   StringToCharArray(body, post, 0, WHOLE_ARRAY, CP_UTF8);
   if(ArraySize(post) > 0) ArrayResize(post, ArraySize(post) - 1); // omit terminating NUL from JSON body
   string headers = "Content-Type: application/json\r\nAuthorization: Bearer " + BridgeToken + "\r\n";
   string responseHeaders;
   WebRequest("POST", url, headers, 5000, post, result, responseHeaders);
}

int OnInit()
{
   if(PollSeconds < 2) return INIT_PARAMETERS_INCORRECT;
   trade.SetExpertMagicNumber(MagicNumber);
   EventSetTimer(PollSeconds);
   Print("Nora MT5 Bridge initialized. EnableTrading=", EnableTrading, ". Add bridge domain to MT5 WebRequest allowlist.");
   return INIT_SUCCEEDED;
}
void OnDeinit(const int reason) { EventKillTimer(); }
void OnTimer() { PollBridge(); }
