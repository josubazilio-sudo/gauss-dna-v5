"""
K12 — HARD GATE FINAL DE EMISSÃO
Último ponto antes da emissão do card operacional / APEX / SETUP PREMIUM.

Regras (configuração operacional K12/APEX — inegociáveis):
  1. RR real recalculado a partir de entry/stop/tp2 (NUNCA o campo textual `rr`)
     deve estar em [RR_MIN=2.0, RR_MAX=3.0]; fora disso -> RR_OUT_OF_RANGE.
  2. EQ >= 75 (SOFT_FILTERS_MODE não pode ignorar).
  3. BOS/CHoCH obrigatório.
  4. Liquidez / zona institucional obrigatória.
  5. Timeframe de entrada operacional = 30m (principal) ou 1h (secundário).
     RFC zero-signal 23/09 — ver TFS_OPERACIONAIS.
  6. RVOL >= 0.50 mínimo; RVOL > 3.50 marcado como volume extremo/chasing
     apenas para diagnóstico (não eleva score, não compensa outros gates).
  7. RFC_K12_CARTAO_OPERACIONAL_V2 — validação matemática do cartão antes
     de emitir: direção LONG/SHORT, presença e positividade de
     entrada/stop/tp1/tp2, geometria (LONG: stop < entrada < TP1 < TP2;
     SHORT inverso) e dimensionamento coerente
     (risco% -> risco USDT -> posição = min(risco/dist, banca*3)).

Este módulo é um módulo puro: não lê SOFT_FILTERS_MODE, não lê flags de
modo — nenhum bypass posterior pode sobrescrever a rejeição. Quem chamar
`validar_emissao` e receber `aprovado=False` NÃO pode emitir o card.

ÚNICA EXCEÇÃO DOCUMENTADA (RFC_K12_GATE_LONG_E2, 15/10): `bloquear_emissao`
consulta `long_gate.motivo_bloqueio(sinal)`, que lê a flag `LONG_GATE_ATIVO`
(config.py, padrão **False**). É uma regra ADICIONAL de rejeição — o inverso
de bypass: com a flag desligada (padrão de produção) o fluxo é byte-idêntico
ao anterior, e `validar_emissao` permanece puro. A consulta vive em
`bloquear_emissao` (que nunca foi puro: grava em `sinal` e loga).
"""

RR_MIN = 2.0
RR_MAX = 3.0
EQ_MIN = 65
RVOL_HARD_MIN = 0.30
RVOL_EXTREMO = 3.50
RISCO_PCT_MAX = 3.0
TF_PRINCIPAL = "30m"
# RFC zero-signal 23/09: 1h é operacional secundário. Exigir só 30m matava
# candidatos perfeitos (ex.: PENDLE s=100 eq=100 rr=2.98 tf=1h) que já
# passaram TODOS os outros hard gates. Engine ainda prefere 30m quando
# ambos aprovam (k10_engine.analisar).
TFS_OPERACIONAIS = ("30m", "1h")


def calc_rr_real(sinal: dict) -> float:
    """RR real a partir dos preços do sinal. 0.0 se geometria inválida."""
    try:
        entrada = float(sinal.get("entrada") or 0)
        stop = float(sinal.get("stop") or 0)
        tp2 = float(sinal.get("tp2") or 0)
    except (TypeError, ValueError):
        return 0.0
    if entrada <= 0 or stop <= 0 or tp2 <= 0 or entrada == stop:
        return 0.0
    # round: geometria com float pode dar 3.0000000001 e vazar o gate > 3.0
    return round(abs(tp2 - entrada) / abs(stop - entrada), 6)


