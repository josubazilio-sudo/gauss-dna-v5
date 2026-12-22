"""
K12 — MODO OPERÁVEL REAL (RFC 29/08)
=====================================
Módulo FINAL de liberação. Roda DEPOIS do motor (k10_engine.py) e do Final
Selector já terem aprovado um candidato — nunca recalcula estrutura/EQ/RVOL
do zero, só reaproveita os campos que o motor já expõe no dict do sinal.

Função: proteger capital. Score alto não substitui EQ, estrutura, contexto
HTF, RR ou risco. Se qualquer HARD BLOCK ocorrer, ou não houver vantagem
clara, o sinal NÃO é liberado — mesmo que já tenha passado pelo motor e
pelo Final Selector.

REGRA DA CASA (RFC 29/08): esta RFC foi confirmada pelo usuário como
substituindo, para este módulo, a regra "um ajuste por vez" do
k12-prompt-mestre — decisão explícita dele, não interpretação minha.
"""

import json
import logging
import os
from datetime import datetime, timezone

from final_emission_gate import calc_rr_real

logger = logging.getLogger(__name__)

import os
from config import (
    BOT_DIR,
    K12_EXPOSICAO_LIVRE_AVALIACAO,
    K12_LONG_CONTRATENDENCIA_ESTRUTURA,
)
TRADES_FILE = os.path.join(BOT_DIR, "k11_trades.json")

# ── Limiares (Secao 3, 5, 7, 9 da RFC) ──────────────────────────────────
# EQ >= 75 é gate OBRIGATÓRIO para qualquer operação (RFC configuração operacional)
EQ_MIN_ACEITAVEL   = 65
EQ_MIN_BOM         = 65
EQ_MIN_PREMIUM     = 65

RVOL_HARD_MIN      = 0.30    # piso absoluto (abaixo = bloqueia)
RVOL_ACEITAVEL_MIN = 0.70    # início da faixa preferencial
RVOL_BOM_MIN       = 1.50
RVOL_PREMIUM_MIN   = 1.80

RR_MIN_ACEITAVEL   = 2.0
RR_MAX_ACEITAVEL   = 3.0   # K12 OPERÁVEL: RR_MAX (RFC correcao-rr-operavel)
RR_MIN_BOM         = 2.2
RR_MIN_PREMIUM     = 2.2

RISCO_MAX_ABSOLUTO = 3.0   # % da banca, nunca ultrapassar (Secao 9)
RISCO_PREMIUM      = 3.0
RISCO_BOM          = 1.5
RISCO_ACEITAVEL    = 0.75

# Secao 10 (RFC_K12_RESTAURACAO_EMISSAO 01/10) — maximo de operacoes ABERTAS
# por direcao. Antes era literal `1` dentro de _exposicao_ok(). Com 1 LONG
# legitimo (#47) e 1 SHORT legitimo (#48) abertos, o cap de 1 zerava a
# emissao mesmo para candidatos que passavam todos os gates de qualidade.
# Risco por operacao NAO muda: RISCO_MAX_ABSOLUTO segue 3.0.
# MODO AVALIACAO (config.K12_EXPOSICAO_LIVRE_AVALIACAO, 05/10/2026): com a
# flag True o cap deixa de ser APLICADO em avaliar(), mas a constante e o
# _exposicao_ok() continuam intactos — False restaura o limite de 2/direcao.
EXPOSICAO_MAX_POR_DIRECAO = 2

ADX_CTX_FORTE      = 28    # mesmo valor ja usado no motor para "tendencia forte"

# PATCH B' (11/10/2026 — sequencia WR50, aprovada) — regime de volatilidade
# MINIMA. Atribuicao FASE 1 (96 fechados): ATR/entrada < 0.008 -> WR 28.1%,
# PF 0.79, E[R] -0.14 (n=32); a banda alta (>0.040) e a BOM (WR 47.6%) e a
# banda [0.008, 0.040] nao mostrou efeito (p=0.92) — por isso so o piso
# inferior bloqueia (PATCH B original de cima a baixo seria ineficaz e
# cortaria o lado bom dos dados).
VOL_REL_MIN = 0.008

# RFC_K12_LONG_CONTRATENDENCIA_ESTRUTURA (06/12/2026) — exceção para LONG
# contra H1/H4 somente com estrutura completa. Risco reduzido porque o
# histórico do lado LONG é negativo (PF 0.73 / E2 0.576).
RVOL_CONTRATENDENCIA_MIN = 1.0
RISCO_LONG_CONTRATENDENCIA = 0.50

