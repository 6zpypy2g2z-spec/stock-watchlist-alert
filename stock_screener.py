# -*- coding: utf-8 -*-
"""
A股动量强势筛选脚本（散户参考版）
数据源：新浪财经快照列表 + 腾讯日K线（前复权）
说明：本脚本仅按公开行情和固定规则做筛选与价位标注，输出候选名单供人工复核，
     不构成任何买入/卖出建议；股市有风险，决策与盈亏由使用者自行承担。
"""
import json
import time
import math
import requests
import pandas as pd

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "Referer": "https://finance.sina.com.cn",
}

SINA_LIST = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData"
TX_KLINE = "https://web.ifzq.gtimg.cn/appstock/app/kline/kline"

CANDIDATE_POOL = 40      # 进入K线分析的初选数量
TOP_N = 25               # 最终输出数量
MIN_PRICE = 2.0          # 最低股价
TURNOVER_LO, TURNOVER_HI = 1.0, 20.0  # 换手率区间(%)


def board_of(symbol: str) -> str:
    if symbol.startswith("sh688"):
        return "科创板"
    if symbol.startswith("sz300") or symbol.startswith("sz301"):
        return "创业板"
    if symbol.startswith("sh60"):
        return "沪主板"
    if symbol.startswith(("sz000", "sz001", "sz002", "sz003")):
        return "深主板"
    if symbol.startswith("bj"):
        return "北交所"
    return "其他"


