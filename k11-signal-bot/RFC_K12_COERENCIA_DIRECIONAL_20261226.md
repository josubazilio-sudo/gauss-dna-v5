# RFC — Coerencia direcional do K12 (26/12/2026)

**Objetivo / motivacao:** corrigir sinais contra o movimento, atrasados ou sem reversao confirmada.

**Mudancas**
- Motor analisa velas reais (antes Heikin Ashi no TF principal).
- Estrutura por direcao; captura = pavio atravessa o nivel e fecha de volta (definicao unica).
- Gatilho: cruzamento estritamente apos a captura; MACD com sinal compativel; distancia da EMA21
  em valor absoluto; sem pivo confirmado bloqueia; mais de 4 velas seguidas a favor bloqueia
  (valor novo, escolhido sem backtest); falha ao validar BTC H4 bloqueia.
- Veto BTC H4 espelhado (LONG passa a usar a mesma regra do SHORT, com EMA21).
- Continuacao desligada (GATILHO_CONTINUACAO=False): a missao exige captura + cruzamento posterior.
- Aviso antecipado de SHORT nao sai com o gatilho obrigatorio.

**Inalterado:** RR 2-3, TP1 30%, TP2 70%, BE 1.5R em H1 fechado, trailing desligado, timeout 168h,
banca, risco, .env, historico e posicoes abertas. short_shadow_engine segue em Heikin Ashi.

**Riscos:** bem menos sinais; rompimento para topo/fundo novo fica sem pivo e e bloqueado.

**Aceitacao:** testes passando; replay com candles reais MEXC (PENDENTE); aprovacao do usuario.

**Rollback:** nao fazer merge, ou reverter o commit.