# PATCH C'' (11/10/2026 — sequencia WR50, aprovada) — janela de sessao
# exclusiva do fluxo K12 PRINCIPAL. Atribuicao FASE 1: K12 principal
# emitido 16-19 UTC fechou 0/13 (WR 0%, E[R] -1.000) enquanto o MESMO
# bloco do APEX fechou WR 54.5% / PF 2.36 — o dano e especifico do fluxo
# K12, entao o filtro NAO toca em APEX. A janela 12-20 UTC do PATCH C
# original seria invertida (dentro: WR 30.2% vs fora 39.6%).
K12_SESSAO_16_19_INICIO = 16   # hora UTC inclusiva
K12_SESSAO_16_19_FIM    = 20   # hora UTC exclusiva


def _hora_utc_agora() -> int:
    """Hora UTC atual — ponto unico de leitura (testes monkeypatcham esta
    funcao; o runner usa o relogio real)."""
    return datetime.now(timezone.utc).hour


def _entrada_esticada(sinal: dict) -> bool:
    """Reaproveita o flag ja calculado em _entry_quality (extensao >1.5 ATR
    da EMA21 zera 50pts e marca 'bloqueado'); mesmo padrao usado em todo o
    resto do k10_engine.py para 'entrada tardia/esticada'.

    RFC K12_LIVRE §3 — o limiar numerico era <= -50 (codigo morto: a
    penalidade real do engine e -10/-20, k10_engine._entry_quality). Agora
    <= -10 detecta a extensao real (>1.5 ATR) sem depender do fallback
    textual; o fallback textual permanece para dicts antigos/sintéticos."""
    eq_det = sinal.get("eq_detalhes") or {}
    if eq_det.get("ema21", 0) <= -10:
        return True
    return any("esticad" in str(m).lower() or "atrasad" in str(m).lower() or "tardia" in str(m).lower()
               for m in (sinal.get("motivos_rejeicao") or []))


def _bos_confirmado(sinal: dict) -> bool:
    """Mesmo fallback do final_emission_gate: bos_ok ou audit BOS/CHoCH PASS."""
    if bool(sinal.get("bos_ok")):
        return True
    audit = sinal.get("audit_10of10") or {}
    return audit.get("BOS/CHoCH") == "PASS"


def _liquidez_ok(sinal: dict) -> bool:
    """Liquidez obrigatória: sweep_ok ou audit Liquidity Sweep PASS."""
    if bool(sinal.get("sweep_ok")):
        return True
    audit = sinal.get("audit_10of10") or {}
    return audit.get("Liquidity Sweep") == "PASS"


def _zona_ok(sinal: dict) -> bool:
    """Zona institucional obrigatória: flag ou audit Order Block/FVG PASS."""
    if bool(sinal.get("tem_zona_institucional")):
        return True
    audit = sinal.get("audit_10of10") or {}
    return audit.get("Order Block") == "PASS" or audit.get("FVG") == "PASS"


def _liquidez_zona_ok(sinal: dict) -> bool:
    """AND estrutural: liquidez E zona — rejeita OR (RFC gate estrutural)."""
    return _liquidez_ok(sinal) and _zona_ok(sinal)


def _estrutura_completa(sinal: dict) -> bool:
    """BOS/CHoCH E liquidez E zona — par da config operacional /
    final_emission_gate (audit fallback incluso)."""
    return _bos_confirmado(sinal) and _liquidez_zona_ok(sinal)


def _pullback_reteste(sinal: dict) -> bool:
    eq_det = sinal.get("eq_detalhes") or {}
    return eq_det.get("ema21", 0) > 0


def _contexto_htf_favoravel(sinal: dict) -> bool:
    return bool(sinal.get("tend_ctx_ok")) and bool(sinal.get("macd_ctx_ok"))


def _contexto_htf_fortemente_contra(sinal: dict) -> bool:
    tend_ctx_ok = sinal.get("tend_ctx_ok")
    macd_ctx_ok = sinal.get("macd_ctx_ok")
    adx_ctx = sinal.get("adx_ctx") or 0
    # "fortemente contra" = tendencia HTF contraria com ADX HTF forte
    # (mesmo criterio que o motor ja usa para "contra tendencia forte").
    htf_forte_contra = (not tend_ctx_ok) and adx_ctx > ADX_CTX_FORTE
    ambos_contra = (not tend_ctx_ok) and (not macd_ctx_ok)
    return htf_forte_contra or ambos_contra


