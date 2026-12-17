#property strict
#property version   "1.00"
#property description "Nora demo-only MT5 execution bridge. Refuses all non-demo accounts."

#include <Trade/Trade.mqh>

input string InpBridgeURL = "https://nora-mt5-bridge.onrender.com";
input string InpBridgeToken = ""; // Set locally in EA inputs; never commit a token.
input string InpEURUSDSymbol = "EURUSD";
input string InpBTCUSDSymbol = "BTCUSD";
input double InpRiskPercent = 0.25;       // Equity risk per trade.
input double InpMaxLot = 0.10;              // Hard broker-independent volume cap.
input int    InpMaxOpenPositions = 2;        // Across Nora magic number.
input double InpDailyLossLimitPercent = 1.0;
input double InpMaxEntryDeviationPercent = 0.20;
input int    InpPollSeconds = 10;
input long   InpMagic = 26121701;
input int    InpSlippagePoints = 20;

CTrade trade;
datetime last_poll = 0;
string processed_key_prefix = "NORA_DONE_";
string daily_key = "";

string JsonString(const string json, const string key)
{
   string needle = "\"" + key + "\":";
   int p = StringFind(json, needle);
   if(p < 0) return "";
   p += StringLen(needle);
   while(p < StringLen(json) && (StringGetCharacter(json,p)==' ')) p++;
   if(p >= StringLen(json) || StringGetCharacter(json,p)!='"') return "";
   p++;
   int e = StringFind(json, "\"", p);
   if(e < 0) return "";
   return StringSubstr(json,p,e-p);
}

double JsonNumber(const string json, const string key)
{
   string needle = "\"" + key + "\":";
   int p = StringFind(json, needle);
   if(p < 0) return 0.0;
   p += StringLen(needle);
   while(p < StringLen(json) && StringGetCharacter(json,p)==' ') p++;
   int e = p;
   while(e < StringLen(json))
   {
      ushort c = StringGetCharacter(json,e);
      if((c>='0' && c<='9') || c=='-' || c=='.') e++;
      else break;
   }
   if(e==p) return 0.0;
   return StringToDouble(StringSubstr(json,p,e-p));
}

bool HttpRequest(const string method,const string path,const string body,string &response)
{
   char data[];
   if(body!="")
   {
      int n=StringToCharArray(body,data,0,WHOLE_ARRAY,CP_UTF8);
      if(n>0) ArrayResize(data,n-1);
   }
   else ArrayResize(data,0);

   char result[];
   string result_headers;
   string headers="Authorization: Bearer "+InpBridgeToken+"\r\nContent-Type: application/json\r\n";
   ResetLastError();
   int code=WebRequest(method,InpBridgeURL+path,headers,12000,data,result,result_headers);
   if(code==-1)
   {
      Print("Nora HTTP error: ",GetLastError(),". Add the bridge URL to MT5 allowed WebRequest URLs.");
      return false;
   }
   response=CharArrayToString(result,0,-1,CP_UTF8);
   if(code<200 || code>=300)
   {
      Print("Nora HTTP status ",code,": ",response);
      return false;
   }
   return true;
}

string MapSymbol(const string source)
{
   if(source=="EUR/USD") return InpEURUSDSymbol;
   if(source=="BTC/USD") return InpBTCUSDSymbol;
   return "";
}

bool DailyRiskAllowed()
{
   if(!GlobalVariableCheck(daily_key))
      GlobalVariableSet(daily_key,AccountInfoDouble(ACCOUNT_BALANCE));
   double start_balance=GlobalVariableGet(daily_key);
   if(start_balance<=0) return false;
   double equity=AccountInfoDouble(ACCOUNT_EQUITY);
   double floor_value=start_balance*(1.0-InpDailyLossLimitPercent/100.0);
   if(equity<=floor_value)
   {
      Print("Nora daily loss limit reached. No new trades today.");
      return false;
   }
   return true;
}

double NormalizeVolume(const string symbol,double volume)
{
   double step=SymbolInfoDouble(symbol,SYMBOL_VOLUME_STEP);
   double minv=SymbolInfoDouble(symbol,SYMBOL_VOLUME_MIN);
   double maxv=MathMin(SymbolInfoDouble(symbol,SYMBOL_VOLUME_MAX),InpMaxLot);
   if(step<=0 || minv<=0 || maxv<minv) return 0.0;
   volume=MathFloor(volume/step)*step;
   volume=MathMax(minv,MathMin(maxv,volume));
   int digits=2;
   if(step<0.01) digits=3;
   if(step<0.001) digits=4;
   return NormalizeDouble(volume,digits);
}

