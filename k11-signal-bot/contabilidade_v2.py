"""Contabilidade V2 — RFC_CONTABILIDADE_K12_20261003 (fases M1..M5).

1. Cada realizacao e um EVENTO com `event_id` (idempotencia).
2. Volume restante permanece ABERTO ate um evento de saida real.
3. PnL so muda quando um evento efetivamente acontece.
4. Risco financeiro = posicao * |entrada-stop|/entrada (nunca hardcode).
5. PnL bruto e liquido separados; taxas e funding a parte.
6. Estados: ABERTA -> PARCIAL -> FECHADA (nunca volta atras).
7. Invariantes verificadas antes e depois de cada evento.
"""
from __future__ import annotations

import contextlib
import copy
import json
import logging
import os
import time
from typing import Any, Dict, Iterator, Optional

from config import BOT_DIR, TP1_FRACAO_VOLUME, taxa_pct_padrao

logger = logging.getLogger(__name__)

ARQUIVO_V2 = os.path.join(BOT_DIR, "k11_trades_v2.json")
ESCALA_V2 = 2
ESTADOS = ("ABERTA", "PARCIAL", "FECHADA")
TIPOS_EVENTO = (
    "PARCIAL_TP1", "SAIDA_TP2", "SAIDA_STOP", "SAIDA_BE",
    "SAIDA_TRAILING", "SAIDA_TIMEOUT", "SAIDA_INVALIDADA", "FUNDING",
)
TIPOS_SAI_TUDO = (
    "SAIDA_TP2", "SAIDA_STOP", "SAIDA_BE", "SAIDA_TRAILING",
    "SAIDA_TIMEOUT", "SAIDA_INVALIDADA",
)
_TOLERANCIA = 1e-9
RISCO_FALLBACK_LEGADO = 2.70


class ErroContabilidadeV2(Exception):
    pass


class InvarianteViolada(ErroContabilidadeV2):
    pass


class EventoInvalido(ValueError, ErroContabilidadeV2):
    pass


class DivergenciaEstado(ErroContabilidadeV2):
    pass


def risco_teorico(banca: float, risco_pct: float) -> float:
    return round(float(banca) * float(risco_pct) / 100.0, 2)


def risco_financeiro(entrada: float, stop: float, posicao_usdt: float) -> float:
    entrada = float(entrada)
    stop = float(stop)
    posicao_usdt = float(posicao_usdt)
    if entrada <= 0 or stop <= 0 or posicao_usdt <= 0:
        return 0.0
    return round(posicao_usdt * abs(entrada - stop) / entrada, 6)


def risco_para_pnl(trade: Dict[str, Any]) -> float:
    """Fallback M5: persistido -> recalculo -> teorico -> 2.70 (legado)."""
    v = trade.get("risco_financeiro_usdt")
    if isinstance(v, (int, float)) and v > 0:
        return float(v)
    recalculado = risco_financeiro(
        trade.get("entrada", 0), trade.get("stop", 0), trade.get("posicao_usdt", 0)
    )
    if recalculado > 0:
        return recalculado
    banca = trade.get("banca_no_momento")
    pct = trade.get("risco_pct_aplicado")
    if isinstance(banca, (int, float)) and isinstance(pct, (int, float)) and banca > 0 and pct > 0:
        return risco_teorico(banca, pct)
    return RISCO_FALLBACK_LEGADO


def fator_volume(tipo: str, frac_tp1: Optional[float] = None) -> float:
    if tipo == "TP1":
        return float(TP1_FRACAO_VOLUME if frac_tp1 is None else frac_tp1)
    return 1.0


def pnl_fechamento(trade: Dict[str, Any], rr: float, tipo: str,
                   frac_tp1: Optional[float] = None) -> float:
    return round(float(rr) * risco_para_pnl(trade) * fator_volume(tipo, frac_tp1), 2)


def taxa_pct_do(trade: Dict[str, Any]) -> float:
    """Taxa POR LADO do registro; `taxa_pct` ausente -> padrao da exchange."""
    valor = trade.get("taxa_pct")
    if isinstance(valor, (int, float)) and float(valor) >= 0:
        return float(valor)
    return float(taxa_pct_padrao())