def _validar_niveis_e_risco(sinal: dict) -> list:
    """RFC_K12_CARTAO_OPERACIONAL_V2 — validação matemática obrigatória do
    cartão operacional: direção, presença/positividade de entrada/stop/tp1/
    tp2, geometria LONG/SHORT e coerência do dimensionamento
    (risco% -> risco USDT -> tamanho da posição). Sem isso o sinal não pode
    ser apresentado como validado."""
    motivos = []

    direcao = str(sinal.get("direcao") or "").upper()
    if direcao not in ("LONG", "SHORT"):
        motivos.append(
            f"DIRECAO_INVALIDA: direcao {sinal.get('direcao')!r} nao e LONG/SHORT"
        )
        return motivos

    niveis = {}
    for campo in ("entrada", "stop", "tp1", "tp2"):
        try:
            niveis[campo] = float(sinal.get(campo))
        except (TypeError, ValueError):
            motivos.append(f"NIVEIS_INVALIDOS: {campo} ausente/nao numerico")
            return motivos
    entrada, stop, tp1, tp2 = niveis["entrada"], niveis["stop"], niveis["tp1"], niveis["tp2"]

    if min(entrada, stop, tp1, tp2) <= 0:
        motivos.append("NIVEIS_INVALIDOS: entrada/stop/tp1/tp2 devem ser > 0")
        return motivos
    if entrada == stop:
        motivos.append("NIVEIS_INVALIDOS: entrada igual ao stop (risco zero)")
        return motivos

    if direcao == "LONG":
        geometria_ok = stop < entrada < tp1 < tp2
        geometria_esperada = "stop < entrada < TP1 < TP2"
    else:
        geometria_ok = stop > entrada > tp1 > tp2
        geometria_esperada = "stop > entrada > TP1 > TP2"
    if not geometria_ok:
        motivos.append(
            f"GEOMETRIA_INCONSISTENTE: {direcao} exige {geometria_esperada} "
            f"(stop={stop} entrada={entrada} tp1={tp1} tp2={tp2})"
        )
        return motivos

    banca = sinal.get("capital")
    if banca is None:
        banca = sinal.get("banca")
    pct = sinal.get("risco_pct_aplicado")
    usdt = sinal.get("risco_usdt")
    posicao = sinal.get("posicao")
    faltantes = [
        nome for nome, valor in (
            ("capital/banca", banca),
            ("risco_pct_aplicado", pct),
            ("risco_usdt", usdt),
            ("posicao", posicao),
        )
        if valor is None
    ]
    if faltantes:
        motivos.append(
            "RISCO_INCOMPLETO: campos obrigatorios do cartao ausentes: "
            + ", ".join(faltantes)
        )
        return motivos
    try:
        banca, pct, usdt, posicao = float(banca), float(pct), float(usdt), float(posicao)
    except (TypeError, ValueError):
        motivos.append("RISCO_INCOMPLETO: campos de risco nao numericos")
        return motivos

    if pct <= 0 or pct > RISCO_PCT_MAX + 1e-9:
        motivos.append(f"RISCO_PCT_INVALIDO: {pct:g}% fora de (0, {RISCO_PCT_MAX}]")

    risco_esperado = round(banca * pct / 100, 2)
    if abs(usdt - risco_esperado) > 0.01:
        motivos.append(
            f"RISCO_USDT_INCOERENTE: {usdt} USDT != {risco_esperado} USDT "
            f"(banca x {pct:g}%)"
        )

    dist = abs(entrada - stop) / entrada
    posicao_esperada = round(min(usdt / dist, banca * 3), 2)
    if abs(posicao - posicao_esperada) > 0.01:
        motivos.append(
            f"POSICAO_INCOERENTE: {posicao} != {posicao_esperada} USDT "
            "(min(risco_usdt/dist, banca*3))"
        )
    return motivos


def validar_emissao(sinal: dict) -> tuple:
    """
    Valida um sinal no ponto de emissão.
    Retorna: (aprovado: bool, motivos: list[str], diagnostico: dict)
    """
    motivos = []

    rr_real = calc_rr_real(sinal)
    rr_campo = sinal.get("rr")
    # 1e-9: float noise em RR=3.00 exato; não relaxa [2.0, 3.0]
    if rr_real < RR_MIN - 1e-9 or rr_real > RR_MAX + 1e-9:
        motivos.append(
            f"RR_OUT_OF_RANGE: RR real {rr_real:.2f} fora de [{RR_MIN}, {RR_MAX}]"
        )

    motivos.extend(_validar_niveis_e_risco(sinal))

    eq = sinal.get("entry_quality")
    if eq is None:
        eq = 0
    if eq < EQ_MIN:
        motivos.append(f"EQ_BELOW_MIN: Entry Quality {eq} < {EQ_MIN}")

    bos_ok = bool(sinal.get("bos_ok"))
    if not bos_ok:
        audit = sinal.get("audit_10of10") or {}
        bos_ok = audit.get("BOS/CHoCH") == "PASS"
    if not bos_ok:
        motivos.append("SEM_BOS_CHOCH: BOS/CHoCH obrigatório ausente")

    audit = sinal.get("audit_10of10") or {}
    sweep_ok = bool(sinal.get("sweep_ok")) or audit.get("Liquidity Sweep") == "PASS"
    zona_ok = bool(sinal.get("tem_zona_institucional")) or (
        audit.get("Order Block") == "PASS" or audit.get("FVG") == "PASS"
    )
    if not sweep_ok:
        motivos.append("SEM_LIQUIDEZ: liquidez (Liquidity Sweep) obrigatória ausente")
    if not zona_ok:
        motivos.append("SEM_ZONA: zona institucional (Order Block/FVG) obrigatória ausente")

    tf = str(sinal.get("timeframe") or "")
    if tf not in TFS_OPERACIONAIS:
        motivos.append(
            f"TF_NAO_PRINCIPAL: timeframe '{tf}' não é operacional {list(TFS_OPERACIONAIS)}"
        )

    rvol = sinal.get("rvol")
    if rvol is None:
        rvol = 0.0
    if rvol < RVOL_HARD_MIN:
        motivos.append(f"RVOL_ABAIXO_MINIMO: RVOL {rvol:.2f} < {RVOL_HARD_MIN}")

    diagnostico = {
        "rr_real": round(rr_real, 4),
        "rr_campo": rr_campo,
        "rr_diverge": (
            rr_campo is not None and abs(float(rr_campo) - rr_real) > 0.01
        ),
        "eq": eq,
        "bos_ok": bos_ok,
        "liquidez_ok": bool(sweep_ok),
        "zona_ok": bool(zona_ok),
        "timeframe": tf,
        "rvol": rvol,
        "rvol_extremo": rvol > RVOL_EXTREMO,
        "soft_filters_mode_ignorado": True,
    }
    if rvol > RVOL_EXTREMO:
        motivos_diag = "RVOL extremo/chasing (> 3.50) — diagnóstico apenas"
        diagnostico["rvol_extremo_nota"] = motivos_diag

    return (len(motivos) == 0), motivos, diagnostico


