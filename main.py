#!/usr/bin/env python3
"""
Gerente Sentinela (antes OURO-SENTINELA)
Bot de alertas do Diego: SCALP 5m e SWING 4h, long e short.
Regra: divergencia de RSI14 (obrigatoria) + pelo menos 2 de
volume acima da media, padrao de candle e tendencia do tempo maior.
So candle fechado. Alerta com entrada, stop e alvo 2R/3R.
Somente monitoramento, nao executa ordens. Teste, nao e recomendacao.
"""
import asyncio
import os
import threading
import time
from datetime import datetime, timezone, timedelta

import aiohttp
from flask import Flask, jsonify

app = Flask(__name__)
TOKEN = os.getenv("TELEGRAM_TOKEN", "")
CHAT_ID = os.getenv("CHAT_ID", "")
FAPI = "https://fapi.binance.com"
BR = timezone(timedelta(hours=-3))

estado = {"inicio": None, "ultimo_scan": None, "scans": 0,
          "alertas_scalp": 0, "alertas_swing": 0, "ultimo_erro": ""}
cooldown = {}  # (modo, simbolo, lado) -> timestamp


def agora_br():
    return datetime.now(BR).strftime("%d/%m %H:%M")


# ---------- funcoes puras (testaveis) ----------
def ema(valores, periodo):
    if not valores:
        return []
    k = 2 / (periodo + 1)
    out = [valores[0]]
    for v in valores[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def rsi_series(closes, periodo=14):
    """RSI de Wilder. Retorna lista do mesmo tamanho, None no inicio."""
    n = len(closes)
    out = [None] * n
    if n <= periodo:
        return out
    ganhos = perdas = 0.0
    for i in range(1, periodo + 1):
        d = closes[i] - closes[i - 1]
        ganhos += max(d, 0)
        perdas += max(-d, 0)
    ganhos /= periodo
    perdas /= periodo
    out[periodo] = 100.0 if perdas == 0 else 100 - 100 / (1 + ganhos / perdas)
    for i in range(periodo + 1, n):
        d = closes[i] - closes[i - 1]
        ganhos = (ganhos * (periodo - 1) + max(d, 0)) / periodo
        perdas = (perdas * (periodo - 1) + max(-d, 0)) / periodo
        out[i] = 100.0 if perdas == 0 else 100 - 100 / (1 + ganhos / perdas)
    return out


def atr_series(highs, lows, closes, periodo=14):
    n = len(closes)
    trs = [highs[0] - lows[0]]
    for i in range(1, n):
        trs.append(max(highs[i] - lows[i],
                       abs(highs[i] - closes[i - 1]),
                       abs(lows[i] - closes[i - 1])))
    return ema(trs, periodo)


def pivos(valores, left=5, right=2, tipo="low"):
    """Indices de pivos confirmados (precisa de `right` candles depois)."""
    idx = []
    for i in range(left, len(valores) - right):
        janela = valores[i - left:i + right + 1]
        if tipo == "low" and valores[i] == min(janela):
            idx.append(i)
        if tipo == "high" and valores[i] == max(janela):
            idx.append(i)
    return idx


def divergencia(highs, lows, closes):
    """
    Retorna (lado, preco_pivo) ou (None, None).
    Long: preco fundo mais baixo, RSI fundo mais alto.
    Short: preco topo mais alto, RSI topo mais baixo.
    Pivo mais recente precisa ser recente (ultimos 8 candles fechados).
    """
    rsi = rsi_series(closes, 14)
    n = len(closes)
    pl = [i for i in pivos(lows, tipo="low") if rsi[i] is not None]
    if len(pl) >= 2:
        a, b = pl[-2], pl[-1]
        if n - 1 - b <= 8 and lows[b] < lows[a] and rsi[b] > rsi[a]:
            return "LONG", lows[b]
    ph = [i for i in pivos(highs, tipo="high") if rsi[i] is not None]
    if len(ph) >= 2:
        a, b = ph[-2], ph[-1]
        if n - 1 - b <= 8 and highs[b] > highs[a] and rsi[b] < rsi[a]:
            return "SHORT", highs[b]
    return None, None


def padrao_candle(o, h, l, c, lado):
    corpo = abs(c - o)
    pavio_cima = h - max(o, c)
    pavio_baixo = min(o, c) - l
    if corpo == 0:
        return False
    if lado == "LONG":
        return pavio_baixo > corpo * 2 and pavio_cima < corpo  # martelo
    return pavio_cima > corpo * 2 and pavio_baixo < corpo  # estrela cadente


def engolfo(prev, atual, lado):
    po, pc = prev
    o, c = atual
    if lado == "LONG":
        return pc < po and c > o and c > po and o < pc
    return pc > po and c < o and c < po and o > pc


def avaliar(candles, candles_tf_maior):
    """
    candles: lista [open, high, low, close, volume] so fechados.
    Retorna dict do sinal ou None. Divergencia obrigatoria + 2 de 3.
    """
    if len(candles) < 60 or len(candles_tf_maior) < 55:
        return None
    opens = [c[0] for c in candles]
    highs = [c[1] for c in candles]
    lows = [c[2] for c in candles]
    closes = [c[3] for c in candles]
    vols = [c[4] for c in candles]

    lado, preco_pivo = divergencia(highs, lows, closes)
    if not lado:
        return None

    motivos = ["divergencia RSI14"]
    pontos = 0

    media_vol = sum(vols[-21:-1]) / 20 if len(vols) >= 21 else 0
    if media_vol and vols[-1] > media_vol:
        pontos += 1
        motivos.append("volume acima da media 20")

    if padrao_candle(opens[-1], highs[-1], lows[-1], closes[-1], lado) or \
            engolfo((opens[-2], closes[-2]), (opens[-1], closes[-1]), lado):
        pontos += 1
        motivos.append("padrao de candle")

    closes_maior = [c[3] for c in candles_tf_maior]
    ema50 = ema(closes_maior, 50)[-1]
    if (lado == "LONG" and closes_maior[-1] > ema50) or \
            (lado == "SHORT" and closes_maior[-1] < ema50):
        pontos += 1
        motivos.append("tendencia do tempo maior a favor")

    if pontos < 2:
        return None

    entrada = closes[-1]
    atr = atr_series(highs, lows, closes)[-1]
    if lado == "LONG":
        stop = preco_pivo - 0.5 * atr
        risco = entrada - stop
        if risco <= 0:
            return None
        alvo2, alvo3 = entrada + 2 * risco, entrada + 3 * risco
    else:
        stop = preco_pivo + 0.5 * atr
        risco = stop - entrada
        if risco <= 0:
            return None
        alvo2, alvo3 = entrada - 2 * risco, entrada - 3 * risco

    return {"lado": lado, "entrada": entrada, "stop": stop,
            "alvo2": alvo2, "alvo3": alvo3, "score": pontos + 1,
            "motivos": motivos}


def simbolo_valido(sym):
    if not sym.endswith("USDT"):
        return False
    lixo = ("UPUSDT", "DOWNUSDT", "BULL", "BEAR", "USDC", "BUSD", "TUSD")
    return not any(x in sym for x in lixo)


# ---------- rede ----------
async def get_json(session, url, params=None):
    async with session.get(url, params=params,
                           timeout=aiohttp.ClientTimeout(total=15)) as r:
        r.raise_for_status()
        return await r.json()


async def enviar_telegram(session, msg):
    if not TOKEN or not CHAT_ID:
        print("[dry-run telegram]\n" + msg, flush=True)
        return
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    try:
        async with session.post(url, json={"chat_id": CHAT_ID, "text": msg,
                                           "parse_mode": "HTML"},
                                timeout=aiohttp.ClientTimeout(total=15)) as r:
            if r.status != 200:
                print("telegram erro", r.status, flush=True)
    except Exception as e:
        print("telegram excecao", repr(e), flush=True)


_universo_cache = {"ts": 0, "simbolos": []}


async def universo(session):
    if _universo_cache["simbolos"] and time.time() - _universo_cache["ts"] < 600:
        return _universo_cache["simbolos"]
    dados = await get_json(session, FAPI + "/fapi/v1/ticker/24hr")
    bons = [d for d in dados if simbolo_valido(d["symbol"])
            and float(d.get("quoteVolume", 0)) > 20_000_000]
    bons.sort(key=lambda d: float(d["quoteVolume"]), reverse=True)
    simbolos = [d["symbol"] for d in bons[:20]]
    _universo_cache.update(ts=time.time(), simbolos=simbolos)
    return simbolos


async def klines(session, sym, tf, limite=80):
    bruto = await get_json(session, FAPI + "/fapi/v1/klines",
                           {"symbol": sym, "interval": tf, "limit": limite})
    # descarta o ultimo candle, ainda aberto: so candle fechado
    return [[float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5])]
            for k in bruto[:-1]]