def posicao_usdt_de(trade: Dict[str, Any]) -> float:
    """Notional de abertura; sem `posicao_usdt` deriva do risco persistido."""
    valor = trade.get("posicao_usdt")
    if isinstance(valor, (int, float)) and float(valor) > 0:
        return float(valor)
    entrada = float(trade.get("entrada") or 0)
    stop = float(trade.get("stop") or 0)
    risco = trade.get("risco_financeiro_usdt")
    if entrada > 0 and stop > 0 and abs(entrada - stop) > 0:
        if isinstance(risco, (int, float)) and risco > 0:
            return round(float(risco) * entrada / abs(entrada - stop), 12)
    return 0.0


def _preco_da_perna(trade: Dict[str, Any], rr: float) -> float:
    """Preco de saida reconstruido do R da perna (entrada +/- rr * |e-s|)."""
    entrada = float(trade.get("entrada") or 0)
    stop = float(trade.get("stop") or 0)
    sinal = -1.0 if trade.get("direcao") == "SHORT" else 1.0
    return round(entrada + sinal * float(rr) * abs(entrada - stop), 12)


def taxa_pct_saida_do(trade: Dict[str, Any]) -> float:
    """Taxa por lado do lado de SAÍDA.

    Pre-deploy: quando o perfil real (maker/taker) foi detectado no
    fechamento, `taxa_pct_saida` traz a taxa da config correspondente;
    sem isso, usa a taxa congelada na abertura (comportamento antigo —
    registros legados nao mudam)."""
    v = trade.get("taxa_pct_saida")
    if isinstance(v, (int, float)) and v > 0:
        return float(v)
    return taxa_pct_do(trade)


def taxas_trade(trade: Dict[str, Any]) -> float:
    """Taxa total paga pelo trade (entrada integral + saidas realizadas).

    Snapshot puro e idempotente: recalculado a cada evento, nunca acumula em
    duplicidade. ABERTO so tem a entrada; apos o TP1 entra a perna de 30%;
    fechado entra a perna restante. Registros legados com `resultado=TP1`
    (100% realizado, sem `tp1_atingido`) viram uma unica perna de saida.
    Entrada usa a taxa congelada no abertura; saidas usam `taxa_pct_saida`
    (perfil real) quando existir.
    """
    taxa = taxa_pct_do(trade)
    taxa_saida = taxa_pct_saida_do(trade)
    posicao = posicao_usdt_de(trade)
    entrada = float(trade.get("entrada") or 0)
    if taxa <= 0 or posicao <= 0 or entrada <= 0:
        return 0.0
    qtd = posicao / entrada
    frac_tp1 = fator_volume("TP1")
    r_final = trade.get("r_obtido")
    perna_tp1 = (
        trade.get("tp1_atingido")
        and trade.get("parcial_tp1_r") is not None
        and trade.get("tp1")
    )
    total = taxa * posicao
    if perna_tp1:
        total += taxa_saida * qtd * frac_tp1 * float(trade["tp1"])
        frac_rest = 1.0 - frac_tp1
        if r_final is not None and frac_rest > 0:
            rr_rest = (float(r_final) - float(trade["parcial_tp1_r"])) / frac_rest
            total += taxa_saida * qtd * frac_rest * _preco_da_perna(trade, rr_rest)
    elif r_final is not None:
        total += taxa_saida * qtd * _preco_da_perna(trade, float(r_final))
    return round(total, 12)


def pnl_liq_do(trade: Dict[str, Any]) -> Optional[float]:
    """PnL liquido publicado. Usa o valor persistido quando existe; para
    registros anteriores a esta RFC calcula on-the-fly (D2 — sem regravar)."""
    if trade.get("pnl_liq_usdt") is not None:
        return float(trade["pnl_liq_usdt"])
    bruto = trade.get("pnl_usdt")
    if bruto is None:
        return None
    return round(float(bruto) - taxas_trade(trade), 2)


def _sinal(direcao: str) -> float:
    if direcao == "LONG":
        return 1.0
    if direcao == "SHORT":
        return -1.0
    raise EventoInvalido(f"direcao invalida: {direcao!r}")


