import MetaTrader5 as mt5
import pandas as pd
import time
from datetime import datetime, date

# ═══════════════════════════════════════════════
# 1. BOT SETTINGS & SAFETY NET
# ═══════════════════════════════════════════════
SYMBOL = "XAUUSD+"               # 🔴 Updated Ticker (Zero Spread)
TIMEFRAME = mt5.TIMEFRAME_M1     # 🔴 Updated Timeframe (1-Minute)
LOT_SIZE = 0.01

# The Smart Setting (10/7/4)
SL_DIST = 10.0      
TRAIL_ACT = 7.0     
TRAIL_DIST = 4.0    

# 🛡️ SAFETY NET: Max Loss allowed per day ($)
DAILY_LOSS_LIMIT = -70.0         
MAGIC_NUMBER = 10741             # Unique ID for M1 Bot

# ═══════════════════════════════════════════════
# 2. MT5 CONNECTION
# ═══════════════════════════════════════════════
if not mt5.initialize():
    print("❌ MT5 Init failed.")
    quit()

print(f"🚀 Live M1 Bot Started for {SYMBOL}")
print(f"🛡️ Safety Net: Daily Loss Limit = ${DAILY_LOSS_LIMIT}")
print("⏳ Bot is now running silently in the background...")

# ═══════════════════════════════════════════════
# 3. CORE FUNCTIONS
# ═══════════════════════════════════════════════

def get_daily_pnl():
    """Calculates realized profit/loss for today."""
    from_date = datetime.combine(date.today(), datetime.min.time())
    to_date = datetime.now()
    
    deals = mt5.history_deals_get(from_date, to_date, group=f"*{SYMBOL}*")
    if deals is None or len(deals) == 0:
        return 0.0
        
    df_history = pd.DataFrame(list(deals), columns=deals[0]._asdict().keys())
    # Filter by magic number
    df_history = df_history[df_history['magic'] == MAGIC_NUMBER]
    
    if df_history.empty:
        return 0.0
    return df_history['profit'].sum()

def get_signal():
    """Checks Engulfing + MACD on the last closed M1 candle."""
    rates = mt5.copy_rates_from_pos(SYMBOL, TIMEFRAME, 0, 50)
    if rates is None or len(rates) < 30: return None
    
    df = pd.DataFrame(rates)
    df['ema12'] = df['close'].ewm(span=12, adjust=False).mean()
    df['ema26'] = df['close'].ewm(span=26, adjust=False).mean()
    df['macd'] = df['ema12'] - df['ema26']
    df['signal'] = df['macd'].ewm(span=9, adjust=False).mean()

    df['prev_open'] = df['open'].shift(1); df['prev_close'] = df['close'].shift(1)
    df['bull_engulf'] = (df['prev_close'] < df['prev_open']) & (df['close'] > df['open']) & \
                        (df['open'] <= df['prev_close']) & (df['close'] >= df['prev_open'])
    df['bear_engulf'] = (df['prev_close'] > df['prev_open']) & (df['close'] < df['open']) & \
                        (df['open'] >= df['prev_close']) & (df['close'] <= df['prev_open'])

    last = df.iloc[-2] # Last closed candle
    if last['bull_engulf'] and (last['macd'] < last['signal']): return "BUY"
    if last['bear_engulf'] and (last['macd'] > last['signal']): return "SELL"
    return None

def manage_trailing():
    """Tick-by-tick trailing management."""
    positions = mt5.positions_get(symbol=SYMBOL)
    if not positions: return
    
    tick = mt5.symbol_info_tick(SYMBOL)
    for pos in positions:
        if pos.magic != MAGIC_NUMBER: continue
        
        if pos.type == mt5.ORDER_TYPE_BUY:
            if (tick.bid - pos.price_open) >= TRAIL_ACT:
                new_sl = tick.bid - TRAIL_DIST
                if new_sl > pos.sl:
                    mt5.order_send({"action": mt5.TRADE_ACTION_SLTP, "position": pos.ticket, "sl": new_sl})
                    print(f"[{datetime.now().strftime('%H:%M:%S')}] 🔼 Trailing BUY SL to {new_sl:.2f}")
        
        elif pos.type == mt5.ORDER_TYPE_SELL:
            if (pos.price_open - tick.ask) >= TRAIL_ACT:
                new_sl = tick.ask + TRAIL_DIST
                if pos.sl == 0.0 or new_sl < pos.sl:
                    mt5.order_send({"action": mt5.TRADE_ACTION_SLTP, "position": pos.ticket, "sl": new_sl})
                    print(f"[{datetime.now().strftime('%H:%M:%S')}] 🔽 Trailing SELL SL to {new_sl:.2f}")

