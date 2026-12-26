import os
import tempfile
from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

# Paths base — Windows/Linux/VPS (compatibilidade; antes só /root/...)
BOT_DIR = os.path.dirname(os.path.abspath(__file__))
TMP_DIR = tempfile.gettempdir()

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
_raw = os.getenv("ALLOWED_CHAT_IDS", "")
ALLOWED_CHAT_IDS = [int(x.strip()) for x in _raw.split(",") if x.strip()] if _raw else []

EXCHANGE = "mexc"
BANCA    = float(os.getenv("BANCA", "90.0"))
RISCO_PCT = float(os.getenv("RISCO_PCT", "3.0"))

ALAVANCAGEM_POR_REGIME = {
    "Bull Trend": 25, "Bear Trend": 25,
    "Transição": 15, "Range": 10,
    "Alta Volatilidade": 8, "Baixa Volatilidade": 12,
}

# Gate Entry Quality (EQ) — bloquear late entry
# Operacional: EQ >= 75 (inalterável). Default alinhado a final_emission_gate /
# final_selector.APEX_EQ_MIN / modo_operavel.EQ_MIN_ACEITAVEL.
ENTRY_QUALITY_BLOCK = os.getenv("ENTRY_QUALITY_BLOCK", "True").strip().lower() in ("1", "true", "yes", "on")
ENTRY_QUALITY_MIN   = float(os.getenv("ENTRY_QUALITY_MIN", "65"))
K11_OURO_MIN_EQ     = float(os.getenv("K11_OURO_MIN_EQ", "85"))


# ==== GATE 10/10 (qualidade sobre quantidade) ====
# Default False (HEAD / config_vps): gates extras 10/10 (RVOL>=1.80, RR>=2.50,
# H4/flow/momentum) NAO fazem parte da config operacional (stages: EQ>=75,
# RVOL>=0.50, ADX>=18, MACD, RR[2.0,3.0], H1, estrutura). Ligar so via .env.
MODO_10_10         = os.getenv("MODO_10_10", "False").strip().lower() in ("1", "true", "yes", "on")
RVOL_MIN_10        = float(os.getenv("RVOL_MIN_10", "1.80"))
# RFC correcao-15m5m 25/08 — RVOL_MIN_10=1.80 foi calibrado sobre o
# comportamento de RVOL em 30m/1h (janela de 20 velas = 10-20h de historico).
# Em 5m/15m a mesma janela cobre so 100-300min; RVOL medido real nesses TFs
# (candidatos com score>=70, amostra real 25/08) tem mediana 0.96-1.10, nao
# 1.80 — o piso antigo bloqueava 93-96% dos candidatos so por isso. Piso
# separado, so para 5m/15m, calibrado no p40-p50 real observado.
RVOL_MIN_10_RAPIDO = float(os.getenv("RVOL_MIN_10_RAPIDO", "1.00"))
SCORE_OURO_10      = float(os.getenv("SCORE_OURO_10", "90"))
SCORE_PRATA_10     = float(os.getenv("SCORE_PRATA_10", "80"))
RR_MIN_10          = float(os.getenv("RR_MIN_10", "2.50"))
EXIGE_ESTRUTURA_10 = os.getenv("EXIGE_ESTRUTURA_10", "True").strip().lower() in ("1", "true", "yes", "on")
EXIGE_TENDENCIA_10 = os.getenv("EXIGE_TENDENCIA_10", "True").strip().lower() in ("1", "true", "yes", "on")
EXIGE_FLOW_10      = os.getenv("EXIGE_FLOW_10", "True").strip().lower() in ("1", "true", "yes", "on")
EXIGE_MOMENTUM_10  = os.getenv("EXIGE_MOMENTUM_10", "True").strip().lower() in ("1", "true", "yes", "on")
EXIGE_ENTRY_50_10  = os.getenv("EXIGE_ENTRY_50_10", "True").strip().lower() in ("1", "true", "yes", "on")
ENTRY_50_PCT_10    = float(os.getenv("ENTRY_50_PCT_10", "0.50"))

