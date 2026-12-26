"""Gatilho Senior: reversao com captura de liquidez OU continuacao de movimento.

Compra (venda = espelho), so com velas FECHADAS:
  1. captura de liquidez nas ultimas JANELA velas
  2. cruzamento EMA10 x EMA21 depois da captura
  3. histograma do MACD a favor
  4. fechamento do lado certo da EMA50
  5. preco sem esticar da EMA21, volume na captura ou no cruzamento
  6. EMA10 e EMA21 se afastando
  7. pelo menos ESPACO_ATR livre ate a proxima resistencia/suporte
  8. BTC H4 nao pode estar contra

Continuacao (sem captura, desligada por padrao: GATILHO_CONTINUACAO): cruzamento EMA10 x EMA21 ou repique rejeitado na
EMA50 nas ultimas JANELA velas, seguido dos itens 3 a 8.
"""
import json
import os
import time

JANELA = 6
FUNDO_LOOKBACK = 20
RVOL_MIN = 1.2
ESTICADO_ATR = 1.0
ESPACO_ATR = 1.0
NIVEL_LOOKBACK = 100
MAX_VELAS_SEGUIDAS = 4
CONTINUACAO = os.getenv("GATILHO_CONTINUACAO", "False").strip().lower() in ("1", "true", "yes", "on")
PIVO = 2
LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gatilho_senior_log.ndjson")


def _rvol(df, i):
    media = float(df["volume"].iloc[max(0, i - 20):i].mean())
    return float(df["volume"].iloc[i]) / media if media > 0 else 0.0


def houve_captura(extremo, fechamento, nivel, direcao):
    """Definicao unica: o pavio atravessa o nivel e a vela fecha de volta."""
    s = 1 if direcao == "LONG" else -1
    return s * (extremo - nivel) < 0 and s * (fechamento - nivel) > 0


def _velas_seguidas(df, s):
    total = 0
    for i in range(len(df) - 1, -1, -1):
        if not s * (float(df["close"].iloc[i]) - float(df["open"].iloc[i])) > 0:
            break
        total += 1
    return total


def _proximo_nivel(df, s, preco):
    """Pivo confirmado mais proximo a frente do preco (resistencia se s=1)."""
    serie = (df["high"] if s == 1 else df["low"]).iloc[-NIVEL_LOOKBACK:] * s
    janela = 2 * PIVO + 1
    pivos = serie[serie == serie.rolling(janela, center=True).max()]
    frente = pivos[pivos > preco * s]
    return float(frente.min()) * s if len(frente) else None


def _confirmar(df, s, gatilho):
    """Condicoes comuns aos dois tipos. Retorna (falha, volume, esticado)."""
    dif = (df["ema10"] - df["ema21"]) * s
    hist, preco, atr = df["macd_hist"], float(df["close"].iloc[-1]), float(df["atr"].iloc[-1])
    esticado = abs(preco - float(df["ema21"].iloc[-1])) / atr
    volume = max(_rvol(df, i) for i in gatilho)
    nivel = _proximo_nivel(df, s, preco)
    falha = None
    if not dif.iloc[-1] > dif.iloc[-2]:
        falha = "medias nao estao se afastando"
    elif not s * float(hist.iloc[-1]) > 0:
        falha = "MACD do lado contrario"
    elif not s * float(hist.iloc[-1]) > s * float(hist.iloc[-2]):
        falha = "MACD nao virou"
    elif not s * (preco - float(df["ema50"].iloc[-1])) > 0:
        falha = "preco do lado errado da EMA50"
    elif esticado > ESTICADO_ATR:
        falha = f"preco esticado ({esticado:.1f} ATR da EMA21)"
    elif _velas_seguidas(df, s) > MAX_VELAS_SEGUIDAS:
        falha = "movimento ja consumido (velas seguidas)"
    elif nivel is None:
        falha = "sem pivo confirmado a frente"
    elif s * (nivel - preco) < ESPACO_ATR * atr:
        falha = f"{'resistencia' if s == 1 else 'suporte'} muito perto ({nivel:.6g})"
    elif volume < RVOL_MIN:
        falha = f"sem volume ({volume:.2f})"
    return falha, volume, esticado