# ═══════════════════════════════════════════════
# 4. MAIN EXECUTION LOOP
# ═══════════════════════════════════════════════
last_bar_time = 0

try:
    while True:
        # 1. Check Daily Loss Limit
        current_pnl = get_daily_pnl()
        if current_pnl <= DAILY_LOSS_LIMIT:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] 🛑 Daily Loss Limit Reached (${current_pnl:.2f}). Stopping for today.")
            time.sleep(3600) # Sleep for 1 hour
            continue

        # 2. Manage open trades
        manage_trailing()
        
        # 3. Signal check on new bar
        r = mt5.copy_rates_from_pos(SYMBOL, TIMEFRAME, 0, 1)
        if r is not None and len(r) > 0:
            current_time = r[0]['time']
            if current_time != last_bar_time:
                last_bar_time = current_time
                
                # 🟢 HEARTBEAT ADDED HERE (Prints every 1 minute now)
                print(f"[{datetime.now().strftime('%H:%M:%S')}] ⏳ M1 Candle Closed. Checking signals...")
                
                # NO-OVERLAP CHECK
                open_positions = mt5.positions_get(symbol=SYMBOL)
                bot_positions = [p for p in (open_positions or []) if p.magic == MAGIC_NUMBER]
                
                if len(bot_positions) == 0:
                    sig = get_signal()
                    tick = mt5.symbol_info_tick(SYMBOL)
                    
                    if sig == "BUY":
                        sl = tick.ask - SL_DIST
                        req = {"action": mt5.TRADE_ACTION_DEAL, "symbol": SYMBOL, "volume": LOT_SIZE, 
                               "type": mt5.ORDER_TYPE_BUY, "price": tick.ask, "sl": sl, "magic": MAGIC_NUMBER,
                               "comment": "10/7/4 M1", "type_time": mt5.ORDER_TIME_GTC, "type_filling": mt5.ORDER_FILLING_IOC}
                        result = mt5.order_send(req)
                        if result.retcode == mt5.TRADE_RETCODE_DONE:
                            print(f"[{datetime.now().strftime('%H:%M:%S')}] ✅ BUY Executed at {tick.ask:.2f} | SL: {sl:.2f}")
                        else:
                            print(f"[{datetime.now().strftime('%H:%M:%S')}] ❌ Failed BUY order: {result.comment}")
                        
                    elif sig == "SELL":
                        sl = tick.bid + SL_DIST
                        req = {"action": mt5.TRADE_ACTION_DEAL, "symbol": SYMBOL, "volume": LOT_SIZE, 
                               "type": mt5.ORDER_TYPE_SELL, "price": tick.bid, "sl": sl, "magic": MAGIC_NUMBER,
                               "comment": "10/7/4 M1", "type_time": mt5.ORDER_TIME_GTC, "type_filling": mt5.ORDER_FILLING_IOC}
                        result = mt5.order_send(req)
                        if result.retcode == mt5.TRADE_RETCODE_DONE:
                            print(f"[{datetime.now().strftime('%H:%M:%S')}] ✅ SELL Executed at {tick.bid:.2f} | SL: {sl:.2f}")
                        else:
                            print(f"[{datetime.now().strftime('%H:%M:%S')}] ❌ Failed SELL order: {result.comment}")

        time.sleep(1) # Prevents CPU overload
except KeyboardInterrupt:
    print("\n🛑 Bot Stopped by user.")
    mt5.shutdown()