# ==== SOFT FILTERS MODE (RFC reequilibrio 22/08) ====
# Decisao explicita do usuario, CONTRA a evidencia do Shadow Tracking na
# data desta mudanca (270 candidatos bloqueados resolvidos: WR 18.5%,
# PF 0.45, Exp -0.447R -- toda categoria de bloqueio negativa). Default
# False preserva o comportamento estrito de sempre; so muda algo se
# explicitamente ligado no .env. Ver k10_engine.py para o que cada filtro
# soft faz (penalidade de score em vez de bloqueio duro) e o que continua
# HARD (SHORT, estrutura BOS/CHoCH, RR minimo, H4 contra tendencia FORTE,
# RVOL muito baixo, ADX/RSI extremos, K12 extensao/candle).
SOFT_FILTERS_MODE = os.getenv("SOFT_FILTERS_MODE", "False").strip().lower() in ("1", "true", "yes", "on")
# RFC frequencia-sinais 23/08: piso e cap recalibrados com dado real (51
# candidatos reais, 22h, symbols BNB/XLM/WLD/FIL/ONDO/FARTCOIN/SPX500 citados
# pelo usuario). Achado: penalidades soft empilham sem limite (EMA+MACD+
# zona+RVOL simultaneos = ate 45pts), o que matava candidatos de score
# 85-99 mesmo com toda estrutura real confirmada (BOS, RR>=3, RVOL bom) --
# um bloqueio silencioso via o piso agregado, nao um filtro individual.
# Cap de 25 + piso 60 testados contra os 51 candidatos reais: aprova 8/51,
# TODOS com score>=87, ZERO candidato fraco (score<70) passa. Antes (piso
# 70, sem cap): so 2/51 aprovavam.
QUALITY_FINAL_MIN = float(os.getenv("QUALITY_FINAL_MIN", "50"))

# RFC timeout-trade 27/08 — achado real: 2 trades (TTWOSTOCK #296, INDA
# #388) ficaram 20 dias ABERTO sem nunca bater TP nem stop, lateralizados
# numa faixa estreita. Nao e bug (simbolos respondem normal na exchange),
# e mercado genuinamente parado — mas o sistema nao tinha nenhum mecanismo
# de expiracao, entao a alocacao de risco ficava presa indefinidamente.
# Valor conservador: amostra real de duracao de trades ja resolvidos
# (30m: n=5, max=6.9h; 1h: n=3, max=36.6h) e pequena demais para calibrar
# um percentil com confianca, entao o timeout foi fixado bem acima de
# qualquer duracao normal observada (7 dias = 168h) para so pegar casos
# genuinamente presos, sem fechar trades normais cedo demais.
TRADE_TIMEOUT_HORAS = float(os.getenv("TRADE_TIMEOUT_HORAS", "168"))
SOFT_PENALTY_MAX   = float(os.getenv("SOFT_PENALTY_MAX", "25"))   # teto da penalidade soft somada
RVOL_HARD_MIN      = float(os.getenv("RVOL_HARD_MIN", "0.30"))    # abaixo disso, bloqueia mesmo em soft mode

# RFC short-early-telegram 24/09 — envio dos cards "K12 SHORT EARLY" (estagio 1,
# warning) ao Telegram. Com a flag desligada (default) a coleta continua
# gravando short_early_state.json / short_early_metrics.jsonl e o diagnostico
# segue no log; so o texto deixa de sair para o chat, que passa a receber
# apenas sinais aprovados. Ligar em .env com SHORT_EARLY_ENVIO_ATIVO=True.
SHORT_EARLY_ENVIO_ATIVO = os.getenv("SHORT_EARLY_ENVIO_ATIVO", "False").strip().lower() in ("1", "true", "yes", "on")

# ==== MODO AVALIAÇÃO — EXPOSIÇÃO LIVRE (05/10/2026) ====
# Desativa TEMPORARIAMENTE o cap de EXPOSICAO_MAX_POR_DIRECAO (2 por direção)
# do modo_operavel §10 enquanto o K12 está em fase de AVALIAÇÃO: um sinal que
# passa nos gates de qualidade continua OPERÁVEL e é registrado normalmente,
# sem virar cartão "K12 INFORMATIVO — EXPOSIÇÃO CHEIA".
#   True  = exposição livre (nenhum bloqueio por quantidade de posições abertas)
#   False = comportamento normal: máximo de 2 LONG + 2 SHORT abertos
# Só o CAP de quantidade é afetado — EQ, RVOL, BOS/CHoCH, liquidez, zona
# institucional, H1/H4, EMA, MACD, volume, RR, entrada, stop, TP1/TP2, BE,
# risco %, dimensionamento, APEX, timing, MODO_10_10, STOP_DUPLO,
# RISCO_ADAPTATIVO e a integridade do k11_trades.json continuam valendo.
# Reversão: K12_EXPOSICAO_LIVRE_AVALIACAO=false no .env (local e VPS).
K12_EXPOSICAO_LIVRE_AVALIACAO = os.getenv("K12_EXPOSICAO_LIVRE_AVALIACAO", "True").strip().lower() in ("1", "true", "yes", "on")