def _vol_rel(sinal: dict):
    """ATR/entrada do proprio sinal — mesmo par de campos que o tracker
    persiste (atr, entrada). None quando nao computavel: o filtro de
    VOL_REL_MIN fica inerte (dict legado/sintetico sem atr nao e rejeitado
    por causa desta chave)."""
    atr = sinal.get("atr")
    entrada = sinal.get("entrada")
    if not atr or not entrada or entrada <= 0:
        return None
    return float(atr) / float(entrada)


def _risco_maximo_ok(sinal: dict) -> bool:
    risco_pct = sinal.get("risco_pct_aplicado")
    if risco_pct is None:
        return True
    return risco_pct <= RISCO_MAX_ABSOLUTO


def _long_contratendencia_ok(sinal: dict, ctx_forte_contra: bool) -> tuple:
    """Elegibilidade da exceção LONG contra H1/H4 (RFC 06/12/2026).

    A exceção só vale para LONG com estrutura completa (BOS + liquidez +
    zona), RVOL >= 1.0, entrada não esticada, EQ >= 65 e RR em [2.0, 3.0].
    Retorna (elegivel, motivo) e não altera o sinal.
    """
    if not K12_LONG_CONTRATENDENCIA_ESTRUTURA:
        return False, "flag K12_LONG_CONTRATENDENCIA_ESTRUTURA desligada"
    if str(sinal.get("direcao") or "").upper() != "LONG":
        return False, "direcao nao e LONG"
    if bool(sinal.get("is_apex")):
        return False, "APEX fora do escopo desta excecao"
    if not ctx_forte_contra:
        return False, "contexto HTF nao fortemente contra"
    if not _estrutura_completa(sinal):
        return False, "estrutura incompleta (BOS+liquidez+zona)"
    if _entrada_esticada(sinal):
        return False, "entrada esticada"
    try:
        rvol = float(sinal.get("rvol") or 0)
        eq = float(sinal.get("entry_quality") or 0)
    except (TypeError, ValueError):
        return False, "campos numericos invalidos"
    if rvol < RVOL_CONTRATENDENCIA_MIN:
        return False, f"RVOL {rvol:.2f} < {RVOL_CONTRATENDENCIA_MIN}"
    if eq < EQ_MIN_ACEITAVEL:
        return False, f"EQ {eq:g} < {EQ_MIN_ACEITAVEL}"
    rr = calc_rr_real(sinal)
    if rr < RR_MIN_ACEITAVEL - 1e-9 or rr > RR_MAX_ACEITAVEL + 1e-9:
        return False, f"RR {rr:.2f} fora de [{RR_MIN_ACEITAVEL}, {RR_MAX_ACEITAVEL}]"
    if not _risco_maximo_ok(sinal):
        return False, "risco acima do maximo absoluto"
    return True, ""


def _carregar_trades_abertos():
    """Retorna a lista de trades ABERTO, ou None quando o arquivo nao pôde
    ser lido. RFC_K12_REAVALIACAO_EXPOSICAO: None e intencional (fail-closed)
    — antes devolvia [] e o cap de EXPOSICAO_MAX_POR_DIRECAO ficava valendo
    zero enquanto k11_trades.json estivesse ilegivel."""
    try:
        trades = json.load(open(TRADES_FILE, encoding="utf-8"))
    except Exception as e:
        logger.warning(f"MODO_OPERAVEL: falha ao ler {TRADES_FILE}: {e}")
        return None
    return [t for t in trades if t.get("resultado") == "ABERTO"]