def _cruzamento(dif, desde):
    return next((i for i in range(len(dif) - 1, desde - 1, -1)
                 if dif.iloc[i] > 0 and dif.iloc[i - 1] <= 0), None)


def _rejeicao_ema50(df, s, desde):
    """Vela que foi ate a EMA50 vindo do lado certo e fechou de volta nele."""
    ext = df["low"] if s == 1 else df["high"]
    lado = (df["close"] - df["ema50"]) * s
    return next((i for i in range(len(df) - 1, desde - 1, -1)
                 if s * (float(ext.iloc[i]) - float(df["ema50"].iloc[i])) <= 0
                 and lado.iloc[i] > 0 and lado.iloc[i - 1] > 0), None)


def _reversao(df, s):
    n = len(df)
    close = df["close"]
    ext = df["low"] if s == 1 else df["high"]
    captura = None
    for i in range(n - 1, n - 1 - JANELA, -1):
        ant = ext.iloc[i - FUNDO_LOOKBACK:i]
        nivel = float(ant.min() if s == 1 else ant.max())
        if houve_captura(float(ext.iloc[i]), float(close.iloc[i]), nivel, "LONG" if s == 1 else "SHORT"):
            captura = i
            break
    if captura is None:
        return False, "sem captura de liquidez recente"
    pavio = float(ext.iloc[captura])
    if any(s * (float(close.iloc[i]) - pavio) < 0 for i in range(captura + 1, n)):
        return False, "captura invalidada"

    dif = (df["ema10"] - df["ema21"]) * s
    if not dif.iloc[-1] > 0:
        return False, "EMA10 ainda nao cruzou a 21"
    cruz = _cruzamento(dif, captura + 1)
    if cruz is None:
        return False, "cruzamento nao e posterior a captura"
    falha, volume, esticado = _confirmar(df, s, (captura, cruz))
    if falha:
        return False, falha
    return True, (f"captura ha {n - 1 - captura} vela(s), cruzamento ha {n - 1 - cruz}, "
                  f"MACD virado, volume {volume:.1f}x, {esticado:.1f} ATR da EMA21")


def _continuacao(df, s):
    n = len(df)
    dif = (df["ema10"] - df["ema21"]) * s
    if not dif.iloc[-1] > 0:
        return False, "EMA10 do lado errado da 21"
    cruz = _cruzamento(dif, n - JANELA)
    rej = _rejeicao_ema50(df, s, n - JANELA)
    achados = [i for i in (cruz, rej) if i is not None]
    if not achados:
        return False, "sem cruzamento nem repique recente"
    inicio = max(achados)
    falha, volume, esticado = _confirmar(df, s, (inicio, n - 1))
    if falha:
        return False, falha
    tipo = "repique na EMA50" if inicio == rej else "cruzamento"
    return True, (f"continuacao: {tipo} ha {n - 1 - inicio} vela(s), "
                  f"volume {volume:.1f}x, {esticado:.1f} ATR da EMA21")


def avaliar(df, direcao):
    """df: velas fechadas com ema10/21/50, macd_hist, atr. Retorna (ok, texto)."""
    if direcao not in ("LONG", "SHORT"):
        return False, "sem direcao"
    n = len(df)
    if n < FUNDO_LOOKBACK + JANELA:
        return False, "historico insuficiente"
    s = 1 if direcao == "LONG" else -1

    ok, texto = _reversao(df, s)
    if ok or not CONTINUACAO:
        return ok, texto
    ok_cont, texto_cont = _continuacao(df, s)
    if ok_cont:
        return ok_cont, texto_cont
    return False, f"{texto} | continuacao: {texto_cont}"


def veto_btc(df, direcao):
    """df: BTC H4 fechado. Retorna texto do veto ou None."""
    r, ant = df.iloc[-1], df.iloc[-2]
    s = 1 if direcao == "LONG" else -1
    piorando = s * (r["macd_hist"] - ant["macd_hist"]) < 0
    if piorando and s * (r["close"] - r["ema21"]) < 0:
        return f"BTC H4 contra o {direcao}"
    return None


def checar_btc(obter_df, direcao):
    """Veto do BTC H4; sem conseguir validar, tambem bloqueia."""
    try:
        return veto_btc(obter_df(), direcao)
    except Exception:
        return "BTC H4 nao verificado"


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