def fmt(v):
    return f"{v:.6g}"


async def checar(session, sem, sym, modo, tf, tf_maior, cooldown_seg):
    async with sem:
        try:
            candles, maior = await asyncio.gather(
                klines(session, sym, tf), klines(session, sym, tf_maior))
        except Exception as e:
            print("erro klines", sym, modo, repr(e), flush=True)
            return
    sinal = avaliar(candles, maior)
    if not sinal:
        return
    chave = (modo, sym, sinal["lado"])
    if time.time() - cooldown.get(chave, 0) < cooldown_seg:
        return
    cooldown[chave] = time.time()
    icone = "🟢" if sinal["lado"] == "LONG" else "🔴"
    ativo = sym.replace("USDT", "")
    msg = (
        f"{icone} <b>GERENTE SENTINELA {modo}</b>\n"
        f"━━━━━━━━━━━━━━\n"
        f"Ativo: <b>{ativo}/USDT</b>\n"
        f"Direção: {icone} <b>{sinal['lado']}</b>\n"
        f"Gráfico: <b>{'5 minutos' if modo == 'SCALP' else '4 horas'}</b>\n"
        f"━━━━━━━━━━━━━━\n"
        f"🎯 <b>Entrada:</b> {fmt(sinal['entrada'])}\n"
        f"🛑 <b>Stop:</b> {fmt(sinal['stop'])}\n"
        f"✅ <b>Alvo 2R:</b> {fmt(sinal['alvo2'])}\n"
        f"✅ <b>Alvo 3R:</b> {fmt(sinal['alvo3'])}\n"
        f"━━━━━━━━━━━━━━\n"
        f"⭐ <b>Score:</b> {sinal['score']}/4\n"
        f"<i>{', '.join(sinal['motivos'])}</i>\n"
        f"🕐 {agora_br()} (Brasília)\n"
        f"<i>Teste, não é recomendação.</i>"
    )
    print(msg, flush=True)
    await enviar_telegram(session, msg)
    estado["alertas_scalp" if modo == "SCALP" else "alertas_swing"] += 1


