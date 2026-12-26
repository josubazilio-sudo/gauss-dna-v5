"""
K12 Runner — SMC Engine
"""
import asyncio, logging, os, httpx, traceback, json, time as t
from concurrent.futures import ThreadPoolExecutor, as_completed
from formatter import formatar_cartao, formatar_cartao_operavel
from config import BOT_TOKEN, ALLOWED_CHAT_IDS, BOT_DIR, TMP_DIR, SHORT_EARLY_ENVIO_ATIVO, K12_SOMENTE_LONG_30M
from tradingview_webhook import enviar_multiplos_tradingview
from final_emission_gate import bloquear_emissao, perfil_permite_sinal
import pipeline_funnel as _funnel

logging.basicConfig(format="%(asctime)s - %(levelname)s - %(message)s", level=logging.INFO)
logger = logging.getLogger(__name__)
CHAT_ID = ALLOWED_CHAT_IDS[0] if ALLOWED_CHAT_IDS else None

async def enviar(texto: str):
    if not CHAT_ID or not BOT_TOKEN:
        return
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(url, json={"chat_id": CHAT_ID, "text": texto[:4096]})
        logger.info(f"TG: {r.status_code}")

def _filtrar_perfil(aprovados, perfil_ativo: bool):
    """Aplica o perfil K12_SOMENTE_LONG_30M na lista de candidatos a emitir.

    Retorna (permitidos, bloqueados) sem alterar a ordem. Marca o motivo em
    cada bloqueado (`perfil_motivo`). Com perfil_ativo=False devolve a lista
    intacta — comportamento anterior, rollback sem mudar codigo.
    """
    if not perfil_ativo:
        return list(aprovados or []), []
    permitidos, bloqueados = [], []
    for cand in (aprovados or []):
        _ok, _motivo = perfil_permite_sinal(cand, True)
        if _ok:
            permitidos.append(cand)
        else:
            cand["perfil_motivo"] = _motivo
            bloqueados.append(cand)
    return permitidos, bloqueados


def _alertas_early_para_envio(alertas, envio_ativo: bool):
    """RFC short-early-telegram 24/09. Coleta do SHORT EARLY roda sempre
    (metricas e diagnostico); so o texto do cartao depende da flag.
    Com a flag desligada o chat recebe apenas sinais aprovados."""
    if not envio_ativo:
        return []
    return list(alertas or [])


def _chave_sinal(sinal: dict) -> str:
    """Chave anti-repetição: symbol + direcao + timeframe."""
    return f"{sinal['symbol']}_{sinal['direcao']}_{sinal['timeframe']}"


def _sinal_uid(sinal: dict) -> str:
    """Identidade estavel do EVENTO de sinal: mesma chave + candle que o
    originou (RFC_K12_CONSISTENCIA_RISCO §2)."""
    ts = sinal.get("candle_ts")
    try:
        ts_txt = str(int(float(ts)))
    except (TypeError, ValueError):
        ts_txt = "n/a"
    return f"{_chave_sinal(sinal)}@{ts_txt}"


def _avaliar_cache(chave: str, cache: dict) -> str:
    """Anti-repetição 2h do cartão operacional (RFC_K12_REAVALIACAO_EXPOSICAO).

    Retorna:
      "OPERACIONAL_BLOQUEADO" — trade real ja emitido na janela de 2h.
      "LIBERADO"              — segue para signal_validator + modo_operavel.
    RFC_K12_CARTAO_OPERACIONAL_V2: o cache/cooldown de cartao INFORMATIVO
    foi eliminado junto com o proprio cartao informativo.
    """
    if chave in cache:
        return "OPERACIONAL_BLOQUEADO"
    return "LIBERADO"


def _podar_cache_vencido(cache: dict, agora: float, ttl: float = 7200.0) -> dict:
    """RFC_K12_CONSISTENCIA_RISCO — TTL 2h dos caches anti-repeticao, como
    funcao pura testavel (antes era comprehension inline no carregamento).
    Entradas com idade >= ttl saem; o dict original NAO e modificado."""
    return {k: v for k, v in cache.items() if agora - v < ttl}


def _registrar_cache(chave: str, cache: dict, agora: float) -> None:
    """Registra o candidato como TRADE REAL emitido (janela de 2h)."""
    cache[chave] = agora


def _max_dia_sinais(livre: bool) -> int:
    """Teto diário de sinais operacionais. MODO AVALIAÇÃO
    (K12_EXPOSICAO_LIVRE_AVALIACAO=True): 50 — o teto de 5 também é trava
    de quantidade e cortaria oportunidades elegíveis no período de
    validação. False: teto operacional original de 5."""
    return 50 if livre else 5


def _registrar_e_estado(sinal: dict, registrar_fn) -> tuple:
    """RFC K12_LIVRE (§5/§8) — regista ANTES de enviar o cartão e devolve
    o estado REAL da operação. O cartão nunca pode afirmar registo/ordem
    que não aconteceu: falha do tracker vira `NÃO REGISTRADO — <motivo>`
    (logado), nunca silêncio nem "executado".

    Retorna (trade_id | None, texto_de_estado, excecao | None).
    """
    try:
        trade_id = registrar_fn(sinal)
    except Exception as e:
        return None, f"NÃO REGISTRADO — falha ao persistir: {e}", e
    return trade_id, f"REGISTRADO — ABERTO (#{trade_id})", None


