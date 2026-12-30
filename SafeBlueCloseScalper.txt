//+------------------------------------------------------------------+
//| SafeBlueCloseScalper.mq5 — v1.0 (DEMO-ONLY SAFE BASKET SCALPER)  |
//|                                                                  |
//| YEH BOT KYA KARTA HAI (PLAIN-LANGUAGE GUIDE):                    |
//| 1. Strategy: Fast M5/M1 EMA momentum scalper (optional EMA100    |
//|    trend filter) — blind random trades nahi kholta.              |
//| 2. Orders (1 se 4 tak): MaxOpenOrders input se 1, 2, 3 ya 4      |
//|    orders tak khol sakta hai (default: 3), fixed micro lot       |
//|    (0.01) par — koi dangerous Martingale lot-doubling nahi hai.  |
//| 3. BLUE CLOSE (Instant): Har tick par HAR open order ka NET      |
//|    profit (profit + commission + swap) check karta hai. Jaise hi |
//|    koi order +$1.00 (TargetOrderProfitUSD) BLUE hota hai, SIRF   |
//|    usi order ko turant close kar deta hai.                       |
//| 4. RED HOLD (Wait + Safety Cap): Jo orders abhi RED (loss) hain  |
//|    unko blue hone ka wait karta hai — LEKIN account zero hone    |
//|    se bachane ke liye mandatory safety caps hain:                |
//|      - MaxOrderLossUSD (per order hard stop, default -$5.00)     |
//|      - MaxTotalFloatingLossUSD (all open trades cap, -$15.00)    |
//|      - MaxDailyLossUSD (din ka total loss limit, -$20.00)        |
//|      - MaxHoldMinutes (default 240 min = 4 ghante max wait)      |
//| 5. Safety Lock: AllowLiveTrading = false (Real account par       |
//|    attach karo to auto-block). Hamesha pehle Strategy Tester aur |
//|    Demo account par test karo.                                   |
//+------------------------------------------------------------------+
#property copyright "Orangzeb MT5 Lab — Educational Demo EA"
#property version   "1.00"
#include <Trade\Trade.mqh>

//--- Safety & Mode Locks ---
input bool            AllowLiveTrading        = false;       // Real account block (Demo-only)
input ulong           MagicNumber             = 20264201;    // Unique ID for this bot
input ENUM_TIMEFRAMES SignalTF                = PERIOD_M5;   // Fast chart timeframe (M1 / M5)

//--- Blue Close & 1-to-4 Order Settings ---
input int             MaxOpenOrders           = 3;           // Allowed range: 1 to 4 orders max
input double          FixedLot                = 0.01;        // Safe micro lot (no Martingale!)
input double          TargetOrderProfitUSD    = 1.00;        // Close BLUE order at this net $ profit
input int             MinSecondsBetweenOrders = 15;          // Cooldown between new orders
input double          MinStepATRMult          = 0.40;        // Min price spacing before next order

//--- Red Order Safety Caps (Prevent $0 Account Blowup!) ---
input double          MaxOrderLossUSD         = 5.00;        // Hard per-order loss cap ($)
input double          MaxTotalFloatingLossUSD = 15.00;       // Hard total red floating cap ($)
input double          MaxDailyLossUSD         = 20.00;       // Daily realized + floating kill-switch ($)
input int             MaxHoldMinutes          = 240;         // Max wait time for red order (0=disable)

//--- Entry Filters ---
input int             FastEMA_Period          = 8;           // Fast momentum EMA
input int             SlowEMA_Period          = 21;          // Slow momentum EMA
input int             TrendEMA_Period         = 100;         // Higher trend filter EMA
input bool            UseTrendFilter          = true;        // Only trade in EMA100 direction
input bool            UseSessionFilter        = true;        // Active London/NY hours only (GMT)
input int             SessionStartHourGMT     = 7;
input int             SessionEndHourGMT       = 20;
input int             MaxSpreadPoints         = 35;          // Skip entries when spread spikes

CTrade   trade;
int      hFast = INVALID_HANDLE, hSlow = INVALID_HANDLE, hTrend = INVALID_HANDLE, hAtr = INVALID_HANDLE;
datetime lastOrderTime = 0;