async def scan(modo):
    tf, tf_maior, cd = ("5m", "15m", 2 * 3600) if modo == "SCALP" \
        else ("4h", "1d", 24 * 3600)
    async with aiohttp.ClientSession() as session:
        simbolos = await universo(session)
        print(f"[{agora_br()}] scan {modo}: {len(simbolos)} simbolos", flush=True)
        sem = asyncio.Semaphore(3)
        await asyncio.gather(*[
            checar(session, sem, s, modo, tf, tf_maior, cd) for s in simbolos])
    estado["scans"] += 1
    estado["ultimo_scan"] = agora_br()


async def loop_principal():
    estado["inicio"] = agora_br()
    ultimo_swing = time.time() - 3300  # primeiro swing ~5 min apos subir
    while True:
        try:
            await scan("SCALP")
            if time.time() - ultimo_swing > 3600:  # swing: checa de hora em hora
                await scan("SWING")
                ultimo_swing = time.time()
        except Exception as e:
            estado["ultimo_erro"] = f"{agora_br()} {getattr(e, 'status', '')} {repr(e)[:140]}"
            print("erro no loop", repr(e)[:200], flush=True)
            if "418" in repr(e) or "429" in repr(e):
                print("rate limit Binance: pausando 15 min", flush=True)
                _universo_cache.update(ts=0, simbolos=[])
                await asyncio.sleep(1200)
                continue
        await asyncio.sleep(180)


@app.route("/")
def home():
    return jsonify(bot="Gerente Sentinela", ativo=True, **estado)


@app.route("/health")
def health():
    return jsonify(ok=True, bot="Gerente Sentinela")


if __name__ == "__main__":
    threading.Thread(
        target=lambda: asyncio.run(loop_principal()), daemon=True).start()
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 10000)))