def _rodar_short_early(wl, todos_resultados, aprovados):
    """
    SHORT EARLY (estágio 1) + diagnóstico de SHORT não-executável + métricas
    EARLY→confirmação. Alerta é warning (⚠️), nunca card operacional.
    Falha isolada nunca derruba o ciclo.
    Retorna lista de textos de alerta a enviar.
    """
    alertas = []
    try:
        from short_early_engine import (
            detectar_early,
            formatar_short_early,
            registrar_early,
            registrar_confirmacao,
            registrar_diagnostico,
            diagnosticar_short_nao_executavel,
            diagnosticar_motivo_exato,
            resumo_metricas_texto,
        )
        from k10_engine import K10Engine
    except Exception as e:
        logger.warning(f"SHORT_EARLY import: {e}")
        return alertas

    try:
        eng = K10Engine()
        wl_early = wl[:120]
        novos = 0

        def _check(sym):
            try:
                df = eng._calc(eng._fetch(sym, "30m", limit=100))
                return detectar_early(sym, df, "30m")
            except Exception:
                return None

        with ThreadPoolExecutor(max_workers=6) as ex_e:
            futs = {ex_e.submit(_check, s): s for s in wl_early}
            for f_e in as_completed(futs):
                r_e = f_e.result()
                if not r_e or not r_e.get("early"):
                    continue
                if registrar_early(r_e):
                    cartao = formatar_short_early(r_e)
                    if cartao:
                        alertas.append(cartao)
                        novos += 1
                    logger.info(
                        f"K12 SHORT_EARLY: {r_e['symbol']} "
                        f"n_sinais={r_e.get('n_sinais')} rvol={r_e.get('rvol')}"
                    )
        if novos:
            logger.info(f"K12 SHORT_EARLY: {novos} alerta(s) novo(s)")

        state_keys = set()
        try:
            from short_early_engine import _load_state
            state_keys = set((_load_state().get("pendentes") or {}).keys())
        except Exception:
            pass

        enviados_short = set()
        for s in (aprovados or []):
            if s.get("direcao") != "SHORT":
                continue
            enviados_short.add(f"{s.get('symbol')}|{s.get('timeframe')}")
            try:
                s["selector_ok"] = True
                if registrar_confirmacao(s, price_at_confirm=s.get("entrada")):
                    logger.info(
                        f"K12 SHORT_EARLY confirmação: {s.get('symbol')} "
                        f"EXECUTAVEL {resumo_metricas_texto()}"
                    )
            except Exception as e:
                logger.warning(f"SHORT_EARLY confirmacao: {e}")

        seen_chaves = set(enviados_short)
        for cand in (todos_resultados or []):
            if cand.get("direcao") != "SHORT":
                continue
            chave_c = f"{cand.get('symbol')}|{cand.get('timeframe')}"
            if chave_c in enviados_short:
                seen_chaves.add(chave_c)
                continue
            try:
                early_previo = chave_c in state_keys
                if early_previo:
                    seen_chaves.add(chave_c)
                    cand["selector_ok"] = chave_c in {
                        f"{x.get('symbol')}|{x.get('timeframe')}" for x in (aprovados or [])
                    }
                    registrar_confirmacao(
                        cand, price_at_confirm=cand.get("entrada") or cand.get("preco_atual")
                    )
                    if not cand.get("aprovado"):
                        code = diagnosticar_short_nao_executavel(cand, early_previo=True)
                        if code not in ("EARLY_DETECTED", "CONFIRMED_EXECUTABLE"):
                            logger.info(
                                f"SHORT_EARLY nao converteu {cand.get('symbol')}: "
                                f"{diagnosticar_motivo_exato(cand, early_previo=True)}"
                            )
                else:
                    code = registrar_diagnostico(cand, early_previo=False)
                    if code != "OTHER":
                        logger.debug(
                            f"SHORT diag {cand.get('symbol')}: {code}"
                        )
            except Exception as e:
                logger.warning(f"SHORT_EARLY diagnostico: {e}")

        # Pendentes EARLY que NÃO apareceram como SHORT em todos_resultados
        # (engine.analisar devolve 1 resultado por símbolo — pode virar LONG
        # ou direcao:—). Motivo exato de não conversão por candidato.
        for chave_p in (state_keys or set()):
            if chave_p in seen_chaves:
                continue
            sym_p, tf_p = (chave_p.split("|", 1) + [""])[:2]
            try:
                _funnel.registrar_motivo_nao_conversao(
                    sym_p,
                    tf_p or "30m",
                    "não apareceu em todos_resultados como SHORT (best TF/direção do ciclo)",
                    "EARLY_TO_CONFIRMATION",
                )
            except Exception as e:
                logger.warning(f"PIPELINE_FUNNEL pendente: {e}")
    except Exception as e:
        logger.warning(f"SHORT_EARLY: {e}")
    return alertas


def _rodar_short_shadow(wl):
    """
    SHORT SHADOW — RFC short-shadow 26/08. Experiencia isolada, nunca
    aprova/envia/registra trade real, so captura em
    short_shadow_candidates.jsonl. Falha isolada nunca derruba o ciclo.
    RFC pipeline-stale-signal 09/09: movido para rodar DEPOIS do envio
    real do sinal LONG (chamado no fim de main(), nao mais no meio do
    scan principal) -- antes, os ~150 pares extras + 2 timeframes deste
    bloco atrasavam o ciclo o suficiente para o sinal LONG real chegar
    no SIGNAL_VALIDATOR com candle_age > STALE_SIGNAL (90min) e ser
    descartado. Conteudo do bloco inalterado, so a posicao de execucao.
    """
    try:
        from short_shadow_engine import ShortShadowEngine, capturar_lote as capturar_short, resolver_pendentes as resolver_short
        resolvidos_short = resolver_short()
        if resolvidos_short:
            logger.info(f"K12 SHORT_SHADOW: {resolvidos_short} candidato(s) resolvido(s)")

        short_engine = ShortShadowEngine()
        wl_short = wl[:150]  # subconjunto — nao pesa o ciclo principal
        def analisar_short(sym):
            candidatos_sym = []
            for tf_s in ("30m", "1h"):
                try:
                    r = short_engine.analisar_tf(sym, tf_s)
                    if r:
                        candidatos_sym.append(r)
                except Exception:
                    pass
            return candidatos_sym

        todos_short = []
        with ThreadPoolExecutor(max_workers=4) as ex_short:
            futures_short = {ex_short.submit(analisar_short, sym): sym for sym in wl_short}
            for f_short in as_completed(futures_short):
                todos_short.extend(f_short.result())

        novos_short = capturar_short(todos_short)
        aprovados_short = [c for c in todos_short if c.get("aprovado_shadow")]
        if aprovados_short:
            logger.info(
                f"K12 SHORT_SHADOW: {len(aprovados_short)} regime(s) bearish forte "
                f"({', '.join(c['symbol'] for c in aprovados_short)}) | "
                f"{novos_short} novo(s) capturado(s) no total"
            )
        elif novos_short:
            logger.info(f"K12 SHORT_SHADOW: {novos_short} candidato(s) novo(s) capturado(s), nenhum atingiu a barra")
    except Exception as e:
        logger.warning(f"SHORT_SHADOW: {e}")