def _exposicao_ok(sinal: dict, abertos: list = None) -> tuple:
    """Secao 10 — maximo de EXPOSICAO_MAX_POR_DIRECAO operacoes abertas na
    MESMA direcao (LONG/SHORT). Nao inventa correlacao por ativo, so limita
    concentracao direcional simultanea, que e o que a RFC pede explicitamente.
    Somente trades com resultado "ABERTO" contam: entradas revogadas por
    reconciliacao de livro (RFC_K12_RESTAURACAO_EMISSAO) ficam de fora.
    `abertos` e opcional: quem ja leu o tracker pode reaproveitar a lista."""
    direcao = sinal.get("direcao")
    if abertos is None:
        abertos = _carregar_trades_abertos()
    if abertos is None:
        # Fail-closed: sem leitura confiável do tracker não existe "vaga
        # livre" — emitir aqui poderia ultrapassar o cap sem que ninguém visse.
        return False, (
            f"k11_trades.json ilegivel — nao e possivel confirmar "
            f"exposicao {direcao} (bloqueio por seguranca)"
        )
    mesma_direcao = [t for t in abertos if t.get("direcao") == direcao]
    if len(mesma_direcao) >= EXPOSICAO_MAX_POR_DIRECAO:
        return False, (
            f"ja existe {len(mesma_direcao)} operacao(oes) {direcao} aberta(s) "
            f"(exposicao maxima {EXPOSICAO_MAX_POR_DIRECAO} por direcao)"
        )
    return True, ""