def verificar_invariantes(trade: Dict[str, Any]) -> None:
    eventos = trade.get("eventos") or []
    ids = [e.get("event_id") for e in eventos]
    if len(ids) != len(set(ids)):
        raise InvarianteViolada("1: event_id duplicado")
    soma_bruto = round(sum(float(e.get("pnl_bruto", 0.0)) for e in eventos), 12)
    if soma_bruto != round(float(trade.get("pnl_bruto_usdt", 0.0)), 12):
        raise InvarianteViolada("2: soma(pnl_bruto) != pnl_bruto_usdt")
    soma_taxas = round(sum(float(e.get("taxas", 0.0)) for e in eventos), 12)
    if soma_taxas != round(float(trade.get("fees_usdt", 0.0)), 12):
        raise InvarianteViolada("3: soma(taxas) != fees_usdt")
    soma_funding = round(sum(float(e.get("funding", 0.0)) for e in eventos), 12)
    if soma_funding != round(float(trade.get("funding_usdt", 0.0)), 12):
        raise InvarianteViolada("4: soma(funding) != funding_usdt")
    soma_qtd = round(
        sum(float(e.get("quantidade", 0.0)) for e in eventos)
        + float(trade.get("volume_aberto_qtd", 0.0)), 12
    )
    if abs(soma_qtd - float(trade.get("qtd_inicial", 0.0))) > 1e-6:
        raise InvarianteViolada("5: realizada + aberta != qtd_inicial")
    estado = trade.get("estado")
    if estado not in ESTADOS:
        raise InvarianteViolada(f"6: estado invalido {estado!r}")
    aberto = float(trade.get("volume_aberto_qtd", 0.0))
    if estado == "FECHADA" and aberto > _TOLERANCIA:
        raise InvarianteViolada("7: FECHADA com volume aberto")
    if estado == "PARCIAL" and aberto <= _TOLERANCIA:
        raise InvarianteViolada("8: PARCIAL sem volume aberto")


def abrir_trade(
    trade_id: Any,
    direcao: str,
    entrada: float,
    stop: float,
    posicao_usdt: float,
    taxa_pct: float = 0.0,
    risco_financeiro_usdt: Optional[float] = None,
    banca_no_momento: Optional[float] = None,
    risco_pct_aplicado: Optional[float] = None,
    symbol: Optional[str] = None,
    tp1: Optional[float] = None,
    tp2: Optional[float] = None,
    origem: str = "OBSERVADO",
    ts: Optional[float] = None,
) -> Dict[str, Any]:
    if direcao not in ("LONG", "SHORT"):
        raise EventoInvalido(f"direcao invalida: {direcao!r}")
    entrada = float(entrada)
    if entrada <= 0:
        raise EventoInvalido("entrada deve ser > 0")
    qtd = round(float(posicao_usdt) / entrada, 12)
    risco = float(
        risco_financeiro_usdt
        if risco_financeiro_usdt is not None
        else risco_financeiro(entrada, stop, posicao_usdt)
    )
    estado = {
        "escala_v": ESCALA_V2,
        "trade_id": trade_id,
        "symbol": symbol,
        "direcao": direcao,
        "entrada": entrada,
        "stop": float(stop),
        "tp1": float(tp1) if tp1 else None,
        "tp2": float(tp2) if tp2 else None,
        "posicao_inicial_usdt": float(posicao_usdt),
        "volume_aberto_qtd": qtd,
        "qtd_inicial": qtd,
        "risco_financeiro_usdt": risco,
        "risco_teorico_usdt": (
            risco_teorico(banca_no_momento, risco_pct_aplicado)
            if banca_no_momento and risco_pct_aplicado else None
        ),
        "banca_no_momento": float(banca_no_momento) if banca_no_momento else None,
        "risco_pct_aplicado": float(risco_pct_aplicado) if risco_pct_aplicado else None,
        "taxa_pct": float(taxa_pct),
        "taxa_entrada_total_usdt": round(float(taxa_pct) * entrada * qtd, 12),
        "eventos": [],
        "pnl_bruto_usdt": 0.0,
        "fees_usdt": 0.0,
        "funding_usdt": 0.0,
        "estado": "ABERTA",
        "origem": origem,
        "criado_ts": ts if ts is not None else time.time(),
    }
    verificar_invariantes(estado)
    return estado


