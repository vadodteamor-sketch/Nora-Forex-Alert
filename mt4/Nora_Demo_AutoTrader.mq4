#property strict
#property version   "1.01"
#property description "Nora demo-only MT4 execution bridge. Refuses all non-demo accounts."

input string InpBridgeURL = "https://nora-mt5-bridge.onrender.com";
input string InpBridgeToken = ""; // Set locally in EA inputs; never commit a token.
input string InpEURUSDSymbol = "EURUSD";
input string InpBTCUSDSymbol = "BTCUSD";
input double InpRiskPercent = 0.25;
input double InpMaxLot = 0.10;
input int    InpMaxOpenPositions = 15;
input int    InpMaxEURUSDPositions = 10;
input int    InpMaxBTCUSDPositions = 5;
input double InpDailyLossLimitPercent = 1.0;
input double InpMaxEntryDeviationPercent = 0.20;
input int    InpPollSeconds = 10;
input int    InpMagic = 26121702;
input int    InpSlippagePoints = 20;

datetime g_lastPoll = 0;
string g_processedPrefix = "NORA4_DONE_";
string g_dailyKey = "";

string JsonString(const string json, const string key)
{
   string needle = "\"" + key + "\":";
   int p = StringFind(json, needle);
   if(p < 0) return "";
   p += StringLen(needle);
   while(p < StringLen(json) && StringGetCharacter(json,p)==' ') p++;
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
      int c = StringGetCharacter(json,e);
      if((c>='0' && c<='9') || c=='-' || c=='.') e++;
      else break;
   }
   if(e==p) return 0.0;
   return StrToDouble(StringSubstr(json,p,e-p));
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
   string resultHeaders;
   string headers="Authorization: Bearer "+InpBridgeToken+"\r\nContent-Type: application/json\r\n";
   ResetLastError();
   int code=WebRequest(method,InpBridgeURL+path,headers,12000,data,result,resultHeaders);
   if(code==-1)
   {
      Print("Nora MT4 WebRequest error: ",GetLastError(),
            ". Add the bridge URL to MT4 allowed WebRequest URLs.");
      return false;
   }
   response=CharArrayToString(result,0,-1,CP_UTF8);
   if(code<200 || code>=300)
   {
      Print("Nora MT4 HTTP status ",code,": ",response);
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

int CountNoraOrders()
{
   int count=0;
   for(int i=OrdersTotal()-1;i>=0;i--)
   {
      if(!OrderSelect(i,SELECT_BY_POS,MODE_TRADES)) continue;
      if(OrderMagicNumber()==InpMagic &&
         (OrderType()==OP_BUY || OrderType()==OP_SELL)) count++;
   }
   return count;
}

int CountNoraSymbolOrders(const string symbol)
{
   int count=0;
   for(int i=OrdersTotal()-1;i>=0;i--)
   {
      if(!OrderSelect(i,SELECT_BY_POS,MODE_TRADES)) continue;
      if(OrderMagicNumber()!=InpMagic || OrderSymbol()!=symbol) continue;
      if(OrderType()==OP_BUY || OrderType()==OP_SELL) count++;
   }
   return count;
}

bool DailyRiskAllowed()
{
   if(!GlobalVariableCheck(g_dailyKey))
      GlobalVariableSet(g_dailyKey,AccountBalance());
   double startBalance=GlobalVariableGet(g_dailyKey);
   if(startBalance<=0) return false;
   double floorValue=startBalance*(1.0-InpDailyLossLimitPercent/100.0);
   if(AccountEquity()<=floorValue)
   {
      Print("Nora MT4 daily loss limit reached. No new trades today.");
      return false;
   }
   return true;
}

int LotDigits(const double step)
{
   if(step>=1.0) return 0;
   if(step>=0.1) return 1;
   if(step>=0.01) return 2;
   if(step>=0.001) return 3;
   return 4;
}

bool CalculateRiskLots(const string symbol,const bool isBuy,const double entry,
                       const double sl,double &lots)
{
   double riskMoney=AccountEquity()*InpRiskPercent/100.0;
   double tickValue=MarketInfo(symbol,MODE_TICKVALUE);
   double point=MarketInfo(symbol,MODE_POINT);
   double tickSizePoints=MarketInfo(symbol,MODE_TICKSIZE);
   double tickSize=tickSizePoints*point;
   if(riskMoney<=0 || tickValue<=0 || tickSize<=0) return false;

   double lossPerLot=MathAbs(entry-sl)/tickSize*tickValue;
   if(lossPerLot<=0) return false;
   double rawLots=riskMoney/lossPerLot;

   double step=MarketInfo(symbol,MODE_LOTSTEP);
   double minLot=MarketInfo(symbol,MODE_MINLOT);
   double maxLot=MathMin(MarketInfo(symbol,MODE_MAXLOT),InpMaxLot);
   if(step<=0 || minLot<=0 || maxLot<minLot) return false;

   rawLots=MathFloor(rawLots/step)*step;
   rawLots=MathMin(rawLots,maxLot);
   if(rawLots<minLot)
   {
      Print("Nora risk size below broker minimum; trade skipped, not rounded up.");
      return false;
   }
   lots=NormalizeDouble(rawLots,LotDigits(step));
   return lots>=minLot && lots<=maxLot;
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
   string sourceSymbol=JsonString(json,"symbol");
   string direction=JsonString(json,"direction");
   string timeframe=JsonString(json,"timeframe");
   double entry=JsonNumber(json,"entry");
   double sl=JsonNumber(json,"stop_loss");
   double tp=JsonNumber(json,"take_profit");
   double issued=JsonNumber(json,"issued_at");

   if(id=="" || sourceSymbol=="" || entry<=0 || sl<=0 || tp<=0 || issued<=0) return;
   if((sourceSymbol=="EUR/USD" && timeframe!="15min") ||
      (sourceSymbol=="BTC/USD" && timeframe!="15min" && timeframe!="1h") ||
      (sourceSymbol!="EUR/USD" && sourceSymbol!="BTC/USD"))
   {
      SendResult(id,"rejected","unsupported_market_timeframe_pair");
      return;
   }

   string key=g_processedPrefix+IntegerToString(AccountNumber())+"_"+id;
   if(GlobalVariableCheck(key))
   {
      SendResult(id,"rejected","duplicate_signal_already_processed");
      return;
   }
   GlobalVariableSet(key,(double)TimeCurrent());

   int maxAge=(timeframe=="15min")?2100:7200;
   if((double)TimeGMT()-issued>maxAge || issued>(double)TimeGMT()+60)
   {
      SendResult(id,"rejected","stale_or_unsupported_signal");
      return;
   }

   string symbol=MapSymbol(sourceSymbol);
   if(symbol=="")
   {
      SendResult(id,"rejected","unsupported_market");
      return;
   }
   if(MarketInfo(symbol,MODE_BID)<=0 || !SymbolSelect(symbol,true))
   {
      SendResult(id,"rejected","broker_symbol_not_available: "+symbol);
      return;
   }
   if(!DailyRiskAllowed())
   {
      SendResult(id,"rejected","daily_loss_limit");
      return;
   }
   int symbolLimit=(sourceSymbol=="EUR/USD")?InpMaxEURUSDPositions:InpMaxBTCUSDPositions;
   if(CountNoraSymbolOrders(symbol)>=symbolLimit)
   {
      SendResult(id,"rejected","max_open_positions_for_symbol_reached");
      return;
   }
   if(CountNoraOrders()>=InpMaxOpenPositions)
   {
      SendResult(id,"rejected","max_open_positions_reached");
      return;
   }

   bool isBuy=(direction=="BUY");
   if(!isBuy && direction!="SELL")
   {
      SendResult(id,"rejected","invalid_direction");
      return;
   }

   RefreshRates();
   double point=MarketInfo(symbol,MODE_POINT);
   int digits=(int)MarketInfo(symbol,MODE_DIGITS);
   double bid=MarketInfo(symbol,MODE_BID);
   double ask=MarketInfo(symbol,MODE_ASK);
   double price=isBuy?ask:bid;
   if(point<=0 || price<=0)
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
   if((isBuy && !(sl<price && tp>price)) ||
      (!isBuy && !(tp<price && sl>price)))
   {
      SendResult(id,"rejected","stop_loss_take_profit_wrong_side");
      return;
   }

   double stopLevel=MarketInfo(symbol,MODE_STOPLEVEL)*point;
   if(stopLevel>0 && (MathAbs(price-sl)<stopLevel || MathAbs(tp-price)<stopLevel))
   {
      SendResult(id,"rejected","stop_levels_invalid_for_broker");
      return;
   }

   double lots=0;
   if(!CalculateRiskLots(symbol,isBuy,price,sl,lots))
   {
      SendResult(id,"rejected","risk_volume_calculation_failed_or_below_minimum");
      return;
   }

   int orderType=isBuy?OP_BUY:OP_SELL;
   color arrowColor=isBuy?clrDodgerBlue:clrTomato;
   int ticket=OrderSend(symbol,orderType,lots,NormalizeDouble(price,digits),
                        InpSlippagePoints,NormalizeDouble(sl,digits),
                        NormalizeDouble(tp,digits),"Nora "+id,InpMagic,0,arrowColor);
   if(ticket>0)
   {
      SendResult(id,"placed","symbol="+symbol+" lots="+DoubleToString(lots,LotDigits(MarketInfo(symbol,MODE_LOTSTEP)))+" ticket="+IntegerToString(ticket));
      Print("Nora MT4 demo order placed: ",id," ",symbol," lots=",lots);
   }
   else
   {
      int err=GetLastError();
      SendResult(id,"rejected","broker_error="+IntegerToString(err));
      Print("Nora MT4 order rejected: ",id," error=",err);
   }
}

int OnInit()
{
   if(InpBridgeToken=="")
   {
      Print("Set InpBridgeToken in EA inputs. Never place the token in source code.");
      return(INIT_PARAMETERS_INCORRECT);
   }
   if(AccountInfoInteger(ACCOUNT_TRADE_MODE)!=ACCOUNT_TRADE_MODE_DEMO)
   {
      Alert("Nora safety lock: DEMO accounts only. Initialization refused.");
      return(INIT_FAILED);
   }
   if(InpRiskPercent<=0 || InpRiskPercent>1.0 || InpMaxLot<=0 ||
      InpMaxOpenPositions<15 || InpMaxOpenPositions>15 ||
      InpMaxEURUSDPositions!=10 || InpMaxBTCUSDPositions!=5 ||
      InpDailyLossLimitPercent<=0 || InpDailyLossLimitPercent>3.0)
   {
      Print("Unsafe settings. Risk <=1% per trade and daily loss cap <=3%.");
      return(INIT_PARAMETERS_INCORRECT);
   }

   datetime now=TimeCurrent();
   g_dailyKey="NORA4_DAILY_"+IntegerToString(AccountNumber())+"_"+
              TimeToString(now,TIME_DATE);
   StringReplace(g_dailyKey,".","");
   StringReplace(g_dailyKey," ","");
   EventSetTimer(MathMax(5,InpPollSeconds));
   Print("Nora MT4 demo-only EA initialized. Risk/trade=",InpRiskPercent,
         "% daily limit=",InpDailyLossLimitPercent,"%");
   return(INIT_SUCCEEDED);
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
   if(TimeCurrent()-g_lastPoll<MathMax(5,InpPollSeconds)) return;
   g_lastPoll=TimeCurrent();

   string response;
   if(!HttpRequest("GET","/next","",response)) return;
   if(StringFind(response,"\"signal\":null")>=0 ||
      StringFind(response,"\"signal\": null")>=0) return;
   if(StringFind(response,"\"signal\":")<0) return;
   ProcessSignal(response);
}
