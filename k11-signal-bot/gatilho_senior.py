"""Gatilho Senior: reversao com captura de liquidez, na ordem em que acontece.

Compra (venda = espelho), so com velas FECHADAS:
  1. captura de liquidez nas ultimas JANELA velas
  2. cruzamento EMA10 x EMA21 depois da captura
  3. histograma do MACD a favor
  4. fechamento do lado certo da EMA50
  5. preco sem esticar da EMA21, volume na captura ou no cruzamento
  6. BTC H4 nao pode estar contra
"""
import json
import os
import time

import numpy as np

JANELA = 6
CRUZ_MAX = 3
FUNDO_LOOKBACK = 20
RVOL_MIN = 1.2
ESTICADO_ATR = 1.0
LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gatilho_senior_log.ndjson")


def _rvol(df, i):
    media = float(df["volume"].iloc[max(0, i - 20):i].mean())
    return float(df["volume"].iloc[i]) / media if media > 0 else 0.0


def avaliar(df, direcao):
    """df: velas fechadas com ema10/21/50, macd_hist, atr. Retorna (ok, texto)."""
    if direcao not in ("LONG", "SHORT"):
        return False, "sem direcao"
    n = len(df)
    if n < FUNDO_LOOKBACK + JANELA:
        return False, "historico insuficiente"
    s = 1 if direcao == "LONG" else -1
    close, hist = df["close"], df["macd_hist"]
    ext = df["low"] if s == 1 else df["high"]
    falhas = []

    captura = None
    for i in range(n - 1, n - 1 - JANELA, -1):
        ant = ext.iloc[i - FUNDO_LOOKBACK:i]
        nivel = float(ant.min() if s == 1 else ant.max())
        if s * (float(ext.iloc[i]) - nivel) < 0 and s * (float(close.iloc[i]) - nivel) > 0:
            captura = i
            break
    if captura is None:
        falhas.append("sem captura de liquidez recente")
    elif any(s * (float(close.iloc[i]) - float(ext.iloc[captura])) < 0 for i in range(captura + 1, n)):
        falhas.append("captura invalidada")

    dif = (df["ema10"] - df["ema21"]) * s
    cruz = None
    if not dif.iloc[-1] > 0:
        falhas.append("EMA10 ainda nao cruzou a 21")
    else:
        cruz = next((i for i in range(n - 1, 0, -1) if dif.iloc[i - 1] <= 0), None)
        if cruz is None or n - 1 - cruz > CRUZ_MAX:
            falhas.append("cruzamento atrasado")
        elif captura is not None and cruz < captura:
            falhas.append("cruzamento anterior a captura (atrasado)")
    h, h_ant = s * float(hist.iloc[-1]), s * float(hist.iloc[-2])
    if not (h > 0 and h > h_ant):
        falhas.append("MACD sem confirmacao")
    preco = float(close.iloc[-1])
    if not s * (preco - float(df["ema50"].iloc[-1])) > 0:
        falhas.append("preco do lado errado da EMA50")
    esticado = s * (preco - float(df["ema21"].iloc[-1])) / float(df["atr"].iloc[-1])
    if esticado > ESTICADO_ATR:
        falhas.append(f"preco esticado ({esticado:.1f} ATR da EMA21)")
    volume = max((_rvol(df, i) for i in (captura, cruz) if i is not None), default=_rvol(df, n - 1))
    if volume < RVOL_MIN:
        falhas.append(f"sem volume ({volume:.2f})")
    if falhas:
        return False, "; ".join(falhas)
    return True, (f"captura ha {n - 1 - captura} vela(s), cruzamento ha {n - 1 - cruz}, "
                  f"MACD confirmado, volume {volume:.1f}x, {esticado:.1f} ATR da EMA21")


def exigencias(ok, texto, bos_ok, contexto_ok, veto):
    """Junta a sequencia com BOS/CHoCH, contexto H1/H4 e BTC."""
    extras = []
    if not bos_ok:
        extras.append("sem BOS/CHoCH nas velas reais")
    if not contexto_ok:
        extras.append("contexto H1/H4 desfavoravel")
    if veto:
        extras.append(veto)
    if not extras:
        return ok, texto
    return False, "; ".join(([] if ok else [texto]) + extras)


def contra_tendencia(df, direcao):
    """True se vende com o preco subindo, ou compra com o preco caindo:
    EMA10 x EMA21 e fechamento x EMA50, os dois contra a direcao."""
    s = 1 if direcao == "LONG" else -1
    r = df.iloc[-1]
    return bool(s * (r["ema10"] - r["ema21"]) < 0 and s * (r["close"] - r["ema50"]) < 0)


def veto_btc(df, direcao, agora=None):
    """df: BTC H4 fechado. Retorna texto do veto ou None. Sem dado valido, veta."""
    try:
        ult = df[["close", "ema21", "ema50", "macd_hist"]].iloc[-2:]
        idade = (time.time() if agora is None else agora) - df["ts"].iloc[-1].timestamp()
        valido = len(df) >= 50 and bool(np.isfinite(ult.to_numpy(dtype=float)).all()) and 0 <= idade <= 9 * 3600
    except (KeyError, IndexError, AttributeError, TypeError, ValueError):
        valido = False
    if not valido:
        return "BTC sem dados validos"
    r, ant = df.iloc[-1], df.iloc[-2]
    subindo = r["macd_hist"] > ant["macd_hist"]
    if direcao == "SHORT" and subindo and r["close"] > r["ema21"]:
        return "BTC H4 virando para cima"
    if direcao == "LONG" and not subindo and r["macd_hist"] < 0 and r["close"] < r["ema50"]:
        return "BTC H4 em queda forte"
    return None


def registrar(sinal):
    """Guarda o que foi recusado, para ajustar as regras pelos erros."""
    try:
        campos = ("symbol", "timeframe", "direcao", "entrada", "stop", "tp1", "tp2",
                  "candle_ts", "gatilho_texto")
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": int(time.time()), **{k: sinal.get(k) for k in campos}},
                               ensure_ascii=False, default=str) + "\n")
    except OSError:
        pass