# ==== UNIVERSO — BLOQUEIO DE CLASSE TYPE-2 MEXC (RFC_AUDITORIA_PERFORMANCE_K12_20261013) ====
# Exclui do scan os perpétuos MEXC "type-2" (tokenizados de ações/ETF/índice,
# ex.: AAPLSTOCK, TESLA, ROBINHOOD, SOXL, NAS100) — classe negativa na
# auditoria 13/10: 54 fechados, PF 0,75, −9,13R, negativa em IS e OOS.
# A flag é lida em watchlist.get_watchlist() (caminho único do runner).
#   True  = universo apenas crypto type-1 (e demais filtros existentes)
#   False = universo completo, como antes (rollback)
# Desligar: UNIVERSO_BLOQUEAR_STOCK=false no .env.
UNIVERSO_BLOQUEAR_STOCK = os.getenv("UNIVERSO_BLOQUEAR_STOCK", "True").strip().lower() in ("1", "true", "yes", "on")

# ==== RFC_K12_GATE_LONG_E2 (15/10/2026) — BLOQUEIO DE ENTRADAS LONG ========
# Hipótese E2 da auditoria quantitativa 15/10 (números re-executados após a
# correção do bug de unidade): livro 199 fechados dá LONG PF 0,576 / -36,29R
# e SHORT PF 1,728 / +30,30R; replay E2 (sem LONG) dá +31,23R com OOS
# +25,57R e IC95% [0,14; 0,62] (exclui 0).
#   True  = NOVAS entradas LONG deixam de ser emitidas (papel/avaliação).
#           SHORTs, stops, TPs, BE, risco, APEX e contabilidade NÃO mudam.
#   False = comportamento atual de produção (PADRÃO SEGURO, idêntico ao baseline)
# Atua ANTES do registro: nenhuma posição aberta é alterada ou fechada.
# Contrapartida: cada LONG bloqueado é registrado em k11_long_gate_log.json
# (idempotente) para a comparação paper A/B/C — ver RFC_K12_GATE_LONG_E2.
# Reversão: LONG_GATE_ATIVO=false no .env (local e VPS).
LONG_GATE_ATIVO = os.getenv("LONG_GATE_ATIVO", "False").strip().lower() in ("1", "true", "yes", "on")

# Gatilho Senior (25/12). False = so marca o cartao, nada e bloqueado.
# True = so emite o que cumpre a sequencia completa.
GATILHO_SENIOR_EXIGIR = os.getenv("GATILHO_SENIOR_EXIGIR", "False").strip().lower() in ("1", "true", "yes", "on")

# ==== RFC_K12_LONG_CONTRATENDENCIA_ESTRUTURA (06/12/2026) ====
# Permite LONG contra H1/H4 SOMENTE com estrutura forte (BOS + liquidez +
# zona), RVOL >= 1.0, entrada não esticada, EQ >= 65 e RR em [2.0, 3.0].
#   True  = exceção ativa (risco reduzido de 0.50% por operação)
#   False = comportamento de produção atual (padrão seguro)
# Reversão: K12_LONG_CONTRATENDENCIA_ESTRUTURA=false no .env e reiniciar.
K12_LONG_CONTRATENDENCIA_ESTRUTURA = os.getenv(
    "K12_LONG_CONTRATENDENCIA_ESTRUTURA", "False"
).strip().lower() in ("1", "true", "yes", "on")

# ==== K12_PERFIL_LONG_30M (RFC 25/12/2026) ====
# Corte empirico no ledger real de producao (66 trades fechados):
#   SHORT      -20,15R  PF 0,23  (31 trades)
#   LONG 1h     -5,00R  PF 0,62  (17 trades)
#   LONG 30m    +5,66R  PF 1,56  (18 trades) -> unico corte positivo
#   LONG 30m sem APEX: +7,25R PF 2,20 (13 trades; APEX 30m = -1,59R PF 0,60)
#   True  = emite SOMENTE LONG 30m do fluxo normal. Bloqueia na emissao:
#           SHORT, LONG 1h, cards APEX, reversoes SHORT do structure_watcher
#           e alertas SHORT EARLY. Engine, gates, shadow e historico seguem
#           inalterados (nada e recalculado; so o que vira card e filtrado).
#   False = comportamento anterior (LONG + SHORT, 30m + 1h, APEX).
# Reversao: K12_SOMENTE_LONG_30M=false no .env/workflow (sem mudar codigo).
K12_SOMENTE_LONG_30M = os.getenv(
    "K12_SOMENTE_LONG_30M", "False"
).strip().lower() in ("1", "true", "yes", "on")

