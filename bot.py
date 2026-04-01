import time, logging, requests, os
import pandas as pd
import MetaTrader5 as mt5
from datetime import datetime, timezone, timedelta

# --- 1. CONFIGURATION ---
GOLD_SYMBOL = "XAUUSD"    
DXY_SYMBOL = "USDIndex"   
MAGIC, LOT = 20260101, 0.01

# --- TELEGRAM CONFIG ---
TOKEN = "8658046116:AAHfJCVR0OFsO8fZhJDj26DD_RzcTFGxkuk"
CHAT_ID = "6633700389"

# --- STRATEGY PARAMETERS ---
RR_RATIO = 2.5            
EMA_TREND = 200           
DXY_EMA_PERIOD = 9        
TIMEFRAME = mt5.TIMEFRAME_M15

# --- GLOBALS FOR TRACKING ---
last_alert_event = ""  
news_was_active = False 

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(message)s")

def send_telegram(msg: str):
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    try:
        requests.post(url, json={"chat_id": CHAT_ID, "text": msg}, timeout=10)
    except Exception as e:
        logging.error(f"Telegram Error: {e}")

def is_news_time():
    """Universal News Filter (Works on Python 3.14)."""
    global last_alert_event, news_was_active
    now_utc = datetime.now(timezone.utc)
    try:
        if hasattr(mt5, 'calendar_get'):
            items = mt5.calendar_get(count=50)
            if items is not None:
                for event in items:
                    if event.currency == "USD" and event.importance == 3:
                        event_time = datetime.fromtimestamp(event.time, tz=timezone.utc)
                        if (event_time - timedelta(minutes=30)) <= now_utc <= (event_time + timedelta(minutes=30)):
                            if last_alert_event != event.name:
                                send_telegram(f"🚨 CALENDAR BLOCK: {event.name}")
                                last_alert_event = event.name
                                news_was_active = True
                            return True
    except: pass
    
    # Fallback Safety Window (12:15 - 13:45 UTC)
    if (now_utc.hour == 12 and 15 <= now_utc.minute <= 59) or (now_utc.hour == 13 and 0 <= now_utc.minute <= 45):
        if not news_was_active:
            send_telegram("⚠️ NEWS SAFETY WINDOW ACTIVE.")
            news_was_active = True
        return True

    if news_was_active:
        send_telegram("✅ NEWS CLEARED: Resuming trade detection.")
        news_was_active = False
        last_alert_event = ""
    return False

def get_data():
    r_gold = mt5.copy_rates_from_pos(GOLD_SYMBOL, TIMEFRAME, 0, 500)
    r_dxy = mt5.copy_rates_from_pos(DXY_SYMBOL, TIMEFRAME, 0, 100)
    if r_gold is None or r_dxy is None: return None, None
    return pd.DataFrame(r_gold), pd.DataFrame(r_dxy)

def execute_trade(order_type, price, sl, tp):
    info = mt5.symbol_info(GOLD_SYMBOL)
    if not info: return
    filling = mt5.ORDER_FILLING_FOK if (info.filling_mode & 1) else mt5.ORDER_FILLING_IOC
    req = {
        "action": mt5.TRADE_ACTION_DEAL, "symbol": GOLD_SYMBOL, "volume": float(LOT),
        "type": order_type, "price": price, "sl": round(sl, info.digits),
        "tp": round(tp, info.digits), "magic": MAGIC, "deviation": 20, "type_filling": filling,
    }
    res = mt5.order_send(req)
    if res and res.retcode == mt5.TRADE_RETCODE_DONE:
        send_telegram(f"🚀 {'BUY' if order_type == 0 else 'SELL'} Opened\nPrice: {price}\nSL: {sl} | TP: {tp}")

def manage_active_trade():
    positions = mt5.positions_get(symbol=GOLD_SYMBOL)
    if not positions: return
    for p in positions:
        current_tick = mt5.symbol_info_tick(GOLD_SYMBOL)
        if not current_tick: continue
        price = current_tick.bid if p.type == 0 else current_tick.ask
        entry, new_sl = p.price_open, p.sl
        profit_dist = price - entry if p.type == 0 else entry - price
        
        if profit_dist >= 7.0 and p.sl < entry:
            new_sl = entry
            send_telegram(f"🛡️ Step 1: SL at Break-Even ({entry})")
        elif profit_dist >= 15.0 and (p.sl < entry + 8.0 if p.type == 0 else p.sl > entry - 8.0):
            new_sl = entry + 8.0 if p.type == 0 else entry - 8.0
            send_telegram(f"💰 Step 2: SL locked at +$8")
        elif profit_dist >= 25.0 and (p.sl < entry + 15.0 if p.type == 0 else p.sl > entry - 15.0):
            new_sl = entry + 15.0 if p.type == 0 else entry - 15.0
            send_telegram(f"🚀 Step 3: SL locked at +$15")

        if new_sl != p.sl:
            mt5.order_send({"action": mt5.TRADE_ACTION_SLTP, "symbol": GOLD_SYMBOL, "position": p.ticket, "sl": round(new_sl, 2), "tp": p.tp})

def run_bot():
    if not mt5.initialize(): return
    # Force select DXY to ensure it works like your old bot
    mt5.symbol_select(DXY_SYMBOL, True)
    
    send_telegram(f"🤖 Gold Bot V3.4 Live\nGold: {GOLD_SYMBOL} | DXY: {DXY_SYMBOL}")
    last_processed_time = 0
    try:
        while True:
            df, dxy_df = get_data()
            if df is not None and dxy_df is not None:
                c_time = df['time'].iloc[-1]
                if c_time > last_processed_time:
                    last_processed_time = c_time
                    # Fixed Heartbeat to show BOTH symbols again
                    logging.info(f"📊 Heartbeat | Gold: {df['close'].iloc[-1]} | USDIndex: {dxy_df['close'].iloc[-1]}")
                    
                    ema_200 = df['close'].ewm(span=EMA_TREND, adjust=False).mean().iloc[-1]
                    dxy_ema_9 = dxy_df['close'].ewm(span=DXY_EMA_PERIOD, adjust=False).mean().iloc[-1]
                    
                    is_bull_fvg = df['low'].iloc[-1] > df['high'].iloc[-3]
                    is_bear_fvg = df['high'].iloc[-1] < df['low'].iloc[-3]
                    
                    if len(mt5.positions_get(symbol=GOLD_SYMBOL)) == 0:
                        if not is_news_time():
                            if is_bull_fvg and df['close'].iloc[-1] > ema_200 and dxy_df['close'].iloc[-1] < dxy_ema_9:
                                sl = df['low'].iloc[-3]
                                tp = df['close'].iloc[-1] + (df['close'].iloc[-1] - sl) * RR_RATIO
                                execute_trade(mt5.ORDER_TYPE_BUY, mt5.symbol_info_tick(GOLD_SYMBOL).ask, sl, tp)
                            elif is_bear_fvg and df['close'].iloc[-1] < ema_200 and dxy_df['close'].iloc[-1] > dxy_ema_9:
                                sl = df['high'].iloc[-3]
                                tp = df['close'].iloc[-1] - (sl - df['close'].iloc[-1]) * RR_RATIO
                                execute_trade(mt5.ORDER_TYPE_SELL, mt5.symbol_info_tick(GOLD_SYMBOL).bid, sl, tp)
            manage_active_trade()
            time.sleep(30)
    finally:
        mt5.shutdown()

if __name__ == "__main__":
    run_bot()