//+------------------------------------------------------------------+
int OnInit()
{
   if(!AllowLiveTrading && AccountInfoInteger(ACCOUNT_TRADE_MODE) == ACCOUNT_TRADE_MODE_REAL)
   {
      Alert("SafeBlueCloseScalper: Demo-only lock active! Test in Strategy Tester & Demo first.");
      return INIT_FAILED;
   }
   int cappedOrders = MathMax(1, MathMin(4, MaxOpenOrders));
   if(cappedOrders != MaxOpenOrders)
      Print("Note: MaxOpenOrders clamped safely to 1..4 -> ", cappedOrders);

   trade.SetExpertMagicNumber(MagicNumber);
   trade.SetDeviationInPoints(20);
   hFast  = iMA(_Symbol, SignalTF, FastEMA_Period, 0, MODE_EMA, PRICE_CLOSE);
   hSlow  = iMA(_Symbol, SignalTF, SlowEMA_Period, 0, MODE_EMA, PRICE_CLOSE);
   hTrend = iMA(_Symbol, SignalTF, TrendEMA_Period, 0, MODE_EMA, PRICE_CLOSE);
   hAtr   = iATR(_Symbol, SignalTF, 14);
   if(hFast == INVALID_HANDLE || hSlow == INVALID_HANDLE || hTrend == INVALID_HANDLE || hAtr == INVALID_HANDLE)
      return INIT_FAILED;
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   if(hFast  != INVALID_HANDLE) IndicatorRelease(hFast);
   if(hSlow  != INVALID_HANDLE) IndicatorRelease(hSlow);
   if(hTrend != INVALID_HANDLE) IndicatorRelease(hTrend);
   if(hAtr   != INVALID_HANDLE) IndicatorRelease(hAtr);
}

//+------------------------------------------------------------------+
double CalcTodayRealizedPnL()
{
   MqlDateTime dt;
   TimeToStruct(TimeCurrent(), dt);
   dt.hour = 0; dt.min = 0; dt.sec = 0;
   datetime dayStart = StructToTime(dt);

   double pnl = 0.0;
   if(!HistorySelect(dayStart, TimeCurrent())) return 0.0;
   int total = HistoryDealsTotal();
   for(int i = 0; i < total; i++)
   {
      ulong d = HistoryDealGetTicket(i);
      if(d == 0) continue;
      if((ulong)HistoryDealGetInteger(d, DEAL_MAGIC) != MagicNumber) continue;
      if(HistoryDealGetString(d, DEAL_SYMBOL) != _Symbol) continue;
      pnl += HistoryDealGetDouble(d, DEAL_PROFIT)
           + HistoryDealGetDouble(d, DEAL_COMMISSION)
           + HistoryDealGetDouble(d, DEAL_SWAP);
   }
   return pnl;
}

//+------------------------------------------------------------------+
double CalcOpenNetProfit(int &openCount, double &lastEntryPrice, long &lastType)
{
   openCount = 0;
   lastEntryPrice = 0.0;
   lastType = -1;
   datetime latestTime = 0;
   double totalNet = 0.0;

   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong t = PositionGetTicket(i);
      if(t == 0) continue;
      if(PositionGetString(POSITION_SYMBOL) != _Symbol) continue;
      if((ulong)PositionGetInteger(POSITION_MAGIC) != MagicNumber) continue;

      openCount++;
      double net = PositionGetDouble(POSITION_PROFIT)
                 + PositionGetDouble(POSITION_SWAP)
                 + PositionGetDouble(POSITION_COMMISSION);
      totalNet += net;

      datetime pt = (datetime)PositionGetInteger(POSITION_TIME);
      if(pt >= latestTime)
      {
         latestTime     = pt;
         lastEntryPrice = PositionGetDouble(POSITION_PRICE_OPEN);
         lastType       = PositionGetInteger(POSITION_TYPE);
      }
   }
   return totalNet;
}

//+------------------------------------------------------------------+
void CloseAllBotPositions(const string reason)
{
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong t = PositionGetTicket(i);
      if(t == 0) continue;
      if(PositionGetString(POSITION_SYMBOL) != _Symbol) continue;
      if((ulong)PositionGetInteger(POSITION_MAGIC) != MagicNumber) continue;
      Print("Closing #", t, " | Reason: ", reason);
      trade.PositionClose(t);
   }
}