# ==== GESTÃO DE POSIÇÃO (2026-08-10) — Trailing pós-BE + Alerta Estrutural ====
# Trailing só entra em ação DEPOIS que o BE já foi tocado (be_tocado=True) e
# nunca afrouxa o stop — só aperta a favor do trade. Se o preço voltar e
# bater no stop já trailado, fecha como "TRAIL" (positivo) em vez de "STOP".
# Default OFF — ligar só depois de acompanhar o formato em produção.
TRAILING_ATIVO          = os.getenv("TRAILING_ATIVO", "False").strip().lower() in ("1", "true", "yes", "on")
TRAILING_ATR_MULT       = float(os.getenv("TRAILING_ATR_MULT", "1.5"))
# Alerta (não fecha o trade) quando a estrutura que gerou o sinal virou
# contra (EMA10<EMA21 + MACD virou) antes de bater TP/Stop.
ESTRUTURAL_ALERTA_ATIVO = os.getenv("ESTRUTURAL_ALERTA_ATIVO", "False").strip().lower() in ("1", "true", "yes", "on")


# ==== V58.1 — GESTÃO DE TRADE PÓS-ENTRADA (fonte única de verdade) ===========
# Todas as regras de gestão (BE, TP1, trailing, BOS Age) centralizadas aqui.
# O módulo de gestão (gestao_trade.py / trade_tracker.py) importa estes
# valores. Suporte a env var com fallback centralizado — nada hardcoded.
BE_TRIGGER_R        = float(os.getenv("BE_TRIGGER_R", "1.5"))                      # só ativa BE com R >= 1.5
BE_EXIGE_H1_FECHADO = os.getenv("BE_EXIGE_H1_FECHADO", "True").strip().lower() in ("1", "true", "yes", "on")
TP1_FRACAO_VOLUME   = float(os.getenv("TP1_FRACAO_VOLUME", "0.30"))                # TP1 = 30%, restante 70% p/ TP2/trailing
BOS_AGE_MAX_CANDLES = int(os.getenv("BOS_AGE_MAX_CANDLES", "4"))                   # BOS/CHoCH real <= 4 candles

# ==== RFC_K12_TAXA_REAL_CONTABILIDADE (12/10) — taxas de transacao ============
# Fração do NOTIONAL POR LADO (entrada e saida pagam separadamente).
# Tabela central: o valor e persistido no registro na abertura (`taxa_pct`),
# depois disso nenhuma mudanca de config afeta um trade ja aberto.
TAXA_MAKER_PCT = {
    "MEXC": 0.0000,        # spot maker
    "MEXC_FUTURES": 0.0002,  # 0,02% por lado = 0,04% RTT
    "BINANCE": 0.0004,
}
TAXA_TAKER_PCT = {
    "MEXC": 0.0005,        # 0,05% por lado = 0,10% RTT
    "MEXC_FUTURES": 0.0005,  # 0,05% por lado = 0,10% RTT
    "BINANCE": 0.001,
}
TAXA_EXCHANGE_PADRAO = "MEXC_FUTURES"   # K12 opera perp MEXC (EXCHANGE="mexc", swap)
TAXA_PERFIL_PADRAO = "taker"            # execucao a mercado na ida e na volta


def taxa_pct_padrao(perfil=None, exchange=None):
    """Taxa por lado usada quando o registro nao tem `taxa_pct` persistido."""
    perfil = perfil if perfil in ("taker", "maker") else TAXA_PERFIL_PADRAO
    tabela = TAXA_TAKER_PCT if perfil == "taker" else TAXA_MAKER_PCT
    nome = exchange or TAXA_EXCHANGE_PADRAO
    if nome in tabela:
        return float(tabela[nome])
    return float(tabela.get(TAXA_EXCHANGE_PADRAO, 0.0))