def aplicar_evento(trade: Dict[str, Any], evento: Dict[str, Any]) -> bool:
    """Aplica o evento no proprio dicionario. True=aplicou; False=jah existe."""
    event_id = evento.get("event_id")
    if not event_id:
        raise EventoInvalido("evento sem event_id (obrigatorio para idempotencia)")
    if any(e.get("event_id") == event_id for e in trade.get("eventos", [])):
        return False
    tipo = evento.get("tipo")
    if tipo not in TIPOS_EVENTO:
        raise EventoInvalido(f"tipo de evento invalido: {tipo!r}")

    trabalho = copy.deepcopy(trade)
    verificar_invariantes(trabalho)
    if trabalho["estado"] == "FECHADA" and tipo != "FUNDING":
        raise EventoInvalido("trade ja FECHADA — evento de realizacao rejeitado")

    if tipo == "FUNDING":
        valor = float(evento.get("valor", 0.0))
        trabalho["funding_usdt"] = round(trabalho["funding_usdt"] + valor, 12)
        trabalho["eventos"].append({
            "event_id": event_id, "tipo": tipo, "preco": None,
            "quantidade": 0.0, "pnl_bruto": 0.0, "taxas": 0.0,
            "funding": valor, "ts": evento.get("ts"),
        })
    else:
        preco = float(evento.get("preco", 0.0) or 0.0)
        qtd = float(evento.get("quantidade", 0.0) or 0.0)
        if preco <= 0:
            raise EventoInvalido("evento de realizacao exige preco > 0")
        if qtd <= 0:
            raise EventoInvalido("evento de realizacao exige quantidade > 0")
        if qtd > trabalho["volume_aberto_qtd"] + _TOLERANCIA:
            raise EventoInvalido(
                f"quantidade {qtd} maior que volume aberto {trabalho['volume_aberto_qtd']}"
            )
        if tipo in TIPOS_SAI_TUDO and abs(qtd - trabalho["volume_aberto_qtd"]) > 1e-6:
            raise EventoInvalido(
                f"{tipo} deve encerrar todo o volume restante "
                f"({trabalho['volume_aberto_qtd']})"
            )
        sinal = _sinal(trabalho["direcao"])
        pnl_bruto = round(sinal * (preco - trabalho["entrada"]) * qtd, 12)
        taxa_entrada = round(
            trabalho["taxa_entrada_total_usdt"] * (qtd / trabalho["qtd_inicial"]), 12
        ) if trabalho["qtd_inicial"] else 0.0
        taxa_saida = evento.get("taxa_saida_usdt")
        taxa_saida = (
            round(float(trabalho["taxa_pct"]) * preco * qtd, 12)
            if taxa_saida is None else float(taxa_saida)
        )
        taxas = round(taxa_entrada + taxa_saida, 12)
        trabalho["pnl_bruto_usdt"] = round(trabalho["pnl_bruto_usdt"] + pnl_bruto, 12)
        trabalho["fees_usdt"] = round(trabalho["fees_usdt"] + taxas, 12)
        trabalho["volume_aberto_qtd"] = round(trabalho["volume_aberto_qtd"] - qtd, 12)
        if trabalho["volume_aberto_qtd"] <= _TOLERANCIA:
            trabalho["volume_aberto_qtd"] = 0.0
            trabalho["estado"] = "FECHADA"
        else:
            trabalho["estado"] = "PARCIAL"
        trabalho["eventos"].append({
            "event_id": event_id, "tipo": tipo, "preco": preco,
            "quantidade": qtd, "pnl_bruto": pnl_bruto, "taxas": taxas,
            "funding": 0.0, "ts": evento.get("ts"),
        })

    verificar_invariantes(trabalho)
    trade.clear()
    trade.update(trabalho)
    return True


def consolidar(trade: Dict[str, Any]) -> Dict[str, Any]:
    pnl_liq = round(
        trade["pnl_bruto_usdt"] - trade["fees_usdt"] + trade["funding_usdt"], 12
    )
    risco = trade["risco_financeiro_usdt"]
    return {
        "trade_id": trade["trade_id"],
        "estado": trade["estado"],
        "qtd_inicial": trade["qtd_inicial"],
        "qtd_realizada": round(trade["qtd_inicial"] - trade["volume_aberto_qtd"], 12),
        "volume_aberto_qtd": trade["volume_aberto_qtd"],
        "risco_financeiro_usdt": risco,
        "pnl_bruto_usdt": trade["pnl_bruto_usdt"],
        "fees_usdt": trade["fees_usdt"],
        "funding_usdt": trade["funding_usdt"],
        "pnl_liq_usdt": pnl_liq,
        "r_bruto": round(trade["pnl_bruto_usdt"] / risco, 6) if risco > 0 else None,
        "r_liq": round(pnl_liq / risco, 6) if risco > 0 else None,
        "n_eventos": len(trade["eventos"]),
        "eventos": list(trade["eventos"]),
    }