//+------------------------------------------------------------------+
//| Close ONLY BLUE orders immediately; hold RED up to safety caps   |
//+------------------------------------------------------------------+
void ManageBlueAndRedOrders()
{
   datetime now = TimeCurrent();
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong t = PositionGetTicket(i);
      if(t == 0) continue;
      if(PositionGetString(POSITION_SYMBOL) != _Symbol) continue;
      if((ulong)PositionGetInteger(POSITION_MAGIC) != MagicNumber) continue;

      double net = PositionGetDouble(POSITION_PROFIT)
                 + PositionGetDouble(POSITION_SWAP)
                 + PositionGetDouble(POSITION_COMMISSION);
      datetime opened = (datetime)PositionGetInteger(POSITION_TIME);
      int heldMin = (int)((now - opened) / 60);

      // 1) BLUE CLOSE: instantly bank any single order hitting +$TargetOrderProfitUSD
      if(net >= TargetOrderProfitUSD)
      {
         Print("BLUE CLOSE #", t, " net=$", DoubleToString(net, 2));
         trade.PositionClose(t);
         continue;
      }

      // 2) RED SAFETY CAP: stop catastrophic floating loss on any single stuck order
      if(MaxOrderLossUSD > 0.0 && net <= -MaxOrderLossUSD)
      {
         Print("SAFETY SL CLOSE #", t, " net=$", DoubleToString(net, 2));
         trade.PositionClose(t);
         continue;
      }

      // 3) TIME CAP: prevent holding stale red trades forever
      if(MaxHoldMinutes > 0 && heldMin >= MaxHoldMinutes)
      {
         Print("MAX HOLD CLOSE #", t, " held=", heldMin, "m net=$", DoubleToString(net, 2));
         trade.PositionClose(t);
      }
   }
}

//+------------------------------------------------------------------+
double SafeLot()
{
   double mn = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   double mx = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX);
   double st = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   double lot = MathMax(mn, MathMin(mx, FixedLot));
   if(st > 0) lot = MathFloor(lot / st) * st;
   return NormalizeDouble(lot, 2);
}

//+------------------------------------------------------------------+
void OnTick()
{
   if(!AllowLiveTrading && AccountInfoInteger(ACCOUNT_TRADE_MODE) == ACCOUNT_TRADE_MODE_REAL)
      return;

   // Step 1: ALWAYS manage blue closes & red safety caps on every single tick!
   ManageBlueAndRedOrders();

   int openCount = 0;
   double lastEntry = 0.0;
   long lastType = -1;
   double openNet = CalcOpenNetProfit(openCount, lastEntry, lastType);
   double dayRealized = CalcTodayRealizedPnL();

   // Step 2: Daily loss kill-switch (actually enforced!)
   if(MaxDailyLossUSD > 0.0 && (dayRealized + openNet) <= -MaxDailyLossUSD)
   {
      if(openCount > 0) CloseAllBotPositions("DailyLossKillSwitch");
      return;
   }

   // Step 3: Total floating red cap across all 1..4 open orders
   if(MaxTotalFloatingLossUSD > 0.0 && openNet <= -MaxTotalFloatingLossUSD)
   {
      CloseAllBotPositions("TotalFloatingLossCap");
      return;
   }

   // Step 4: Enforce 1..4 max open orders + spread + session + cooldown
   int maxAllowed = MathMax(1, MathMin(4, MaxOpenOrders));
   if(openCount >= maxAllowed) return;
   if((int)SymbolInfoInteger(_Symbol, SYMBOL_SPREAD) > MaxSpreadPoints) return;
   if((TimeCurrent() - lastOrderTime) < MinSecondsBetweenOrders) return;

   if(UseSessionFilter)
   {
      MqlDateTime dt;
      TimeToStruct(TimeGMT(), dt);
      if(dt.hour < SessionStartHourGMT || dt.hour > SessionEndHourGMT) return;
   }

   // Step 5: Fast closed-bar momentum signal (no look-ahead)
   double f[2], s[2], e100[1], atr[1];
   if(CopyBuffer(hFast, 0, 1, 2, f) < 2) return;
   if(CopyBuffer(hSlow, 0, 1, 2, s) < 2) return;
   if(CopyBuffer(hAtr,  0, 1, 1, atr) < 1 || atr[0] <= 0) return;

   bool bull = (f[1] > s[1]);
   bool bear = (f[1] < s[1]);
   if(UseTrendFilter && CopyBuffer(hTrend, 0, 1, 1, e100) == 1)
   {
      double c1 = iClose(_Symbol, SignalTF, 1);
      if(c1 < e100[0]) bull = false;
      if(c1 > e100[0]) bear = false;
   }
   if(!bull && !bear) return;

   // Prevent stacking at the exact same tick price
   double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   double curPx = bull ? ask : bid;
   if(openCount > 0 && lastEntry > 0.0 && MathAbs(curPx - lastEntry) < MinStepATRMult * atr[0])
      return;

   double lot = SafeLot();
   if(bull)
   {
      if(trade.Buy(lot, _Symbol, ask, 0.0, 0.0, "BlueCloseBuy"))
         lastOrderTime = TimeCurrent();
   }
   else if(bear)
   {
      if(trade.Sell(lot, _Symbol, bid, 0.0, 0.0, "BlueCloseSell"))
         lastOrderTime = TimeCurrent();
   }
}
//+------------------------------------------------------------------+