# ==== STOP DUPLO + RISCO ADAPTATIVO (RFC stop-duplo 23/08) ====
# STOP1 (tecnico, extremo recente + buffer pequeno) e STOP2 (estrutural,
# extremo mais amplo + buffer maior) sao SEMPRE calculados e registrados
# (observacao), mas so passam a determinar o `stop` real (o que efetivamente
# fecha o trade em verificar_resultados_automatico) e o position sizing
# quando STOP_DUPLO_ATIVO estiver ligado. Default OFF preserva 100% o
# comportamento atual (stop = extremo tecnico de sempre). Objetivo do
# periodo OFF: acumular REGISTRO OBRIGATORIO (stop1_tocado, salvo_por_stop2,
# mfe_apos_stop1) pra medir empiricamente quantas operacoes o STOP1 mata
# que teriam batido TP, antes de ligar de vez.
STOP_DUPLO_ATIVO  = os.getenv("STOP_DUPLO_ATIVO", "False").strip().lower() in ("1", "true", "yes", "on")
STOP2_ATR_BUFFER  = float(os.getenv("STOP2_ATR_BUFFER", "1.0"))   # buffer maior que o STOP1 (0.1x ATR) -- usado quando RISCO_ADAPTATIVO_ATIVO=False

# RFC protecao-liquidez 23/08 (2a rodada) — pedido explicito do usuario:
# "se o mercado estiver fraco, menos risco; se estiver forte, stop maior
# pra chance de alvo maior". O buffer do STOP2 passa a escalar com o mesmo
# regime de saude usado no risco adaptativo (tier_qualidade) em vez de ser
# fixo pra todo sinal. So tem efeito quando RISCO_ADAPTATIVO_ATIVO=True
# (mesma flag que já liga o resto do regime de saude); com ela desligada,
# usa STOP2_ATR_BUFFER fixo, igual sempre foi.
STOP2_BUFFER_MUITO_SAUDAVEL = float(os.getenv("STOP2_BUFFER_MUITO_SAUDAVEL", "1.5"))
STOP2_BUFFER_SAUDAVEL       = float(os.getenv("STOP2_BUFFER_SAUDAVEL",       "1.2"))
STOP2_BUFFER_NORMAL         = float(os.getenv("STOP2_BUFFER_NORMAL",         "1.0"))
STOP2_BUFFER_FRACO          = float(os.getenv("STOP2_BUFFER_FRACO",          "0.6"))

# Risco adaptativo por regime de saude — reaproveita a classificacao de
# qualidade ja existente (tier_qualidade: APEX/PRO/SETUP/ABAIXO, RFC
# reequilibrio 22/08), nao cria criterio novo. Default OFF: risco continua
# fixo em RISCO_PCT pra todo sinal, igual sempre foi.
RISCO_ADAPTATIVO_ATIVO = os.getenv("RISCO_ADAPTATIVO_ATIVO", "False").strip().lower() in ("1", "true", "yes", "on")
RISCO_MUITO_SAUDAVEL   = float(os.getenv("RISCO_MUITO_SAUDAVEL", "6.0"))  # tier_qualidade APEX  (🔥)
RISCO_SAUDAVEL         = float(os.getenv("RISCO_SAUDAVEL",       "4.0"))  # tier_qualidade PRO   (🟢)
RISCO_NORMAL           = float(os.getenv("RISCO_NORMAL",         "3.0"))  # tier_qualidade SETUP (🟡) = RISCO_PCT default
RISCO_FRACO            = float(os.getenv("RISCO_FRACO",          "1.0"))  # tier_qualidade ABAIXO(🔴)


def _cfg_trailing(trigger, tf):
    return {"trigger_r": float(trigger), "timeframe": (tf or "").strip() or None}

# Trailing por família de setup. REVERSÃO: 2R / H1. TENDÊNCIA: 1.5R / 30M.
# BREAKOUT mantém a regra própria existente (ATR pós-BE): trigger 0 = só BE.
TRAILING_SETUPS = {
    "REVERSAO":  _cfg_trailing(os.getenv("TRAILING_TRIGGER_R_REVERSAO", "2.0"),  os.getenv("TRAILING_TIMEFRAME_REVERSAO", "1h")),
    "TENDENCIA": _cfg_trailing(os.getenv("TRAILING_TRIGGER_R_TENDENCIA", "1.5"), os.getenv("TRAILING_TIMEFRAME_TENDENCIA", "30m")),
    "BREAKOUT":  _cfg_trailing(os.getenv("TRAILING_TRIGGER_R_BREAKOUT", "0.0"),  os.getenv("TRAILING_TIMEFRAME_BREAKOUT", "")),
    "DEFAULT":   _cfg_trailing("0.0", ""),
}
