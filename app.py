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
def fetch_binance_klines(symbol, interval, limit=40, end_ms=None):
    clean_symbol = symbol[:-2] if symbol.endswith(".P") else symbol
    base_url = "https://data-api." + "binance.vision" + "/api/v3/klines"
    url = f"{base_url}?symbol={clean_symbol}&interval={interval}&limit={limit}"
    else:
        clean_symbol = symbol
        base_url = "https://api." + "binance.com" + "/api/v3/klines"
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

        cur_klines = fetch_binance_klines(symbol, interval, limit=40, end_ms=end_ms)
        mtf_text = ""
        if use_htf:
            k_1h = fetch_binance_klines(symbol, "1h", limit=25, end_ms=end_ms)
            k_5m = fetch_binance_klines(symbol, "5m", limit=25, end_ms=end_ms)
            k_1m = fetch_binance_klines(symbol, "1m", limit=20, end_ms=end_ms)
            mtf_text = f"\n- 1H大方向歷史數據：{json.dumps(k_1h)}\n- 5m結構歷史數據：{json.dumps(k_5m)}\n- 1m進場觸發歷史數據：{json.dumps(k_1m)}"

        client = genai.Client(api_key=gemini_key)
        prompt = f"""
        你是嚴格執行 SMC 三時區策略的交易分析師。請結合圖表截圖與以下數據判斷：
        - 交易對：{symbol}（圖表週期：{interval}，最新收盤價：{cur_klines[-1]['c']}）
        - 目前圖表週期K棒：{json.dumps(cur_klines[-25:])}{mtf_text}
        
        【核心交易策略手冊】：
        {strategy if strategy else "1H找MSS與PDA -> 5m同向MSS與PDA -> 1m同向MSS或5m BOS回踩進場。"}
        
        【本次補充問題】：{rule if rule else "評估目前是否符合策略進場條件。"}
        
        【規則】：
        1. 只有完全符合策略且預估盈虧比 >= {min_rr} 時，alert 才設為 true 並給出具體價位；否則 alert 為 false，direction 為 "WAIT"，價位填 0。
        2. 嚴格只回傳純 JSON，不要加 Markdown 標記：
        {{"alert": true或false, "direction": "LONG或SHORT或WAIT", "entry": 數字或0, "sl": 數字或0, "tp": 數字或0, "rr": "例如1:2", "message": "繁體中文簡潔說明目前處於策略哪一步驟與理由（80字內）"}}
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
            dc_msg = f"🚨 **【{symbol} AI 策略進場訊號】**\n方向：**{dir_zh}**（RR {ai_result.get('rr', '-')}）\n🔵 進場 Entry：`{ai_result.get('entry')}`\n🔴 止損 SL：`{ai_result.get('sl')}`\n🟢 止盈 TP：`{ai_result.get('tp')}`\n💬 理由：{ai_result.get('message')}"
            requests.post(discord_url, json={"content": dc_msg}, timeout=5)

        return jsonify({"status": "ok", "is_replay": is_replay, "data": ai_result})

    except Exception as e:
        return jsonify({"status": "error", "message": f"執行錯誤：{str(e)}"})

if __name__ == "__main__":
    app.run(debug=True, port=5000)