def fetch_snapshot() -> pd.DataFrame:
    rows = []
    page = 1
    while True:
        params = {
            "page": page, "num": 100, "sort": "symbol", "asc": 1,
            "node": "hs_a", "symbol": "", "_s_r_a": "init",
        }
        data = None
        for attempt in range(3):
            try:
                r = requests.get(SINA_LIST, params=params, headers=HEADERS, timeout=15)
                r.raise_for_status()
                txt = r.text.strip()
                if txt.startswith("["):
                    data = json.loads(txt)
                break
            except Exception:
                time.sleep(1.0)
        if not data:
            break
        rows.extend(data)
        if len(data) < 100:
            break
        page += 1
        time.sleep(0.15)

    df = pd.DataFrame(rows)
    for col in ["trade", "changepercent", "per", "pb", "turnoverratio",
                "amount", "mktcap", "nmc", "high", "low", "open"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["board"] = df["symbol"].map(board_of)
    return df


def basic_filter(df: pd.DataFrame) -> pd.DataFrame:
    # 排除北交所、ST/退市、停牌、低价、亏损或超高估值、换手异常
    df = df[df["board"] != "北交所"]
    df = df[~df["name"].str.contains("ST|退", na=False)]
    df = df[df["trade"] >= MIN_PRICE]
    df = df[(df["turnoverratio"] >= TURNOVER_LO) & (df["turnoverratio"] <= TURNOVER_HI)]
    df = df[(df["per"] > 0) & (df["per"] < 150)]
    df = df[df["changepercent"].notna()]
    # 主板权重：排序时主板优先
    board_priority = {"沪主板": 0, "深主板": 0, "创业板": 1, "科创板": 1, "其他": 2}
    df["bp"] = df["board"].map(board_priority)
    # 初选打分：当日动量 + 活跃度 + 流动性
    df["_mom"] = df["changepercent"].clip(-10, 10)
    df["_turn"] = df["turnoverratio"].clip(0, 15)
    df["_amt"] = df["amount"].fillna(0).apply(lambda x: math.log10(x + 1))
    df["pre_score"] = df["_mom"] * 2 + df["_turn"] * 1.2 + df["_amt"] * 0.5
    df = df.sort_values(["bp", "pre_score"], ascending=[True, False])
    return df.head(CANDIDATE_POOL).reset_index(drop=True)


def fetch_kline(symbol: str, n: int = 70) -> pd.DataFrame:
    r = requests.get(TX_KLINE, params={"param": f"{symbol},day,,,{n}"},
                     headers={"User-Agent": HEADERS["User-Agent"]}, timeout=15)
    r.raise_for_status()
    d = r.json()["data"][symbol]
    kl = d["day"]
    k = pd.DataFrame([row[:6] for row in kl],
                     columns=["date", "open", "close", "high", "low", "volume"])
    for c in ["open", "close", "high", "low", "volume"]:
        k[c] = pd.to_numeric(k[c], errors="coerce")
    return k


def ema(s: pd.Series, span: int) -> pd.Series:
    return s.ewm(span=span, adjust=False).mean()


def analyze(symbol: str):
    k = fetch_kline(symbol)
    if len(k) < 30:
        return None
    close = k["close"]
    ma5 = close.rolling(5).mean().iloc[-1]
    ma10 = close.rolling(10).mean().iloc[-1]
    ma20 = close.rolling(20).mean().iloc[-1]
    ma60 = close.rolling(60).mean().iloc[-1] if len(close) >= 60 else float("nan")
    dif = ema(close, 12) - ema(close, 26)
    dea = ema(dif, 9)
    dif_now, dea_now = dif.iloc[-1], dea.iloc[-1]
    dif_prev, dea_prev = dif.iloc[-2], dea.iloc[-2]
    macd_gold = dif_now > dea_now and dif_prev <= dea_prev
    dif_up = dif_now > dea_now

    price = close.iloc[-1]
    ret20 = price / close.iloc[-21] - 1 if len(close) >= 21 else float("nan")
    ret60 = price / close.iloc[-61] - 1 if len(close) >= 61 else float("nan")
    high20 = k["high"].tail(20).max()
    high60 = k["high"].tail(60).max()
    low10 = k["low"].tail(10).min()
    vol_ma20 = k["volume"].tail(20).mean()
    vol_ratio = k["volume"].iloc[-1] / vol_ma20 if vol_ma20 > 0 else float("nan")
    drawdown = price / high60 - 1 if high60 > 0 else float("nan")

    bull_align = ma5 > ma10 > ma20 and price > ma20
    above_ma20 = price > ma20

    # 综合评分（0-100，规则透明）
    score = 0
    score += 25 if bull_align else (12 if above_ma20 else 0)
    score += 15 if dif_up else 0
    score += 5 if macd_gold else 0
    score += 20 * max(min((ret20 * 100 + 5) / 20, 1), 0) if not math.isnan(ret20) else 0
    score += 15 * max(min((vol_ratio - 0.5) / 1.5, 1), 0) if not math.isnan(vol_ratio) else 0
    score += 15 * max(min(1 + drawdown / 0.15, 1), 0) if not math.isnan(drawdown) else 0
    score = round(min(score, 100), 1)

    # 形态判断（仅技术面标签，非操作指令）
    if bull_align and dif_up:
        regime = "偏多观察"
    elif price < ma20 and not dif_up:
        regime = "走弱回避"
    else:
        regime = "震荡观望"

    watch = ""
    if regime == "偏多观察":
        watch = f"回踩MA20({ma20:.2f})不破可关注；放量突破近20日高点({high20:.2f})为走强确认"
    elif regime == "震荡观望":
        watch = f"站上MA20({ma20:.2f})且DIF转正再关注；暂作震荡对待"
    else:
        watch = "趋势偏弱，暂不关注"

    risk = f"参考风控：跌破MA20({ma20:.2f})或近10日低点({low10:.2f})需警惕"
    profit = f"参考止盈：近60日高点({high60:.2f})附近，或浮盈10%-15%分批兑现"

    return {
        "MA5": round(ma5, 2), "MA10": round(ma10, 2), "MA20": round(ma20, 2),
        "近20日涨幅%": round(ret20 * 100, 2) if not math.isnan(ret20) else None,
        "近60日涨幅%": round(ret60 * 100, 2) if not math.isnan(ret60) else None,
        "距60日高点%": round(drawdown * 100, 2) if not math.isnan(drawdown) else None,
        "量比(vs20日均量)": round(vol_ratio, 2) if not math.isnan(vol_ratio) else None,
        "MACD": "金叉" if macd_gold else ("DIF>DEA" if dif_up else "DIF<DEA"),
        "均线形态": "多头排列" if bull_align else ("站上MA20" if above_ma20 else "跌破MA20"),
        "综合评分": score, "形态判断": regime,
        "参考观察点": watch, "参考风控位": risk, "参考止盈位": profit,
    }


def main():
    print("拉取A股快照 ...")
    snap = fetch_snapshot()
    print(f"快照共 {len(snap)} 只，开始基础过滤 ...")
    pool = basic_filter(snap)
    print(f"进入K线分析 {len(pool)} 只 ...")

    results = []
    for i, row in pool.iterrows():
        sym = row["symbol"]
        try:
            res = analyze(sym)
            if res is None:
                continue
            results.append({
                "代码": row["code"], "名称": row["name"], "板块": row["board"],
                "最新价": row["trade"], "涨跌幅%": round(row["changepercent"], 2),
                "换手率%": round(row["turnoverratio"], 2),
                "市盈率": round(row["per"], 2) if not math.isnan(row["per"]) else None,
                "市净率": round(row["pb"], 2) if not math.isnan(row["pb"]) else None,
                **res,
            })
        except Exception as e:
            print(f"  跳过 {sym} {row['name']}: {e}")
        time.sleep(0.3)

    out = pd.DataFrame(results).sort_values("综合评分", ascending=False).head(TOP_N)
    out.insert(0, "排名", range(1, len(out) + 1))

    csv_path = "stock_candidates.csv"
    out.to_csv(csv_path, index=False, encoding="utf-8-sig")
    print(f"\n已输出 {len(out)} 只候选 -> {csv_path}")
    cols = ["排名", "代码", "名称", "板块", "最新价", "涨跌幅%", "换手率%",
            "近20日涨幅%", "均线形态", "MACD", "综合评分", "形态判断"]
    print(out[cols].to_string(index=False))


if __name__ == "__main__":
    main()