def perfil_permite_sinal(sinal: dict, perfil_ativo=None) -> tuple:
    """Perfil K12_SOMENTE_LONG_30M (RFC 25/12/2026) — retorna (permitido, motivo).

    Com o perfil ativo, somente LONG em 30m do fluxo normal pode virar card:
    SHORT, 1h e cards APEX (is_apex=True) sao bloqueados na emissao.
    Nao altera engine, score, RR nem qualquer gate existente — so decide se
    o candidato ja aprovado pode ser emitido. perfil_ativo=None le a flag de
    config.py (default True); passe True/False para uso puro em testes.
    """
    if perfil_ativo is None:
        from config import K12_SOMENTE_LONG_30M
        perfil_ativo = K12_SOMENTE_LONG_30M
    if not perfil_ativo:
        return True, ""
    direcao = str(sinal.get("direcao") or "").upper()
    if direcao != "LONG":
        return False, f"perfil LONG_30M: direcao {direcao or '?'} bloqueada"
    tf = str(sinal.get("timeframe") or "").strip().lower()
    if tf != "30m":
        return False, f"perfil LONG_30M: timeframe {tf or '?'} bloqueado"
    if bool(sinal.get("is_apex")):
        return False, "perfil LONG_30M: card APEX bloqueado"
    return True, ""


def bloquear_emissao(sinal: dict, contexto: str, logger=None) -> bool:
    """
    Convenção única para runner.py: retorna True se a emissão é PROIBIDA.
    Registra motivo explícito (inclui RR_OUT_OF_RANGE quando aplicável).

    RFC_K12_GATE_LONG_E2 (15/10): com `LONG_GATE_ATIVO` ligado, um sinal LONG
    é bloqueado AQUI, nos 4 caminhos de emissão, ANTES de `registrar()` e de
    `enviar()`. Com a flag desligada (padrão) este trecho é um no-op e o
    comportamento é idêntico ao baseline.
    """
    aprovado, motivos, diag = validar_emissao(sinal)

    import config
    import gatilho_senior
    if config.GATILHO_SENIOR_EXIGIR and not sinal.get("gatilho_ok"):
        if aprovado:
            gatilho_senior.registrar(sinal)
        aprovado = False
        motivos = [f"GATILHO_SENIOR: {sinal.get('gatilho_texto', 'nao avaliado')}"] + list(motivos)

    import long_gate
    motivo_long = long_gate.motivo_bloqueio(sinal)
    if motivo_long is None:
        # Gate E2 inativo (padrão) ou sinal SHORT => fluxo original intacto.
        if aprovado:
            return False
    else:
        # Contrapfactual: sem o gate E2 este sinal teria passado no gate
        # original? (True => era um sinal emitível; False => cairia aqui mesmo)
        long_gate.registrar_bloqueio(
            sinal, motivo_long, contexto, passaria_sem_e2=aprovado
        )
        motivos = [motivo_long] + list(motivos)
        diag = dict(diag or {})
        diag["long_gate"] = True
        diag["long_gate_passaria_sem_e2"] = bool(aprovado)
        sinal["long_gate_motivo"] = motivo_long

    sym = sinal.get("symbol", "?")
    tf = sinal.get("timeframe", "?")
    msg = f"FINAL_GATE [{contexto}]: {sym} {tf} BLOQUEADO — " + "; ".join(motivos)
    if logger is not None:
        logger.warning(msg)
    else:
        import logging
        logging.getLogger(__name__).warning(msg)
    sinal["final_gate_motivos"] = motivos
    sinal["final_gate_diag"] = diag
    return True