def registrar_saida_restante(
    trade: Dict[str, Any], event_id: str, tipo: str, preco: float
) -> bool:
    if tipo not in TIPOS_SAI_TUDO:
        raise EventoInvalido(f"tipo invalido para saida de restante: {tipo!r}")
    return aplicar_evento(trade, {
        "event_id": event_id, "tipo": tipo, "preco": preco,
        "quantidade": trade["volume_aberto_qtd"],
    })


class StoreV2:
    """Livro V2: escrita atomica, lock de arquivo e deteccao de divergencia."""

    def __init__(self, caminho: str = ARQUIVO_V2, lock_timeout: float = 10.0,
                 lock_stale: float = 60.0):
        self.caminho = caminho
        self.lock_path = caminho + ".lock"
        self.lock_timeout = float(lock_timeout)
        self.lock_stale = float(lock_stale)

    def carregar(self) -> Dict[str, Any]:
        if not os.path.exists(self.caminho):
            return {}
        try:
            with open(self.caminho, encoding="utf-8") as f:
                dados = json.load(f)
        except Exception as e:
            logger.warning(f"livro V2 ilegivel ({self.caminho}): {e}")
            return {}
        if isinstance(dados, dict) and isinstance(dados.get("trades"), dict):
            return dados["trades"]
        if isinstance(dados, list):
            return {str(t.get("trade_id")): t for t in dados}
        return {}

    def salvar(self, trades: Dict[str, Any]) -> None:
        tmp = f"{self.caminho}.{os.getpid()}.tmp"
        payload = {"escala_v": ESCALA_V2, "trades": trades}
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False, default=str)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.caminho)

    @contextlib.contextmanager
    def _lock(self) -> Iterator[None]:
        prazo = time.time() + self.lock_timeout
        while True:
            try:
                fd = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(fd, str(os.getpid()).encode("ascii"))
                finally:
                    os.close(fd)
                break
            except FileExistsError:
                if time.time() > prazo:
                    try:
                        idade = time.time() - os.path.getmtime(self.lock_path)
                        if idade > self.lock_stale:
                            os.unlink(self.lock_path)
                            continue
                    except OSError:
                        pass
                    raise ErroContabilidadeV2(
                        f"lock ocupado ha mais de {self.lock_timeout}s: {self.lock_path}"
                    )
                time.sleep(0.02)
        try:
            yield
        finally:
            try:
                os.unlink(self.lock_path)
            except OSError:
                pass

    def abrir(self, trade_v2: Dict[str, Any]) -> Dict[str, Any]:
        """Grava a abertura se ainda nao existir (idempotente por trade_id)."""
        chave = str(trade_v2["trade_id"])
        with self._lock():
            trades = self.carregar()
            if chave in trades:
                return trades[chave]
            verificar_invariantes(trade_v2)
            trades[chave] = trade_v2
            self.salvar(trades)
            return trade_v2

    def aplicar(self, trade_id: Any, evento: Dict[str, Any],
                estado_esperado: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Le-modifica-grava sob lock. `estado_esperado` detecta divergencia
        entre o estado em memoria do chamador e o persistido em disco."""
        chave = str(trade_id)
        with self._lock():
            trades = self.carregar()
            if chave not in trades:
                raise ErroContabilidadeV2(f"trade_id {chave} nao existe no livro V2")
            persistido = trades[chave]
            if estado_esperado is not None:
                copia = copy.deepcopy(persistido)
                copia.pop("criado_ts", None)
                esperado = copy.deepcopy(estado_esperado)
                esperado.pop("criado_ts", None)
                if copia != esperado:
                    raise DivergenciaEstado(
                        f"estado em memoria difere do persistido para {chave}"
                    )
            aplicou = aplicar_evento(persistido, evento)
            trades[chave] = persistido
            self.salvar(trades)
            return {"aplicou": aplicou, "trade": persistido}
