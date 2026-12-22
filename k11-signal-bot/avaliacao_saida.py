"""Avaliação de saída por faixa de candle — K12.

Por que existe: o monitor legado compara `ticker.last` uma vez por ciclo.
Um toque de stop/TP que acontece e reverte entre dois polls é perdido e o
livro chega a registrar "TP1" num trade cujo stop real já tinha sido
rompido. Aqui o toque é detectado no RANGE das velas JÁ FECHADAS, sem usar
a vela em formação (nada de look-ahead) e sem depender do preço atual.

Cruzamento (não confundir com "o máximo passou do nível")
    O nível só conta como atravessado se ele estava do lado errado da
    referência (mín/máx da abertura combinada com o fechamento da vela
    anterior) e foi alcançado pelo extremo da vela. Assim um gap não vira
    toque "sem passagem" e um gap-fill não é perdido.

Ordem dentro de um mesmo candle
    - Cruzamento de baixo pra cima (alvo): aplicado em ordem crescente de
      preço — para chegar no TP2 o preço atravessa o TP1 antes.
    - Cruzamento de cima pra baixo (stop/BE): aplicado em ordem
      decrescente de preço — a queda atravessa o nível mais próximo antes.
    - Favorável e adverso no MESMO candle não tem ordem conhecida:
      aplica o PIOR resultado (não se declara vitória que não dá pra
      provar). É o caso que o monitor de ticker nunca enxergava.

Níveis são sempre os VIGENTES no momento da avaliação (stop_efetivo já
considera BE/trailing ativo); a ativação do BE em si continua sendo
responsabilidade de `trade_tracker.verificar_gestao_avancada`.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

TF_MS = {
    "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000,
    "30m": 1_800_000, "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000,
    "12h": 43_200_000, "1d": 86_400_000,
}
TF_PADRAO_MS = 1_800_000

Evento = Tuple[str, float]


def tf_ms(tf: Optional[str]) -> int:
    return TF_MS.get(str(tf or "").strip().lower(), TF_PADRAO_MS)


def velas_fechadas(
    velas: Sequence[Sequence[float]],
    av_s: float,
    tfms: int,
    agora_ms: float,
) -> List[Tuple[Sequence[float], Optional[float]]]:
    """Velas elegíveis em ordem, cada uma com o fechamento da anterior.

    Elegível = já fechou (`ts + tf <= agora`) e termina DEPOIS do marco de
    avaliação (`ts + tf > av_s`). O marco inicial é a entrada, então a vela
    em que o preço de entrada foi fechado fica de fora; no ciclo seguinte o
    marco vira o ts da última vela avaliada e ela é reavaliada (eventos já
    aplicados são idempotentes), sem buraco entre ciclos.
    """
    out: List[Tuple[Sequence[float], Optional[float]]] = []
    ref: Optional[float] = None
    av_ms = float(av_s) * 1000.0
    for v in velas:
        ts = float(v[0])
        fechou = ts + tfms <= agora_ms
        if fechou and ts + tfms > av_ms:
            out.append((v, ref))
        if fechou:
            ref = float(v[4])
    return out


def eventos_do_candle(
    vela: Sequence[float],
    ref_close: Optional[float],
    direcao: str,
    niveis: Dict[str, Any],
) -> List[Evento]:
    """Eventos que este candle fechado dispara, em ordem de aplicação.

    `niveis` (ver `trade_tracker._niveis`): entrada, risco, tp1, tp2, stop,
    stop_efetivo, be, stop_trail, ja_be, tp1_atingido.
    """
    if direcao not in ("LONG", "SHORT"):
        return []
    o = float(vela[1])
    h = float(vela[2])
    l = float(vela[3])
    ref = o if ref_close is None else float(ref_close)
    ref_min = min(o, ref)
    ref_max = max(o, ref)
    long_ = direcao == "LONG"

    entrada = float(niveis["entrada"])
    risco = float(niveis["risco"])

    def cruzou_desc(nivel: Optional[float]) -> bool:
        return bool(nivel) and nivel > 0 and ref_max > nivel >= l

    def cruzou_asc(nivel: Optional[float]) -> bool:
        return bool(nivel) and nivel > 0 and ref_min < nivel <= h

    def alvo(nivel):   # direção do alvo depende da direção do trade
        return cruzou_asc(nivel) if long_ else cruzou_desc(nivel)

    def stop(nivel):   # direção do stop é sempre a adversa
        return cruzou_desc(nivel) if long_ else cruzou_asc(nivel)

    fav: List[Evento] = []
    adv: List[Evento] = []
    if risco > 0:
        ja_tp1 = bool(niveis.get("tp1_atingido"))
        cruzou_tp1 = False if ja_tp1 else alvo(niveis.get("tp1"))
        if cruzou_tp1:
            rr = round(abs(float(niveis["tp1"]) - entrada) / risco, 2)
            fav.append((abs(float(niveis["tp1"]) - entrada), "TP1", rr))
        # O runner só existe depois do TP1 — no mesmo candle isso é válido
        # porque o preço atravessa o TP1 antes de chegar no TP2.
        if alvo(niveis.get("tp2")) and (ja_tp1 or cruzou_tp1):
            rr = round(abs(float(niveis["tp2"]) - entrada) / risco, 2)
            fav.append((abs(float(niveis["tp2"]) - entrada), "TP2", rr))

        ja_be = bool(niveis.get("ja_be"))
        stop_efetivo = float(niveis.get("stop_efetivo") or 0)
        trailou = (
            ja_be
            and bool(niveis.get("stop_trail"))
            and stop_efetivo > 0
            and ((stop_efetivo > float(niveis["stop"])) if long_
                 else (stop_efetivo < float(niveis["stop"])))
        )
        if stop(stop_efetivo):
            rr = -1.0
            if trailou:
                rr = round(
                    ((stop_efetivo - entrada) if long_
                     else (entrada - stop_efetivo)) / risco, 2
                )
            adv.append((abs(stop_efetivo - entrada), "TRAIL" if trailou else "STOP", rr))
        be = float(niveis.get("be") or 0)
        be_alcancavel = (
            ja_be and be > 0
            and ((be > stop_efetivo) if long_ else (be < stop_efetivo))
        )
        if be_alcancavel and stop(be):
            adv.append((abs(be - entrada), "BE", 0.0))

    if fav and adv:
        # Ordem desconhecida no mesmo candle → pior resultado (empate:
        # fica o adverso).
        pior = min(fav + adv, key=lambda e: (e[2], e[1] in ("TP1", "TP2")))
        return [(pior[1], pior[2])]
    if fav:
        fav.sort(key=lambda e: e[0])
        return [(e[1], e[2]) for e in fav]
    if adv:
        adv.sort(key=lambda e: e[0])
        return [(e[1], e[2]) for e in adv]
    return []
