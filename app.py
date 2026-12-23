import base64
import json
from datetime import datetime, timezone, timedelta
import requests
from flask import Flask, render_template, request, jsonify
from google import genai
from google.genai import types

app = Flask(__name__)

@app.route("/")
def index():
    return render_template("index.html")

def fetch_binance_klines(symbol, interval, limit=30, end_ms=None):
    clean_symbol = symbol[:-2] if symbol.endswith(".P") else symbol
    base_url = "https://data-api." + "binance.vision" + "/api/v3/klines"
    url = f"{base_url}?symbol={clean_symbol}&interval={interval}&limit={limit}"
    if end_ms:
        url += f"&endTime={end_ms}"
    res = requests.get(url, timeout=8).json()
    if isinstance(res, dict) and "code" in res:
        raise ValueError(res.get("msg", symbol))
    return [
        {
            "t": datetime.fromtimestamp(k[0]/1000, tz=timezone(timedelta(hours=8))).strftime("%m-%d %H:%M"),
            "o": float(k[1]), "h": float(k[2]), "l": float(k[3]), "c": float(k[4])
        }
        for k in res
    ]
@app.route("/api/check", methods=["POST"])
def check_market():
    data = request.json
    gemini_key = data.get("gemini_key", "").strip()
    discord_url = data.get("discord_url", "").strip()
    rule = data.get("rule", "").strip()
    strategy = data.get("strategy", "").strip()
    min_rr = data.get("min_rr", "2.0").strip()
    use_htf = bool(data.get("use_htf", True))
    symbol = data.get("symbol", "BTCUSDT.P").strip().upper()
    interval = data.get("interval", "15m").strip()
    replay_time = data.get("replay_time", "").strip()
    chart_image = data.get("chart_image", "").strip()

    if not gemini_key:
        return jsonify({"status": "skip", "message": "請先點擊右上角 ☰ 填寫你的 Gemini API Key"})

    try:
        is_replay = bool(replay_time)
        end_ms = None
        if is_replay:
            tw_tz = timezone(timedelta(hours=8))
            dt = datetime.strptime(replay_time, "%Y-%m-%dT%H:%M").replace(tzinfo=tw_tz)
            end_ms = int(dt.timestamp() * 1000)

        cur_klines = fetch_binance_klines(symbol, interval, limit=35, end_ms=end_ms)
        mtf_text = ""
        if use_htf:
            k_1d = fetch_binance_klines(symbol, "1d", limit=10, end_ms=end_ms)
            k_4h = fetch_binance_klines(symbol, "4h", limit=20, end_ms=end_ms)
            k_1h = fetch_binance_klines(symbol, "1h", limit=25, end_ms=end_ms)
            k_15m = fetch_binance_klines(symbol, "15m", limit=25, end_ms=end_ms)
            k_5m = fetch_binance_klines(symbol, "5m", limit=25, end_ms=end_ms)
            mtf_text = (
                f"\n- 日線 1D 數據：{json.dumps(k_1d)}"
                f"\n- 4H 大結構數據：{json.dumps(k_4h)}"
                f"\n- 1H 結構數據：{json.dumps(k_1h)}"
                f"\n- 15M 結構數據：{json.dumps(k_15m)}"
                f"\n- 5M 結構數據：{json.dumps(k_5m)}"
            )

        client = genai.Client(api_key=gemini_key)
        prompt = f"""
        你是嚴格執行全時段 SMC 策略（4H搭配15M、1H搭配5M）的專業交易分析師。請同時檢視圖表截圖與以下全時區數據，自己從大時區看到小時區進行判斷：
        - 交易對：{symbol}（目前圖表週期：{interval}，最新收盤價：{cur_klines[-1]['c']}）
        - 目前圖表K棒：{json.dumps(cur_klines[-25:])}{mtf_text}
        
        【全時段策略與手冊】：
        {strategy if strategy else "1.判斷大時間(4H/1H)方向MSS+/MSS-，等回踩OB或FVG轉小時間(15M/5M，4H配15M、1H配5M)。2.小時間產生同向MSS後回踩OB/FVG。3.再等小時間同向BOS並回踩OB/FVG進場；若中途出現反向MSS則作廢重等一次同向MSS與回踩。"}
        
        【本次補充問題】：{rule if rule else "請完整評估各時區結構與進出場機會。"}
        
        【        【輸出規範】：
        1. 只有完全符合策略且預估盈虧比 >= {min_rr} 時，alert 才為 true 並給出具體價位；否則 alert 為 false，direction 為 "WAIT"。
        2. 找出圖表上最關鍵的大時區 PDA 關鍵價位（key_level，用來在圖表上畫觀察線）。
        3. report 欄位必須嚴格模仿以下老師群組早報的排版與換行（用 \\n 換行，不要加任何 📌 符號）：
【{symbol.replace('USDT.P','').replace('USDT','')}】
今日偏見：多（或空 / 震盪觀望）
操作建議：
目前{symbol.replace('USDT.P','').replace('USDT','')}屬於（多頭/空頭）結構，可以等待回踩（具體價格）的（OB/FVG）以後進入小時間觀察進場模型，進場（做多/做空）。（若已觸發進場訊號，請在此處直接寫出：目前小時間已給出進場模型，建議進場：XXX、止損：XXX、止盈：XXX）
最後提醒您，（4H/H1）負責判斷大方向，（15M/M5）負責尋找進場點。
不要因為價格碰到關鍵位置就急著進場，一定要等待小時間給出進場模型，再執行交易。
        4. 嚴格回傳純 JSON，不要加 Markdown：
        {{"alert": true或false, "direction": "LONG或SHORT或WAIT", "pair": "4H - 15M 或 1H - 5M", "key_level": 關鍵PDA價位數字或0, "entry": 進場數字或0, "sl": 止損數字或0, "tp": 止盈數字或0, "rr": "例如1:2", "message": "簡短一句話總結（35字內）", "report": "照上述【早報】格式生成的完整換行文字"}}
        """


        contents = [prompt]
        if chart_image.startswith("data:image/"):
            mime = "image/jpeg" if "image/jpeg" in chart_image[:30] else "image/png"
            img_bytes = base64.b64decode(chart_image.split(",", 1)[1])
            contents.append(types.Part.from_bytes(data=img_bytes, mime_type=mime))

        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=contents,
            config=types.GenerateContentConfig(response_mime_type="application/json")
        )
        text = response.text.strip().removeprefix("```json").removesuffix("```").strip()
        ai_result = json.loads(text)

        if not is_replay and ai_result.get("alert") and discord_url:
            dir_zh = "做多 LONG" if ai_result.get("direction") == "LONG" else "做空 SHORT"
            dc_msg = f"🚨 **【{symbol} AI 策略進場訊號】**\n方向：**{dir_zh}**（{ai_result.get('pair', '')} | RR {ai_result.get('rr', '-')}）\n🔵 進場：`{ai_result.get('entry')}` | 🔴 止損：`{ai_result.get('sl')}` | 🟢 止盈：`{ai_result.get('tp')}`\n{ai_result.get('report', ai_result.get('message'))}"
            requests.post(discord_url, json={"content": dc_msg}, timeout=5)

        return jsonify({"status": "ok", "is_replay": is_replay, "data": ai_result})

    except Exception as e:
        return jsonify({"status": "error", "message": f"執行錯誤：{str(e)}"})

if __name__ == "__main__":
    app.run(debug=True, port=5000)
