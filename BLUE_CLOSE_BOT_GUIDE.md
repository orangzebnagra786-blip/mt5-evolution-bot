# MT5 Evolution Lab v4.2 — Complete Bot Guide

Yeh guide har us bot aur strategy ki seedhi, aasaan detail batati hai jo is repository (`mt5-evolution-bot`) mein test aur generate hoti hai.

---

## 1. `SafeBlueCloseScalper.mq5` (Blue-Close / 1–4 Order Scalper)

**Yeh bot kya karta hai?**
- **Entry:** Fast `M5` / `M1` chart par `EMA 8 / 21` momentum aur optional `EMA 100` trend filter dekh kar order kholta hai (blind random clicking nahi).
- **1 se 4 Orders:** `MaxOpenOrders` setting se **1, 2, 3 ya 4** tak orders open ho sakte hain (default: `3`). Lot hamesha **fixed micro lot (`0.01`)** rehta hai — **koi dangerous Martingale lot-doubling nahi hai**.
- **Blue Close (Instant):** Har tick par har open order ka **net profit** (`profit + commission + swap`) check karta hai. Jaise hi koi order **`+$1.00`** (`TargetOrderProfitUSD`) **blue** hota hai, **sirf usi order ko turant close** kar deta hai.
- **Red Hold (Wait + Safety Cap):** Jo orders abhi **red (loss)** hain unko blue hone ka wait karta hai — **lekin account zero hone se bachane ke liye mandatory safety caps lage hain:**
  - `MaxOrderLossUSD = 5.00` — kisi ek stuck red order ka hard max loss.
  - `MaxTotalFloatingLossUSD = 15.00` — saari open red trades ka combined max loss.
  - `MaxDailyLossUSD = 20.00` — din ka total loss hit hote hi saari trades close + us din ke liye bot stop.
  - `MaxHoldMinutes = 240` — 4 ghante se zyada stuck red trade auto-close.
- **Safety Lock:** `AllowLiveTrading = false` (Real account par attach karo to auto-block).

---

## 2. `mt5_evolution_bot.py` v4.2 (11 Strategy Families)

| Family | Yeh strategy kya karti hai? |
|---|---|
| `BLUE_CLOSE_SCALPER` | 1–4 orders kholti hai, har **blue** order ko target profit (`$0.50–$1.50`) par instant close karti hai, aur **red** orders ko safety loss cap + max hold limit ke sath wait karati hai. |
| `EMA_CROSS` | Fast EMA aur Slow EMA ke crossover par trend direction mein entry leti hai. |
| `TRIPLE_EMA` | 3 EMAs (fast > mid > slow) line up hone par strong momentum entry leti hai. |
| `RSI_REVERSION` | Jab RSI oversold se upar ya overbought se neeche wapas aaye, reversal entry leti hai. |
| `DONCHIAN_BREAKOUT` | Price pichle N candles ka high/low tode to breakout direction mein entry. |
| `BB_REVERSION` | Bollinger Band se bahar ja kar wapas andar close hone par mean-reversion entry. |
| `MACD_TREND` | MACD line signal line ko cross kare to trend follow entry. |
| `STOCH_REVERSION` | Stochastic oversold/overbought zone mein cross par reversal entry. |
| `KELTNER_SQUEEZE` | Volatility channel (Keltner Band) breakout par fast move pakadti hai. |
| `SESSION_BREAKOUT` | London open (`07:00–13:00 GMT`) ke range breakout par entry. |
| `ADX_PULLBACK` | Strong trend (`ADX >= 20–30`) mein EMA20 pullback par continuation entry. |

---

## 3. MT5 Demo Setup Checklist
1. `.mq5` file ko **MetaTrader 5 Desktop / Windows VPS** ke `MQL5/Experts/` folder mein copy karo.
2. **MetaEditor** khol kar **Compile (`F7`)** dabao (`0 errors` check karo).
3. Pehle **Strategy Tester** (real ticks / 1-min OHLC) par test karo — phir sirf **Demo account** par attach karo.
4. `AllowLiveTrading` ko **false** hi rakho jab tak kam az kam 2–4 hafte Demo results consistent na hon.