bool CalculateRiskVolume(const string symbol,const bool is_buy,const double sl,double &volume)
{
   double equity=AccountInfoDouble(ACCOUNT_EQUITY);
   double risk_money=equity*InpRiskPercent/100.0;
   double price=is_buy?SymbolInfoDouble(symbol,SYMBOL_ASK):SymbolInfoDouble(symbol,SYMBOL_BID);
   if(price<=0 || risk_money<=0) return false;

   double one_lot_profit=0.0;
   ENUM_ORDER_TYPE type=is_buy?ORDER_TYPE_BUY:ORDER_TYPE_SELL;
   if(!OrderCalcProfit(type,symbol,1.0,price,sl,one_lot_profit)) return false;
   double one_lot_loss=MathAbs(one_lot_profit);
   if(one_lot_loss<=0) return false;
   double raw=risk_money/one_lot_loss;

   double step=SymbolInfoDouble(symbol,SYMBOL_VOLUME_STEP);
   double minv=SymbolInfoDouble(symbol,SYMBOL_VOLUME_MIN);
   if(step<=0 || minv<=0) return false;
   raw=MathFloor(raw/step)*step;
   raw=MathMin(raw,MathMin(SymbolInfoDouble(symbol,SYMBOL_VOLUME_MAX),InpMaxLot));
   if(raw<minv)
   {
      Print("Nora risk size is below broker minimum; trade skipped rather than increasing risk.");
      return false;
   }
   volume=NormalizeVolume(symbol,raw);
   return volume>=minv;
}

void SendResult(const string id,const string status,const string details)
{
   string safe=details;
   StringReplace(safe,"\\","/");
   StringReplace(safe,"\"","'");
   StringReplace(safe,"\r"," ");
   StringReplace(safe,"\n"," ");
   string body="{\"id\":\""+id+"\",\"status\":\""+status+"\",\"details\":\""+safe+"\"}";
   string response;
   HttpRequest("POST","/result",body,response);
}

void ProcessSignal(const string json)
{
   string id=JsonString(json,"id");
   string source_symbol=JsonString(json,"symbol");
   string direction=JsonString(json,"direction");
   string timeframe=JsonString(json,"timeframe");
   double entry=JsonNumber(json,"entry");
   double sl=JsonNumber(json,"stop_loss");
   double tp=JsonNumber(json,"take_profit");
   double issued=JsonNumber(json,"issued_at");

   if(id=="" || source_symbol=="" || entry<=0 || sl<=0 || tp<=0 || issued<=0)
      return;
   if((source_symbol=="EUR/USD" && timeframe!="5min") ||
      (source_symbol=="BTC/USD" && timeframe!="15min" && timeframe!="1h") ||
      (source_symbol!="EUR/USD" && source_symbol!="BTC/USD"))
   {
      SendResult(id,"rejected","unsupported_market_timeframe_pair");
      return;
   }

   string key=processed_key_prefix+IntegerToString((long)AccountInfoInteger(ACCOUNT_LOGIN))+"_"+id;
   if(GlobalVariableCheck(key))
   {
      SendResult(id,"rejected","duplicate_signal_already_processed");
      return;
   }

   // Mark before attempting execution: retries must never create duplicate orders.
   GlobalVariableSet(key,(double)TimeCurrent());

   int max_age=0;
   if(timeframe=="5min") max_age=900;
   else if(timeframe=="15min") max_age=2100;
   else if(timeframe=="1h") max_age=7200;
   if(max_age==0 || (double)TimeGMT()-issued>max_age || issued>(double)TimeGMT()+60)
   {
      SendResult(id,"rejected","stale_or_unsupported_signal");
      return;
   }

   string symbol=MapSymbol(source_symbol);
   if(symbol=="")
   {
      SendResult(id,"rejected","unsupported_market");
      return;
   }
   if(!SymbolSelect(symbol,true))
   {
      SendResult(id,"rejected","broker_symbol_not_available: "+symbol);
      return;
   }
   if(!DailyRiskAllowed())
   {
      SendResult(id,"rejected","daily_loss_limit");
      return;
   }
   if(PositionSelect(symbol))
   {
      SendResult(id,"rejected","position_already_open_for_symbol");
      return;
   }
   int nora_positions=0;
   for(int i=PositionsTotal()-1;i>=0;i--)
   {
      ulong ticket=PositionGetTicket(i);
      if(ticket>0 && PositionGetInteger(POSITION_MAGIC)==InpMagic)
         nora_positions++;
   }
   if(nora_positions>=InpMaxOpenPositions)
   {
      SendResult(id,"rejected","max_open_positions_reached");
      return;
   }

   bool is_buy=(direction=="BUY");
   if(!is_buy && direction!="SELL")
   {
      SendResult(id,"rejected","invalid_direction");
      return;
   }

   double bid=SymbolInfoDouble(symbol,SYMBOL_BID);
   double ask=SymbolInfoDouble(symbol,SYMBOL_ASK);
   double price=is_buy?ask:bid;
   if(price<=0)
   {
      SendResult(id,"rejected","no_market_quote");
      return;
   }
   double deviation=MathAbs(price-entry)/price*100.0;
   if(deviation>InpMaxEntryDeviationPercent)
   {
      SendResult(id,"rejected","entry_price_moved_too_far");
      return;
   }

   int stops=(int)SymbolInfoInteger(symbol,SYMBOL_TRADE_STOPS_LEVEL);
   double point=SymbolInfoDouble(symbol,SYMBOL_POINT);
   if(point<=0 || (stops>0 && (MathAbs(price-sl)<stops*point || MathAbs(tp-price)<stops*point)))
   {
      SendResult(id,"rejected","stop_levels_invalid_for_broker");
      return;
   }
   if((is_buy && !(sl<price && tp>price)) || (!is_buy && !(tp<price && sl>price)))
   {
      SendResult(id,"rejected","stop_loss_take_profit_wrong_side");
      return;
   }

   double volume=0.0;
   if(!CalculateRiskVolume(symbol,is_buy,sl,volume))
   {
      SendResult(id,"rejected","risk_volume_calculation_failed_or_below_minimum");
      return;
   }

   trade.SetExpertMagicNumber(InpMagic);
   trade.SetDeviationInPoints(InpSlippagePoints);
   trade.SetTypeFillingBySymbol(symbol);

   bool sent=false;
   if(is_buy) sent=trade.Buy(volume,symbol,0.0,sl,tp,"Nora "+id);
   else       sent=trade.Sell(volume,symbol,0.0,sl,tp,"Nora "+id);

   uint rc=trade.ResultRetcode();
   if(sent && (rc==TRADE_RETCODE_DONE || rc==TRADE_RETCODE_PLACED || rc==TRADE_RETCODE_DONE_PARTIAL))
   {
      SendResult(id,"placed","symbol="+symbol+" volume="+DoubleToString(volume,4)+" retcode="+IntegerToString((int)rc));
      Print("Nora demo order placed: ",id," ",symbol," volume=",volume);
   }
   else
   {
      SendResult(id,"rejected","broker_retcode="+IntegerToString((int)rc)+" "+trade.ResultRetcodeDescription());
      Print("Nora order rejected: ",id," ",trade.ResultRetcodeDescription());
   }
}