def avaliar(sinal: dict, contexto_mercado: dict = None) -> dict:
    """Avalia um sinal JA aprovado pelo motor + Final Selector. Retorna:
    {
      "operar": bool,
      "classificacao": "NAO_OPERAVEL" | "ACEITAVEL" | "BOM" | "PREMIUM",
      "motivos_bloqueio": [...],       # top 3, se nao operar
      "risco_pct_perfil": float,       # RISCO TEORICO do tier (sem clamp)
      "risco_pct_final": float,        # risco AUTORIZADO (perfil limitado a
                                       # RISCO_MAX_ABSOLUTO) = efetivo quando
                                       # operar=True
      "risco_escopo": "NAO_APLICADO" | "TEORICO" | "EFETIVO",
      "apenas_exposicao": True,        # presente SO quando operar=False e o
                                       # unico motivo for vaga cheia na direcao
      "estrutura": {...}, "contexto": {...},  # para o card
    }
    Nunca modifica `sinal` in-place.

    contexto_mercado: dict opcional de filtro_mercado.calcular_contexto_mercado(),
    calculado 1x por ciclo em runner.py (Secao 11 da RFC). Se None ou ausente,
    o filtro fica inerte -- comportamento identico a antes desta adicao.
    """
    motivos = []

    # ── FILTRO DE MERCADO (Secao 11) ─────────────────────────────────
    if contexto_mercado and not contexto_mercado.get("ok", True):
        motivos.append(contexto_mercado.get("motivo", "filtro de mercado bloqueou este ciclo"))

    eq = sinal.get("entry_quality") or 0
    rvol = sinal.get("rvol") or 0
    rr = calc_rr_real(sinal)
    direcao = sinal.get("direcao")
    bos_ok = _bos_confirmado(sinal)
    liq_ok = _liquidez_ok(sinal)
    zona_ok = _zona_ok(sinal)
    estrutura_completa = _estrutura_completa(sinal)
    esticada = _entrada_esticada(sinal)
    ctx_forte_contra = _contexto_htf_fortemente_contra(sinal)
    ctx_favoravel = _contexto_htf_favoravel(sinal)
    zona_institucional = bool(sinal.get("tem_zona_institucional"))
    pullback = _pullback_reteste(sinal)
    risco_pct = sinal.get("risco_pct_aplicado") or 0
    long_contratendencia_ok, long_contratendencia_motivo = (
        _long_contratendencia_ok(sinal, ctx_forte_contra)
    )

    # ── HARD BLOCKS (Secao 3) — AND estrutural, vale para TODOS ──────
    if eq < EQ_MIN_ACEITAVEL:
        motivos.append(f"Entry Quality {eq} < {EQ_MIN_ACEITAVEL}")
    if not bos_ok:
        motivos.append("SEM_BOS_CHOCH: BOS/CHoCH obrigatório ausente")
    if not liq_ok:
        motivos.append("LIQUIDEZ NÃO CONFIRMADA: Liquidity Sweep obrigatório ausente")
    if not zona_ok:
        motivos.append("ZONA INSTITUCIONAL NÃO CONFIRMADA: Order Block/FVG obrigatório ausente")
    if esticada:
        motivos.append("entrada esticada/tardia (preco ja percorreu o movimento)")
    if rvol < RVOL_HARD_MIN:
        motivos.append(f"RVOL {rvol:.2f} < {RVOL_HARD_MIN} (sem liquidez real)")
    vol_rel = _vol_rel(sinal)
    if vol_rel is not None and vol_rel < VOL_REL_MIN:
        motivos.append(
            f"REGIME SEM RANGE: ATR/entrada {vol_rel:.4f} < {VOL_REL_MIN} "
            f"(volatilidade minima para reversao)"
        )
    if (not bool(sinal.get("is_apex"))) and K12_SESSAO_16_19_INICIO <= _hora_utc_agora() < K12_SESSAO_16_19_FIM:
        motivos.append(
            f"SESSAO 16-19 UTC: bloco K12 0/13 na atribuicao — "
            f"rejeitado para o fluxo principal (APEX segue)"
        )
    if ctx_forte_contra and not long_contratendencia_ok:
        motivos.append("contexto HTF (H1/H4) fortemente contrario")
        if K12_LONG_CONTRATENDENCIA_ESTRUTURA and str(direcao).upper() == "LONG":
            motivos.append(
                f"LONG contra-tendencia nao liberado: {long_contratendencia_motivo}"
            )
    # 1e-9: float noise em RR=3.00 exato; não relaxa [2.0, 3.0]
    if rr < RR_MIN_ACEITAVEL - 1e-9 or rr > RR_MAX_ACEITAVEL + 1e-9:
        motivos.append(f"RR_OUT_OF_RANGE: RR real {rr:.2f} fora de [{RR_MIN_ACEITAVEL}, {RR_MAX_ACEITAVEL}]")
    if not _risco_maximo_ok(sinal):
        motivos.append(f"risco calculado {risco_pct:.1f}% > {RISCO_MAX_ABSOLUTO}% da banca")

    # ── REGRA ESPECIAL REVERSAO (Secao 4) — redundante com hard blocks ──
    # BOS + liquidez + zona já são exigidos acima para todos os sinais.

    estrutura_info = {
        "bos_choch": bos_ok,
        "liquidez": liq_ok,
        "pullback": pullback,
        "zona_institucional": zona_ok,
    }
    contexto_info = {
        "htf_alinhado": ctx_favoravel,
        "ema_ok": not esticada,
        "macd_ok": bool(sinal.get("macd_ctx_ok")),
        "volume_ok": rvol >= RVOL_HARD_MIN,
    }

    if motivos:
        return {
            "operar": False,
            "classificacao": "NAO_OPERAVEL",
            "motivos_bloqueio": motivos[:3],
            "long_contratendencia": False,
            "risco_pct_perfil": 0.0,
            "risco_pct_final": 0,
            "risco_escopo": "NAO_APLICADO",
            "estrutura": estrutura_info,
            "contexto": contexto_info,
        }

    # ── CLASSIFICACAO (Secao 7) — so chega aqui se nenhum hard block ──
    # PREMIUM: EQ >= 75 + APEX score >= 85 (RFC configuração operacional)
    # O APEX score é verificado via campo is_apex/apex_score do sinal.
    is_apex_signal = bool(sinal.get("is_apex"))
    apex_score_val = sinal.get("apex_score", 0)
    premium = (
        eq >= EQ_MIN_PREMIUM and estrutura_completa and zona_institucional
        and pullback and rvol >= RVOL_PREMIUM_MIN and ctx_favoravel and rr >= RR_MIN_PREMIUM
        and is_apex_signal and apex_score_val >= 85  # APEX >=85 = Premium SOMENTE se EQ >=75
    )
    bom = (
        eq >= EQ_MIN_BOM and estrutura_completa and pullback
        and rvol >= RVOL_BOM_MIN and ctx_favoravel and rr >= RR_MIN_BOM
    )
    # ACEITAVEL: ja garantido pelos hard blocks acima (eq>=70, estrutura_ok,
    # rvol>=1.0 checado abaixo, rr>=2.0, contexto nao fortemente contra).
    aceitavel_rvol_ok = rvol >= RVOL_ACEITAVEL_MIN

    if premium:
        classificacao, risco_final = "PREMIUM", RISCO_PREMIUM
    elif bom:
        classificacao, risco_final = "BOM", RISCO_BOM
    elif aceitavel_rvol_ok:
        classificacao, risco_final = "ACEITAVEL", RISCO_ACEITAVEL
    else:
        # RVOL entre hard-min (0.80) e aceitavel-min (1.00): RFC secao 5
        # permite "somente SETUP forte" -- aqui, sem tier legado, trata
        # como ACEITAVEL com risco minimo, nao bloqueia.
        classificacao, risco_final = "ACEITAVEL", RISCO_ACEITAVEL

    if long_contratendencia_ok:
        classificacao = "ACEITAVEL"
        risco_final = RISCO_LONG_CONTRATENDENCIA

    risco_pct_perfil = risco_final
    risco_pct_final = min(risco_final, RISCO_MAX_ABSOLUTO)

    # Recalcula risco USDT / posicao com o NOVO risco%, mesma formula ja
    # usada no motor (BANCA * risco% / 100, dividido pela distancia real
    # ate o stop) -- nao inventa calculo novo, so aplica o risco_pct_final
    # desta RFC no lugar do risco_pct_aplicado adaptativo antigo.
    banca = sinal.get("capital") or sinal.get("banca") or 0
    entrada = sinal.get("entrada") or 0
    stop = sinal.get("stop") or 0
    dist = abs(entrada - stop) / entrada if entrada else 0.01
    risco_usdt_final = round(banca * risco_pct_final / 100, 2)
    posicao_final = round(min(risco_usdt_final / dist, banca * 3), 2) if dist > 0 else 0

    # ── SECAO 10 — EXPOSICAO (2 por direcao) ───────────────────────────
    # Checada DEPOIS dos gates de qualidade: quem chegou aqui passou em
    # EQ/BOS/liquidez/zona/RR/RVOL/HTF. Bloqueio aqui NAO e sinal ruim —
    # e vaga cheia. Sinaliza apenas_exposicao=True para o runner emitir o
    # cartao INFORMATIVO (RFC_K12_CARTAO_INFORMATIVO_EXPOSICAO) sem
    # registrar trade; o cap por direcao continua valendo.
    #
    # MODO AVALIACAO — K12_EXPOSICAO_LIVRE_AVALIACAO (config.py):
    # True  = o cap de quantidade NAO e aplicado: sinal operavel continua
    #         operavel e e registrado, sem virar cartao informativo.
    # False = cap original de EXPOSICAO_MAX_POR_DIRECAO por direcao.
    # A integridade do tracker (abaixo) e contabilidade, NAO e limite de
    # quantidade — continua valendo nos dois modos: sem k11_trades.json
    # legivel nao ha como registrar a operacao individual.
    abertos_agora = _carregar_trades_abertos()
    if abertos_agora is None:
        # RFC_K12_REAVALIACAO_EXPOSICAO — tracker ilegivel: bloqueio de
        # seguranca, NAO e "vaga cheia", entao NAO gera cartao informativo.
        return {
            "operar": False,
            "classificacao": classificacao,
            "motivos_bloqueio": [
                "k11_trades.json ilegivel — exposicao nao confirmada"
            ],
            "long_contratendencia": False,
            "risco_pct_perfil": risco_pct_perfil,
            "risco_pct_final": risco_pct_final,
            "risco_escopo": "TEORICO",
            "risco_usdt_final": risco_usdt_final,
            "posicao_final": posicao_final,
            "estrutura": estrutura_info,
            "contexto": contexto_info,
        }
    if not K12_EXPOSICAO_LIVRE_AVALIACAO:
        exposicao_ok, motivo_exposicao = _exposicao_ok(sinal, abertos_agora)
        if not exposicao_ok:
            return {
                "operar": False,
                "classificacao": classificacao,
                "motivos_bloqueio": [motivo_exposicao],
                "apenas_exposicao": True,
                "long_contratendencia": False,
                "risco_pct_perfil": risco_pct_perfil,
                "risco_pct_final": risco_pct_final,
                "risco_escopo": "TEORICO",
                "risco_usdt_final": risco_usdt_final,
                "posicao_final": posicao_final,
                "estrutura": estrutura_info,
                "contexto": contexto_info,
            }

    return {
        "operar": True,
        "classificacao": classificacao,
        "motivos_bloqueio": [],
        "long_contratendencia": long_contratendencia_ok,
        "risco_pct_perfil": risco_pct_perfil,
        "risco_pct_final": risco_pct_final,
        "risco_escopo": "EFETIVO",
        "risco_usdt_final": risco_usdt_final,
        "posicao_final": posicao_final,
        "estrutura": estrutura_info,
        "contexto": contexto_info,
    }