async def main():
    logger.info("K12 SMC iniciado")
    try:
        from k10_engine import K10Engine
        from watchlist import get_watchlist, WATCHLIST_FALLBACK, WATCHLIST_PRIORITY
        from trade_tracker import registrar, verificar_resultados_automatico

        try:
            fechados_agora = verificar_resultados_automatico()
            if fechados_agora:
                logger.info(f"K12: {fechados_agora} trades fechados automaticamente")
        except Exception as e:
            logger.warning(f"Verificacao de resultados: {e}")

        # K11 SHADOW — resolve candidatos pendentes (RFC 21/08). Mesmo padrao
        # do verificar_resultados_automatico() acima, so que sobre o dataset
        # de candidatos bloqueados/aprovados, nao sobre trades reais.
        try:
            import shadow_tracker
            resolvidos_shadow = shadow_tracker.resolver_pendentes()
            if resolvidos_shadow:
                logger.info(f"K12 SHADOW: {resolvidos_shadow} candidato(s) resolvido(s)")
        except Exception as e:
            logger.warning(f"SHADOW resolver_pendentes: {e}")

        # Gestao de Posicao (2026-08-10) — Trailing pos-BE + Alerta de Saida
        # Estrutural (ver trade_tracker.verificar_gestao_avancada). Atras de
        # flag em config.py, default OFF. Nunca lanca — erro isolado por
        # simbolo dentro da propria funcao.
        try:
            from trade_tracker import verificar_gestao_avancada
            avisos_gestao = verificar_gestao_avancada()
            for aviso in avisos_gestao:
                await enviar(aviso)
            if avisos_gestao:
                logger.info(f"K12: {len(avisos_gestao)} aviso(s) de gestao de posicao enviado(s)")
        except Exception as e:
            logger.warning(f"Gestao de posicao avancada: {e}")

        engine = K10Engine()

        # ── FILTRO DE MERCADO (RFC 29/08, Secao 11) ──────────────────────
        # Calculado 1x por ciclo (BTC 1h), reaproveitado por modo_operavel
        # para todos os sinais deste ciclo -- nao refaz por symbol.
        try:
            from filtro_mercado import calcular_contexto_mercado
            contexto_mercado = calcular_contexto_mercado(engine)
        except Exception as e:
            logger.warning(f"FILTRO_MERCADO: erro ao calcular ({e}) -- filtro inerte neste ciclo")
            contexto_mercado = None

        wl_geral = get_watchlist(min_volume_usdt=100_000) or WATCHLIST_FALLBACK
        wl_sem_dup = [p for p in wl_geral if p not in WATCHLIST_PRIORITY]
        wl = WATCHLIST_PRIORITY + wl_sem_dup[:490]  # 500 pares total

        aprovados = []
        todos_resultados = []  # p/ Shadow Outcome Tracking (RFC 21/08) — inclui bloqueados
        _engine_rejections = {}  # pipeline funnel counters
        _total_analisados = 0
        def analisar(sym):
            nonlocal _total_analisados
            try:
                _total_analisados += 1
                return engine.analisar(sym)
            except: return None

        with ThreadPoolExecutor(max_workers=6) as ex:
            futures = {ex.submit(analisar, sym): sym for sym in wl[:500]}
            for f in as_completed(futures):
                r = f.result()
                if r:
                    todos_resultados.append(r)
                if r and r.get("aprovado") and r.get("score",0) >= 60:
                    aprovados.append(r)

        # Coletar contadores de rejeicao do engine
        _engine_rejections = engine.get_rejection_counts()
        engine.reset_rejection_counts()

        # RFC_K12_REAVALIACAO_EXPOSICAO §10 — desempate DETERMINÍSTICO.
        # Antes era key=lambda x: score com reverse=True sobre a ordem de
        # as_completed() do ThreadPool: dois sinais com score igual eram
        # ordenados pela ordem de conclusão de rede. O símbolo asc (ultima
        # chave) resolve o empate de forma estável, sem mudar nenhum
        # critério de prioridade.
        aprovados.sort(key=lambda x: (-x.get("score", 0), x.get("symbol", "")))
        logger.info(f"K12: {len(aprovados)} aprovados | {len(todos_resultados)} com resultado | {_total_analisados} analisados")
        if _engine_rejections:
            logger.info(f"K12 PIPELINE FUNNEL: {_engine_rejections}")

        # K11 SHADOW OUTCOME TRACKING — captura observacional (RFC 21/08).
        # So registra e le valores ja calculados pelo engine acima; nunca
        # aprova/bloqueia/altera nada em `todos_resultados` ou `aprovados`.
        try:
            import shadow_tracker
            novos_shadow = shadow_tracker.capturar_lote(todos_resultados)
            if novos_shadow:
                logger.info(f"K12 SHADOW: {novos_shadow} candidato(s) novo(s) capturado(s)")
        except Exception as e:
            logger.warning(f"SHADOW capturar_lote: {e}")

        # MIMO V2 — TIMING GATE (RFC_TIMING_CLASSIFICATION_MIMO_V2).
        # Mede o timing do ponto de entrada como dimensao independente do
        # score/EQ. EARLY+GOOD seguem operaveis; LATE fica em shadow (sem
        # card operacional); VERY_LATE sai do funil. Nenhum gate existente
        # e alterado -- a lista `aprovados` so e particionada aqui.
        try:
            import timing_gate
            _operaveis, _late, _muito_tarde = timing_gate.particionar(
                aprovados,
                registrar_motivo=_funnel.registrar_motivo_nao_conversao,
            )
            if _late or _muito_tarde:
                logger.info(
                    f"K12 TIMING GATE | operaveis:{len(_operaveis)} "
                    f"shadow(LATE):{len(_late)} rejeitados(VERY_LATE):{len(_muito_tarde)}"
                )
            aprovados = _operaveis
        except Exception as e:
            logger.warning(f"TIMING GATE: {e}")

        # PERFIL K12_SOMENTE_LONG_30M (RFC 25/12/2026): corte empirico no
        # ledger real — somente LONG 30m do fluxo normal e emitivel. Filtra
        # a lista de emissao (todos_resultados/shadow seguem completos para
        # observacao). TradingView, loop normal e APEX recebem so o que passa.
        if K12_SOMENTE_LONG_30M:
            _antes_perfil = len(aprovados)
            aprovados, _perfil_fora = _filtrar_perfil(aprovados, True)
            if _perfil_fora:
                logger.info(
                    f"K12 PERFIL LONG_30M: {len(_perfil_fora)}/{_antes_perfil} "
                    f"candidato(s) fora do perfil | "
                    + " | ".join(
                        f"{c.get('symbol','?')} {c.get('direcao','?')} {c.get('timeframe','?')}"
                        for c in _perfil_fora[:5]
                    )
                )

        # K11 APEX — snapshot da lista COMPLETA aprovada pelo engine, antes do
        # Final Selector reduzir/reordenar. O APEX e uma lente independente,
        # nao depende da selecao do Final Selector (RFC APEX v1, shadow mode).
        aprovados_engine_full = list(aprovados)
        fs_rejeitados = []

        # FINAL SELECTOR — ATIVO
        try:
            from final_selector import selecionar, CFG
            fs_state = None
            fs_selecionados, fs_rejeitados, fs_contadores, fs_state = selecionar(aprovados, fs_state)
            logger.info(
                f"SELECTOR ATIVO | "
                f"Total:{fs_contadores['candidates_total']} "
                f"Sel:{fs_contadores['selected']} "
                f"Timing❌:{fs_contadores['timing_rejected']} "
                f"Watch:{fs_contadores['watching']} "
                f"Cooldown❌:{fs_contadores['cooldown_rejected']} "
                f"Corr❌:{fs_contadores['correlation_rejected']}"
            )
            aprovados = fs_selecionados  # usar só os selecionados; sem fallback para rejeitados
            for _s_sel in aprovados:
                _s_sel["selector_ok"] = True
                if _s_sel.get("direcao") == "SHORT":
                    try:
                        _funnel.incrementar("SELECTOR_OK")
                    except Exception:
                        pass
            for _s_rej in (fs_rejeitados or []):
                _sn = _s_rej.get("sinal") or {}
                if _sn.get("direcao") == "SHORT":
                    try:
                        _funnel.registrar_motivo_nao_conversao(
                            _sn.get("symbol") or "",
                            _sn.get("timeframe") or "30m",
                            str(_s_rej.get("motivo") or "selector rejeitou")[:200],
                            "SELECTOR_OK",
                        )
                    except Exception:
                        pass
        except Exception as e:
            logger.warning(f"Final Selector: {e}")

        # K11 APEX — avaliação independente (shadow mode, RFC APEX v1 20/08).
        # Roda sobre TODOS os candidatos aprovados pelo engine, nao so os que
        # o Final Selector escolheu — o APEX pode discordar do selector.
        # Nao altera `aprovados`, nao interfere no fluxo normal de envio.
        apex_resultado = None
        try:
            import apex_engine
            apex_resultado = apex_engine.selecionar_apex(aprovados_engine_full)
            if apex_resultado:
                apex_sinal = apex_resultado["sinal"]
                apex_sinal["is_apex"]         = True
                apex_sinal["apex_tipo"]       = apex_resultado["apex_tipo"]
                apex_sinal["apex_score"]      = apex_resultado["apex_score"]
                apex_sinal["apex_componentes"]= apex_resultado["componentes"]
                logger.info(
                    f"K12 APEX candidato: {apex_sinal['symbol']} "
                    f"{apex_resultado['apex_tipo']} score={apex_resultado['apex_score']}"
                )
            else:
                logger.info("K12 APEX: nenhum candidato atingiu a barra neste ciclo")
        except Exception as e:
            logger.warning(f"APEX: {e}")
            apex_resultado = None

        # SHORT EARLY — alerta de estágio 1 (warning, não operacional).
        # Roda após o scan principal; envio acontece abaixo nos dois ramos
        # (com e sem aprovados).
        try:
            alertas_early = _rodar_short_early(wl, todos_resultados, aprovados)
        except Exception as e:
            logger.warning(f"SHORT_EARLY ciclo: {e}")
            alertas_early = []

        # SHORT SHADOW movido para depois do envio real -- ver _rodar_short_shadow(wl)
        # chamada no final de main() (RFC pipeline-stale-signal 09/09).

    except Exception:
        logger.error(traceback.format_exc())
        return

    for _txt_early in _alertas_early_para_envio(
        alertas_early, SHORT_EARLY_ENVIO_ATIVO and not K12_SOMENTE_LONG_30M
    ):
        try:
            await enviar(_txt_early)
            await asyncio.sleep(1)
        except Exception as e:
            logger.warning(f"SHORT_EARLY envio: {e}")

    if not aprovados:
        logger.info(f"K12: nenhum sinal | scan={_total_analisados} | com_resultado={len(todos_resultados)} | aprovados=0")
        if _engine_rejections:
            _top_rej = sorted(_engine_rejections.items(), key=lambda x: -x[1])[:3]
            logger.info(f"K12 TOP BLOQUEIOS: {' | '.join(f'{k}={v}' for k,v in _top_rej)}")

        # Verificar se passou mais de 30 minutos sem sinal
        cache_file = os.path.join(BOT_DIR, "k11_cache.json")
        diag_file  = os.path.join(TMP_DIR, "k11_last_diag.json")
        try:
            now = t.time()
            # Último sinal enviado
            cache = json.load(open(cache_file)) if os.path.exists(cache_file) else {}
            if cache:
                ultimo_sinal = max(cache.values())
            else:
                # k11_cache.json só guarda os últimos 2h por design (anti-
                # repetição) — pode estar vazio mesmo com sinais no passado.
                # Cair pro último trade real registrado em vez de assumir
                # "nunca houve sinal" (produzia "há 29 milhões de minutos").
                ultimo_sinal = now  # sem historico = considera agora
                try:
                    from datetime import datetime as _datetime, timezone as _timezone, timedelta as _timedelta
                    from trade_tracker import _carregar as _carregar_trades
                    trades_hist = _carregar_trades()
                    if trades_hist:
                        ultimo_t = trades_hist[-1]
                        dt_ultimo = _datetime.strptime(f"{ultimo_t['data']} {ultimo_t['hora']}", "%d/%m/%Y %H:%M")
                        dt_ultimo = dt_ultimo.replace(tzinfo=_timezone(_timedelta(hours=-3)))  # trade_tracker grava em BRT
                        ultimo_sinal = dt_ultimo.timestamp()
                except Exception as e:
                    logger.warning(f"Diag automático: fallback ultimo_sinal falhou: {e}")
            # Último diagnóstico enviado
            diag_cache = json.load(open(diag_file)) if os.path.exists(diag_file) else {"ts": 0}
            ultimo_diag = diag_cache.get("ts", 0)

            sem_sinal_ha = (now - ultimo_sinal) / 60  # minutos
            sem_diag_ha  = (now - ultimo_diag) / 60

            # Enviar diagnóstico se: +30min sem sinal E +30min sem diagnóstico
            if sem_sinal_ha >= 30 and sem_diag_ha >= 30:
                # Pegar top 5 mais próximos de aprovação
                from k10_engine import K10Engine
                from watchlist import get_watchlist, WATCHLIST_FALLBACK, WATCHLIST_PRIORITY
                engine2 = K10Engine()
                # dedupe entre PRIORITY e a lista geral (mesmo padrao do scan
                # principal) -- sem isso um symbol em WATCHLIST_PRIORITY podia
                # ser analisado duas vezes e aparecer duplicado no TOP 5.
                wl2_geral = get_watchlist(min_volume_usdt=100_000) or WATCHLIST_FALLBACK
                wl2_sem_dup = [p for p in wl2_geral if p not in WATCHLIST_PRIORITY]
                wl2 = (WATCHLIST_PRIORITY + wl2_sem_dup)[:50]

                # CORREÇÃO: Filtrar apenas símbolos válidos na MEXC Futures
                try:
                    import ccxt
                    _exch_val = ccxt.mexc({"enableRateLimit": True, "options": {"defaultType": "swap"}})
                    mexc_symbols_valid = set(_exch_val.symbols)
                    wl2 = [s for s in wl2 if s in mexc_symbols_valid]
                except Exception as e:
                    logger.warning(f"Validação MEXC símbolos diagnóstico: {e} — usando lista original")
                    pass

                todos = []
                _mini_total = 0
                def analisar2(sym):
                    nonlocal _mini_total
                    try:
                        _mini_total += 1
                        return engine2.analisar(sym)
                    except: return None

                with ThreadPoolExecutor(max_workers=6) as ex2:
                    futures2 = {ex2.submit(analisar2, s): s for s in wl2}
                    for f2 in as_completed(futures2):
                        r2 = f2.result()
                        if r2 and r2.get("score",0) > 0:
                            todos.append(r2)

                todos.sort(key=lambda x: x.get("score",0), reverse=True)
                top5 = todos[:5]

                # K11 SHADOW — captura tambem os candidatos deste mini-scan
                # (top-50) usado so pro diagnostico "SEM SINAL".
                try:
                    import shadow_tracker
                    shadow_tracker.capturar_lote(todos)
                except Exception as e:
                    logger.warning(f"SHADOW capturar_lote (diag): {e}")

                # Montar diagnóstico explicativo
                from datetime import datetime, timezone
                hora = datetime.now(timezone.utc).strftime("%H:%M UTC")
                linhas = [
                    f"📊 K12 — SEM SINAL há {sem_sinal_ha:.0f} minutos",
                    f"🕐 {hora} | Mercado em análise",
                    "━━━━━━━━━━━━━━",
                    "🔍 TOP ATIVOS MAIS PRÓXIMOS:",
                    ""
                ]
                for r2 in top5:
                    sym    = r2.get("symbol","").replace("/USDT:USDT","")
                    score  = r2.get("score", 0)
                    motivo = (r2.get("motivos_rejeicao") or ["ok"])[0][:40]
                    rvol   = r2.get("rvol", 0)
                    tf     = r2.get("timeframe","?")
                    falta  = "✅ Quase lá!" if score >= 65 else "⏳ Aguardando"
                    linhas.append(f"{falta} {sym} | s={score} | {tf} | RVOL {rvol:.2f}")
                    linhas.append(f"   → {motivo}")

                linhas += [
                    "",
                    "━━━━━━━━━━━━━━",
                    "💡 O mercado está:",
                ]
                # Diagnóstico geral
                scores = [r2.get("score",0) for r2 in todos]
                rvols  = [r2.get("rvol",0) for r2 in todos if r2.get("rvol",0) > 0]
                med_score = sum(scores)/len(scores) if scores else 0
                med_rvol  = sum(rvols)/len(rvols) if rvols else 0

                if med_rvol < 0.7:
                    linhas.append("📉 Volume baixo — institucional ausente")
                if med_score < 50:
                    linhas.append("😴 Sem momentum — aguardar movimento")

                # RFC frequencia-sinais 23/08 — DIAGNÓSTICO OBRIGATÓRIO. Reaproveita
                # audit_10of10 (já calculado pelo engine p/ cada candidato, nada
                # novo) em vez de reparsear texto de motivos_rejeicao. Separa
                # HARD (motivos_rejeicao, bloqueia sozinho) de SOFT (motivos_soft,
                # só penaliza — só existe quando SOFT_FILTERS_MODE=true).
                n = len(todos)
                _audits = [r2.get("audit_10of10") or {} for r2 in todos]
                n_estrutura = sum(1 for a in _audits if a.get("BOS/CHoCH") == "PASS" or a.get("Liquidity Sweep") == "PASS")
                n_sweep     = sum(1 for a in _audits if a.get("Liquidity Sweep") == "PASS")
                n_bos       = sum(1 for a in _audits if a.get("BOS/CHoCH") == "PASS")
                n_rvol_ok   = sum(1 for a in _audits if a.get("RVOL") == "PASS")
                n_tardia    = sum(1 for a in _audits if a.get("Entry Quality") == "FAIL")

                # Pipeline funnel — contadores do scan principal (se disponivel)
                _funnel_lines = []
                if _engine_rejections:
                    _funnel_lines.append(f"📊 FUNNEL (scan principal: {_total_analisados} pares):")
                    for motivo, cnt in sorted(_engine_rejections.items(), key=lambda x: -x[1]):
                        _funnel_lines.append(f"  → {motivo}: {cnt}")
                else:
                    _funnel_lines.append(f"📊 FUNNEL: scan principal não disponivel neste ciclo")
                try:
                    _funnel_lines.append(f"📊 EARLY→EMITTED: {_funnel.resumo_texto()}")
                    _sn = _funnel.snapshot()
                    _mot = _sn.get("motivos_nao_conversao") or {}
                    for _k, _lista in list(_mot.items())[:5]:
                        _ultimo = (_lista or [{}])[-1]
                        _funnel_lines.append(
                            f"  ⤷ {_k}: {_ultimo.get('motivo', '?')} [{_ultimo.get('etapa', '?')}]"
                        )
                except Exception:
                    pass

                linhas += [
                    "━━━━━━━━━━━━━━",
                    f"📋 DIAGNÓSTICO ({n} candidatos com score>0 de {_mini_total} escaneados no mini-scan)",
                ]
                linhas += _funnel_lines
                linhas += [
                    f"Estrutura válida (BOS/Sweep): {n_estrutura}",
                    f"Sweep válido (com reclaim): {n_sweep}",
                    f"BOS/CHoCH: {n_bos}",
                    f"RVOL válido: {n_rvol_ok}",
                    f"Entrada tardia: {n_tardia}",
                ]

                motivos_hard_freq = {}
                motivos_soft_freq = {}
                for r2 in todos:
                    for m in (r2.get("motivos_rejeicao") or []):
                        chave = m[:40]
                        motivos_hard_freq[chave] = motivos_hard_freq.get(chave, 0) + 1
                    for m in (r2.get("motivos_soft") or []):
                        chave = m[:40]
                        motivos_soft_freq[chave] = motivos_soft_freq.get(chave, 0) + 1

                if motivos_hard_freq:
                    linhas.append("🚫 HARD BLOCK:")
                    for motivo, cnt in sorted(motivos_hard_freq.items(), key=lambda x: -x[1])[:3]:
                        linhas.append(f"→ {motivo} ({cnt}x)")
                if motivos_soft_freq:
                    linhas.append("🟡 SOFT FILTER (penaliza, não bloqueia sozinho):")
                    for motivo, cnt in sorted(motivos_soft_freq.items(), key=lambda x: -x[1])[:3]:
                        linhas.append(f"→ {motivo} ({cnt}x)")

                linhas.append("━━━━━━━━━━━━━━")
                # Estatísticas
                try:
                    from trade_tracker import stats_rapidas
                    stats = stats_rapidas()
                    linhas.append("")
                    linhas.append(stats)
                except:
                    pass
                linhas.append("K12 continua monitorando...")

                await enviar("\n".join(linhas))

                # Salvar timestamp do diagnóstico
                with open(diag_file, "w") as f:
                    json.dump({"ts": now}, f)
        except Exception as e:
            logger.warning(f"Diag automático: {e}")

        try:
            import funil_ciclo
            funil_ciclo.gravar(todos_resultados, fs_rejeitados, 0)
        except Exception as e:
            logger.warning(f"FUNIL_CICLO: {e}")
        _rodar_short_shadow(wl)
        return

    # Anti-repetição 2h + limite diário + anti-correlação
    # cache -> ja foi um TRADE REAL registrado (so sai se o candidato
    # puder virar operacao de novo). RFC_K12_CARTAO_OPERACIONAL_V2: o
    # cache de cooldown do cartao informativo foi eliminado com o proprio
    # cartao informativo.
    cache_file = os.path.join(BOT_DIR, "k11_cache.json")
    dia_file   = os.path.join(BOT_DIR, "k11_dia.json")

    def _salvar_cache_agora():
        # RFC anti-duplicata 24/08: antes o cache so era salvo em disco UMA
        # vez, no fim do ciclo inteiro (depois de processar todos os
        # aprovados + bloco APEX). Se o processo fosse morto no meio disso
        # (ex.: restart do bot durante um deploy) DEPOIS de enviar um sinal
        # mas ANTES de chegar nessa escrita final, a entrada no cache se
        # perdia -- o proximo ciclo via o candle 1h ainda fechado (mesma
        # entrada) e reenviava o MESMO sinal (caso real: ASTER 20:10,
        # dois cartoes pro mesmo candle). Agora salva imediatamente apos
        # cada envio, com escrita atomica (tmp+replace, igual trade_tracker).
        try:
            tmp = cache_file + f".{os.getpid()}.tmp"
            with open(tmp, "w") as f:
                json.dump(cache, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, cache_file)
        except Exception as e:
            logger.warning(f"Cache anti-repeticao: falha ao salvar imediatamente ({e})")

    try:
        cache = json.load(open(cache_file)) if os.path.exists(cache_file) else {}
        now = t.time()
        cache = _podar_cache_vencido(cache, now)
    except:
        cache = {}

    # Controle diário — máximo 20 sinais/dia
    from datetime import datetime, timezone, timedelta
    hoje = (datetime.now(timezone.utc) - timedelta(hours=3)).strftime("%d/%m/%Y")
    try:
        dia_data = json.load(open(dia_file)) if os.path.exists(dia_file) else {}
        if dia_data.get("data") != hoje:
            dia_data = {"data": hoje, "count": 0, "ativos": []}
    except:
        dia_data = {"data": hoje, "count": 0, "ativos": []}

    # MODO AVALIAÇÃO (config.K12_EXPOSICAO_LIVRE_AVALIACAO): teto diário
    # acompanha a flag (50 na avaliação / 5 operacional). O limite por
    # ciclo (aprovados[:3]) permanece: é throughput, não exclusão (não
    # emitidos são reavaliados no próximo ciclo).
    try:
        from config import K12_EXPOSICAO_LIVRE_AVALIACAO as _K12_LIVRE
    except Exception:
        _K12_LIVRE = False
    MAX_DIA = _max_dia_sinais(_K12_LIVRE)

    # STRUCTURE WATCHER
    try:
        from structure_watcher import verificar_quebra_estrutura
        import ccxt as _ccxt
        _exch = _ccxt.mexc({"enableRateLimit": True, "options": {"defaultType": "swap"}})
        reversoes = verificar_quebra_estrutura(_exch)
        for rev in reversoes:
            if rev.get("aviso_apenas"):
                await enviar(rev["msg"])
            else:
                # PERFIL K12_SOMENTE_LONG_30M: com o perfil ativo, quebra de
                # estrutura de LONG aberto vira so aviso (acima); nao emite
                # mais card SHORT de reversao.
                if K12_SOMENTE_LONG_30M:
                    logger.info(
                        f"K12 PERFIL LONG_30M: reversao SHORT {rev.get('symbol','?')} bloqueada"
                    )
                    continue
                # formatar_cartao já vem do import de módulo (topo do arquivo).
                # NÃO reimportar aqui: um import local dentro de main() faz o
                # Python tratar o nome como variável local em TODA a função,
                # inclusive antes desta linha — foi exatamente isso que
                # causou o UnboundLocalError no envio normal (linha ~350),
                # assim que o primeiro sinal real desde 13/08 chegou lá.
                if bloquear_emissao(rev, "REVERSAO_ESTRUTURA", logger=logger):
                    continue
                cartao_rev = formatar_cartao(rev, bot_name="K12")
                if cartao_rev:
                    await enviar(cartao_rev)
                    logger.info(f"K12 REVERSAO: {rev['symbol']} SHORT")
    except Exception as e:
        logger.warning(f"STRUCTURE_WATCHER: {e}")

    enviados = 0
    chaves_enviadas_normal = set()  # p/ dedupe do envio APEX logo abaixo

    # ── ENVIO TradingView (Melhores Sinais) ──────────────────────────────
    try:
        tv_enviados = await enviar_multiplos_tradingview(aprovados)
        if tv_enviados > 0:
            logger.info(f"K12 TradingView: {tv_enviados} sinal(is) premium enviado(s)")
    except Exception as e:
        logger.warning(f"TradingView webhook: {e}")

    for sinal in aprovados[:3]:
        # Limite diário
        if dia_data["count"] >= MAX_DIA:
            logger.info(f"K12: limite diário {MAX_DIA} atingido")
            break

        chave = _chave_sinal(sinal)
        sym_base = sinal['symbol'].replace("/USDT:USDT","")

        # Anti-repetição 2h (operacional — trade real ja emitido)
        if _avaliar_cache(chave, cache) == "OPERACIONAL_BLOQUEADO":
            sinal["repetido"] = "enviado nas ultimas 2h"
            continue

        # Anti-correlação — não enviar LONG e SHORT do mesmo ativo no mesmo dia
        if sym_base in dia_data["ativos"]:
            logger.info(f"K12: {sym_base} já operado hoje — pulando correlação")
            sinal["repetido"] = "ativo ja operado hoje"
            continue

        # ── SIGNAL VALIDATOR — RFC Sync ─────────────────────────────────
        try:
            from signal_validator import validar
            sinal = validar(sinal)
            if not sinal.get("valido", True):
                reason = sinal.get("block_reason", "UNKNOWN")
                logger.warning(f"SIGNAL_VALIDATOR: {sinal['symbol']} BLOQUEADO — {reason}")
                continue
        except Exception as e:
            logger.warning(f"SIGNAL_VALIDATOR: erro na validação ({e}) — sinal liberado por fallback")
        # ─────────────────────────────────────────────────────────────────────

        # ── MODO OPERÁVEL REAL — RFC 29/08 ──────────────────────────────
        # Módulo FINAL de liberação. Roda depois de motor+Final
        # Selector+signal_validator já terem aprovado — se bloquear aqui,
        # o sinal NÃO é enviado nem registrado, só logado (motivos_bloqueio).
        # RFC_K12_CARTAO_OPERACIONAL_V2: bloqueio por exposição cheia também
        # é só log — nenhum sinal não executável vira notificação.
        avaliacao = None
        try:
            import modo_operavel
            avaliacao = modo_operavel.avaliar(sinal, contexto_mercado=contexto_mercado)
            if not avaliacao["operar"]:
                motivos_txt = "; ".join(avaliacao["motivos_bloqueio"])
                sinal["modo_motivos"] = avaliacao["motivos_bloqueio"]
                if avaliacao.get("apenas_exposicao"):
                    logger.info(
                        f"MODO_OPERAVEL: {sinal['symbol']} {sinal['direcao']} "
                        f"EXPOSICAO CHEIA — sinal não emitido | {motivos_txt}"
                    )
                else:
                    logger.info(
                        f"MODO_OPERAVEL: {sinal['symbol']} {sinal['direcao']} NAO OPERAVEL — "
                        + motivos_txt
                    )
                continue
        except Exception as e:
            logger.warning(f"MODO_OPERAVEL: erro na avaliação ({e}) — sinal bloqueado por segurança")
            continue

        # Sobrescreve os campos de risco do sinal com o risco% do modo
        # operavel (RFC 29/08), ANTES de registrar() — assim o trade
        # persistido reflete o risco real usado, nao o adaptativo antigo.
        # `risco_pct_perfil` guarda o valor TEORICO do tier e
        # `risco_escopo` diz se o numero do card e teorico ou efetivo
        # (RFC_K12_CONSISTENCIA_RISCO).
        sinal["risco_pct_aplicado"] = avaliacao["risco_pct_final"]
        sinal["risco_pct_perfil"] = avaliacao.get(
            "risco_pct_perfil", avaliacao["risco_pct_final"]
        )
        sinal["risco_escopo"] = avaliacao.get("risco_escopo", "EFETIVO")
        sinal["risco_usdt"] = avaliacao["risco_usdt_final"]
        sinal["posicao"] = avaliacao["posicao_final"]
        sinal["classificacao_operavel"] = avaliacao["classificacao"]
        sinal["long_contratendencia"] = bool(
            avaliacao.get("long_contratendencia", False)
        )
        if sinal["long_contratendencia"]:
            logger.info(
                f"MODO_OPERAVEL: {sinal['symbol']} LONG contra-tendencia "
                f"liberado por estrutura forte | risco {avaliacao['risco_pct_final']}%"
            )
        sinal["sinal_uid"] = _sinal_uid(sinal)
        # Telemetria (pre-deploy): preco de BTC no momento da abertura,
        # reaproveitando o fetch ja feito pelo filtro de mercado do ciclo.
        sinal["btc_preco"] = (contexto_mercado or {}).get("btc_preco")

        # HARD GATE FINAL — recalcula RR, valida geometria (direção/stop/
        # entrada/TP1/TP2) e a coerência do dimensionamento (risco% → USDT →
        # posição). Qualquer incoerência -> card NÃO é emitido. Nenhum módulo
        # posterior pode sobrescrever esta rejeição.
        if bloquear_emissao(sinal, "OPERACIONAL", logger=logger):
            continue

        # REGISTO ANTES DO ENVIO (RFC K12_LIVRE §5/§8): o cartão só pode
        # afirmar "REGISTRADO" se a linha já existir no tracker. Falha de
        # registo nunca é apresentada como execução — vira estado honesto
        # no cartão + motivo real no log. `registrar()` é idempotente por
        # sinal_uid (mesmo candle nunca vira duas linhas).
        trade_id, estado_txt, reg_erro = _registrar_e_estado(sinal, registrar)
        if reg_erro is not None:
            logger.warning(f"Tracker: registo de {sinal['symbol']} falhou — {reg_erro}")
        else:
            logger.info(
                f"K12 #{trade_id}: {sinal['symbol']} {sinal['direcao']} "
                f"score={sinal['score']}"
            )
            try:
                import shadow_tracker
                shadow_tracker.marcar_aprovado_real(sinal, trade_id)
            except Exception as e:
                logger.warning(f"SHADOW marcar_aprovado_real: {e}")
        sinal["estado_operacao"] = estado_txt

        cartao = formatar_cartao_operavel(sinal, avaliacao)
        if cartao:
            # Auditoria GATE 10/10
            try:
                from datetime import datetime, timezone
                aud = sinal.get("audit_10of10") or {}
                kind = sinal.get("audit_10of10_kind") or {}
                linhas = ["===== GATE 10/10 =====", sinal.get("symbol",""), "="*21]
                linhas.append(
                    "VALORES score=%s rvol=%.2f eq=%s rr=%s"
                    % (sinal.get("score"), sinal.get("rvol") or 0,
                       sinal.get("entry_quality"), sinal.get("rr"))
                )
                if aud:
                    for k, v in aud.items():
                        linhas.append(f"{kind.get(k, 'GATE'):<8} {k:<18} {v}")
                else:
                    linhas.append("(auditoria indisponivel)")
                linhas.append("=====================")
                with open(os.path.join(BOT_DIR, "gate_audit.log"), "a", encoding="utf-8") as fa:
                    fa.write(datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC") + "\n" + "\n".join(linhas) + "\n\n")
            except Exception as e:
                logger.warning(f"Audit log: {e}")

            await enviar(cartao)
            # Anti-duplicata gravada de forma síncrona, logo após o envio,
            # para não perder a janela de 2h se o processo morrer no meio.
            _registrar_cache(chave, cache, t.time())
            _salvar_cache_agora()
            chaves_enviadas_normal.add(chave)
            try:
                _funnel.incrementar("EMITTED")
            except Exception:
                pass
            enviados += 1
            await asyncio.sleep(2)

    # K11 APEX — envio do card especial (shadow mode, RFC APEX v1 20/08).
    # Se o mesmo sinal ja foi mandado pelo fluxo normal acima (mesma chave),
    # nao registra de novo — so complementa com o card especial. Se o APEX
    # achou algo que o fluxo normal NAO mandou (ex.: Final Selector rejeitou),
    # registra aqui pela primeira vez.
    if apex_resultado:
        apex_sinal = apex_resultado["sinal"]
        sym_apex_base = apex_sinal['symbol'].replace("/USDT:USDT", "").replace("/USDT", "")
        chave_apex = f"{apex_sinal['symbol']}_{apex_sinal['direcao']}_{apex_sinal['timeframe']}"
        apex_sinal["sinal_uid"] = _sinal_uid(apex_sinal)
        _perfil_apex_ok, _perfil_apex_motivo = perfil_permite_sinal(
            apex_sinal, K12_SOMENTE_LONG_30M
        )

        # Anti-repetição do APEX: um mesmo symbol+direção não deve ser
        # reenviado enquanto já existir uma posição ABERTA registrada, nem
        # dentro do cache de 2h (mesma janela usada pelo fluxo normal).
        # Só gera um novo card quando a posição anterior fechar (TP/STOP/BE)
        # ou passarem as 2h.
        apex_ja_ativo = False
        try:
            from trade_tracker import _carregar as _carregar_trades_apex
            for tr in _carregar_trades_apex():
                if (tr.get("resultado") == "ABERTO" and tr.get("is_apex")
                        and tr.get("symbol") == sym_apex_base
                        and tr.get("direcao") == apex_sinal['direcao']):
                    apex_ja_ativo = True
                    break
        except Exception as e:
            logger.warning(f"APEX checar posição ativa: {e}")

        if apex_ja_ativo:
            logger.info(f"K12 APEX: {sym_apex_base} já tem posição ABERTA — não reenviando")
        elif chave_apex in cache:
            logger.info(f"K12 APEX: {sym_apex_base} já enviado nas últimas 2h — não reenviando")
        elif not _perfil_apex_ok:
            logger.info(
                f"K12 APEX: {sym_apex_base} bloqueado pelo perfil LONG_30M — {_perfil_apex_motivo}"
            )
        else:
            # RFC_APEX_EMISSAO_VALIDATOR — o lente APEX emitia o card SEM
            # validar() (frescor do candle/preço) e SEM modo_operavel, ao
            # contrário do fluxo normal (runner.py:729 e :745). Caso real:
            # trade 59 (MAGIC) saiu com candle de 81.6min (limite 75min) 1s
            # depois de DRAM ser bloqueado como STALE no mesmo ciclo.
            # Reaproveita os gates já existentes — nenhum threshold novo.
            apex_pode_emitir = True
            try:
                from signal_validator import validar as _validar_apex
                apex_sinal = _validar_apex(apex_sinal)
                if not apex_sinal.get("valido", True):
                    logger.warning(
                        f"SIGNAL_VALIDATOR(APEX): {apex_sinal['symbol']} "
                        f"BLOQUEADO — {apex_sinal.get('block_reason') or 'UNKNOWN'}"
                    )
                    apex_pode_emitir = False
            except Exception as e:
                logger.warning(
                    f"SIGNAL_VALIDATOR(APEX): erro na validação ({e}) — sinal liberado por fallback"
                )

            if apex_pode_emitir:
                try:
                    import modo_operavel
                    avaliacao_apex = modo_operavel.avaliar(
                        apex_sinal, contexto_mercado=contexto_mercado
                    )
                    if not avaliacao_apex["operar"]:
                        logger.info(
                            f"MODO_OPERAVEL(APEX): {apex_sinal['symbol']} "
                            f"{apex_sinal['direcao']} NAO OPERAVEL — "
                            + "; ".join(avaliacao_apex["motivos_bloqueio"])
                        )
                        apex_pode_emitir = False
                    else:
                        # Só a classificação: risco/posicao do APEX permanecem
                        # os do engine (nenhuma mudança de dimensionamento —
                        # RFC_APEX_EMISSAO_VALIDATOR). Guardamos apenas o
                        # risco TEORICO do tier para deixar a divergência
                        # visível no registro (RFC_K12_CONSISTENCIA_RISCO).
                        apex_sinal["classificacao_operavel"] = avaliacao_apex["classificacao"]
                        apex_sinal["risco_pct_perfil"] = avaliacao_apex.get(
                            "risco_pct_perfil", avaliacao_apex["risco_pct_final"]
                        )
                        apex_sinal["risco_escopo"] = "EFETIVO"
                except Exception as e:
                    logger.warning(
                        f"MODO_OPERAVEL(APEX): erro na avaliação ({e}) — sinal bloqueado por segurança"
                    )
                    apex_pode_emitir = False

            # HARD GATE FINAL APEX — último ponto antes do card "SETUP PREMIUM".
            # RR real recalculado de entry/stop/tp2; fora de [2.0, 3.0] bloqueia
            # com RR_OUT_OF_RANGE. Também exige EQ>=75, BOS/CHoCH, liquidez/zona
            # institucional e timeframe principal 30m. SOFT_FILTERS_MODE não
            # bypassa este gate (módulo puro, não lê flags de modo).
            if not apex_pode_emitir:
                pass
            elif bloquear_emissao(apex_sinal, "APEX_PREMIUM", logger=logger):
                pass
            else:
                try:
                    import apex_formatter
                    # REGISTO ANTES DO ENVIO (RFC K12_LIVRE §5/§8) — mesmo
                    # caminho do fluxo normal: estado real no cartão, falha
                    # de tracker nunca vira "executado". Se o sinal já foi
                    # registrado pelo fluxo normal deste ciclo, reaproveita
                    # o trade existente (registrar() é idempotente por uid).
                    trade_id_apex, estado_apex, reg_erro_apex = _registrar_e_estado(
                        apex_sinal, registrar
                    )
                    if reg_erro_apex is not None:
                        logger.warning(
                            f"Tracker(APEX): registo de {apex_sinal['symbol']} falhou — {reg_erro_apex}"
                        )
                    elif chave_apex in chaves_enviadas_normal:
                        logger.info(
                            f"K12 APEX: {apex_sinal['symbol']} já registrado pelo fluxo normal deste ciclo"
                        )
                    else:
                        logger.info(
                            f"K12 APEX #{trade_id_apex}: {apex_sinal['symbol']} "
                            f"{apex_resultado['apex_tipo']} score={apex_resultado['apex_score']}"
                        )
                        try:
                            import shadow_tracker
                            shadow_tracker.marcar_aprovado_real(apex_sinal, trade_id_apex)
                        except Exception as e:
                            logger.warning(f"SHADOW marcar_aprovado_real (apex): {e}")
                    apex_sinal["estado_operacao"] = estado_apex

                    cartao_apex = apex_formatter.formatar_apex_cartao(apex_sinal, apex_resultado)
                    await enviar(cartao_apex)
                    cache[chave_apex] = t.time()
                    _salvar_cache_agora()
                    if chave_apex not in chaves_enviadas_normal:
                        try:
                            _funnel.incrementar("EMITTED")
                        except Exception:
                            pass
                        enviados += 1
                except Exception as e:
                    logger.warning(f"APEX envio: {e}")

    # Escrita final removida — agora _salvar_cache_agora() ja persiste
    # imediatamente apos cada envio (ver comentario acima da funcao).

    logger.info(f"K12: {enviados} sinais enviados")
    try:
        import funil_ciclo
        funil_ciclo.gravar(todos_resultados, fs_rejeitados, enviados)
    except Exception as e:
        logger.warning(f"FUNIL_CICLO: {e}")
    try:
        logger.info(f"K12 PIPELINE FUNNEL: {_funnel.resumo_texto()}")
    except Exception as e:
        logger.warning(f"PIPELINE_FUNNEL log: {e}")

    _rodar_short_shadow(wl)

async def verificar_relatorios():
    """Envia relatório 2h e resumo diário às 23:30 BRT."""
    from trade_tracker import relatorio_2h, relatorio_diario, enviar_telegram
    from datetime import datetime, timezone, timedelta

    now_brt = datetime.now(timezone.utc) - timedelta(hours=3)
    h = now_brt.hour
    m = now_brt.minute

    # Relatório a cada 2h (00,02,04,06,08,10,12,14,16,18,20,22h)
    if m < 6 and h % 2 == 0:
        rel = relatorio_2h()
        enviar_telegram(rel)
        logger.info(f"Relatório 2h enviado — {h:02d}h BRT")
        # V58.1 FASE 1 — relatório interno de gestão pós-entrada (BE+TP1,
        # trailing OFF). Apenas log de auditoria; não vai ao Telegram.
        try:
            from trade_tracker import relatorio_fase1
            logger.info(relatorio_fase1())
        except Exception as e:
            logger.warning(f"Relatório FASE 1: {e}")

    # Resumo diário às 23:30 BRT
    if h == 23 and 29 <= m <= 34:
        rel = relatorio_diario()
        enviar_telegram(rel)
        logger.info("Resumo diário enviado — 23:30 BRT")
        # K11 APEX — progresso da coorte de validação (shadow mode, RFC APEX v1).
        try:
            from trade_tracker import relatorio_apex_progresso
            rel_apex = relatorio_apex_progresso()
            enviar_telegram(rel_apex)
            logger.info("Relatório APEX (progresso) enviado — 23:30 BRT")
        except Exception as e:
            logger.warning(f"Relatório APEX: {e}")
        # K11 SHADOW — relatorios de auditoria (RFC 21/08). So o dashboard
        # geral vai pro Telegram; a analise por motivo/combinacoes fica so
        # em log (texto longo, mais util revisado sob demanda que enviado
        # todo dia).
        try:
            import shadow_tracker
            enviar_telegram(shadow_tracker.relatorio_shadow())
            logger.info("Relatório SHADOW enviado — 23:30 BRT")
            logger.info(shadow_tracker.relatorio_por_motivo())
            logger.info(shadow_tracker.relatorio_combinacoes())
        except Exception as e:
            logger.warning(f"Relatório SHADOW: {e}")

if __name__ == "__main__":
    async def run():
        await main()
        await verificar_relatorios()
    asyncio.run(run())