int OnInit()
{
   if(InpBridgeToken=="")
   {
      Print("Set InpBridgeToken in EA inputs. Never place the token in source code.");
      return INIT_PARAMETERS_INCORRECT;
   }
   if(AccountInfoInteger(ACCOUNT_TRADE_MODE)!=ACCOUNT_TRADE_MODE_DEMO)
   {
      Alert("Nora safety lock: this EA runs on DEMO accounts only. Initialization refused.");
      return INIT_FAILED;
   }
   if(InpRiskPercent<=0 || InpRiskPercent>1.0 || InpMaxLot<=0 || InpMaxOpenPositions<1 || InpMaxOpenPositions>2 || InpDailyLossLimitPercent<=0 || InpDailyLossLimitPercent>3.0)
   {
      Print("Unsafe risk settings. Risk must be <=1% per trade and daily loss cap <=3%.");
      return INIT_PARAMETERS_INCORRECT;
   }
   MqlDateTime now;
   TimeToStruct(TimeCurrent(),now);
   daily_key="NORA_DAILY_START_"+IntegerToString((long)AccountInfoInteger(ACCOUNT_LOGIN))+"_"+
             IntegerToString(now.year)+IntegerToString(now.mon)+IntegerToString(now.day);
   trade.SetExpertMagicNumber(InpMagic);
   EventSetTimer(MathMax(5,InpPollSeconds));
   Print("Nora demo-only EA initialized. Risk/trade=",InpRiskPercent,"% daily limit=",InpDailyLossLimitPercent,"%");
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   EventKillTimer();
}

void OnTimer()
{
   if(AccountInfoInteger(ACCOUNT_TRADE_MODE)!=ACCOUNT_TRADE_MODE_DEMO)
   {
      Alert("Nora safety lock: account is no longer DEMO. EA stopped.");
      ExpertRemove();
      return;
   }
   if(TimeCurrent()-last_poll<MathMax(5,InpPollSeconds)) return;
   last_poll=TimeCurrent();

   string response;
   if(!HttpRequest("GET","/next","",response)) return;
   if(StringFind(response,"\"signal\":null")>=0 || StringFind(response,"\"signal\": null")>=0)
      return;
   if(StringFind(response,"\"signal\":")<0) return;
   ProcessSignal(response);
}
