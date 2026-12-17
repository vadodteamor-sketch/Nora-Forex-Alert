//+------------------------------------------------------------------+
//| Nora MT4 Connector - read-only signal receiver                   |
//| Does NOT place, modify, or close trades.                          |
//+------------------------------------------------------------------+
#property strict

input string BridgeBaseUrl = "https://nora-forex-alert.onrender.com";
input string BridgeToken   = ""; // Enter BRIDGE_API_TOKEN privately in MT4 Inputs
input int    PollSeconds   = 15;

string LastSignalId = "";

string JsonValue(string json, string key)
{
   string needle = "\"" + key + "\"";
   int p = StringFind(json, needle);
   if(p < 0) return "";
   p = StringFind(json, ":", p + StringLen(needle));
   if(p < 0) return "";
   p++;
   while(p < StringLen(json) && (StringGetCharacter(json,p)==' ' || StringGetCharacter(json,p)=='\"'))
      p++;
   int q = p;
   while(q < StringLen(json))
   {
      int c = StringGetCharacter(json,q);
      if(c==',' || c=='}' || c=='\"') break;
      q++;
   }
   return StringSubstr(json,p,q-p);
}

void OnInit()
{
   EventSetTimer(MathMax(5, PollSeconds));
   Comment("NORA MT4 CONNECTOR\nRead-only mode: no trades will be placed.");
   Print("Nora MT4 Connector started. Read-only mode.");
}

void OnDeinit(const int reason)
{
   EventKillTimer();
   Comment("");
}

void OnTimer()
{
   if(StringLen(BridgeToken) < 10)
   {
      Comment("NORA MT4 CONNECTOR\nEnter BridgeToken in EA Inputs.\nRead-only: no trades.");
      return;
   }

   string url = BridgeBaseUrl + "/mt5/next";
   string headers = "Authorization: Bearer " + BridgeToken + "\r\n";
   char postData[];
   char result[];
   string resultHeaders;
   ArrayResize(postData,0);

   ResetLastError();
   int status = WebRequest("GET", url, headers, 10000, postData, result, resultHeaders);
   if(status == -1)
   {
      int err = GetLastError();
      Comment("NORA MT4 CONNECTOR\nWebRequest failed: ", err,
              "\nAllow this URL in MT4: Tools > Options > Expert Advisors.");
      Print("Nora WebRequest failed. MT4 error=",err);
      return;
   }

   string body = CharArrayToString(result,0,-1,CP_UTF8);
   if(status != 200)
   {
      Comment("NORA MT4 CONNECTOR\nServer HTTP: ",status,
              "\nRead-only; no trades will be placed.");
      Print("Nora bridge HTTP ",status,": ",body);
      return;
   }

   int signalPos = StringFind(body,"\"signal\"");
   int nullPos = StringFind(body,"null",signalPos);
   int objectPos = StringFind(body,"{",signalPos);
   if(signalPos < 0 || (nullPos >= 0 && (objectPos < 0 || nullPos < objectPos)))
   {
      Comment("NORA MT4 CONNECTOR\nConnected. No pending signal.\nRead-only mode.");
      return;
   }

   string id = JsonValue(body,"id");
   if(id == "" || id == LastSignalId) return;

   string symbol = JsonValue(body,"symbol");
   string timeframe = JsonValue(body,"timeframe");
   string direction = JsonValue(body,"direction");
   string entry = JsonValue(body,"entry");
   string sl = JsonValue(body,"stop_loss");
   string tp = JsonValue(body,"take_profit");

   string message = "NORA SIGNAL (MT4 - READ ONLY)\n"
      + "ID: " + id + "\n"
      + symbol + " | " + timeframe + "\n"
      + direction + "\n"
      + "Entry: " + entry + "\n"
      + "SL: " + sl + "\n"
      + "TP: " + tp + "\n"
      + "No order was placed.";
   Comment(message);
   Alert(message);
   Print(message);
   LastSignalId = id;
}
