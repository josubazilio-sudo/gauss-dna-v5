# RFC K12 SENIOR v1: aprovacao operacional (25/12/2026)

## Causas encontradas
1. A sequencia senior so marcava o cartao (GATILHO_SENIOR_EXIGIR=false).
2. Sweep e BOS do motor usam Heikin Ashi e o sweep aceita preco que nao fura o nivel.
3. "Zona institucional" aceitava simples reteste da EMA21.
4. APEX mantinha o risco do motor (3%); tetos em 3%.
5. Dedup so por candle+timeframe; nada impedia o mesmo ativo em outro TF ou direcao.
6. Tracker ilegivel virava lista vazia e o proximo registro apagaria o historico.
7. #106/#107: execucao com checkout antigo (ja corrigido em fe70d83).

## Mudancas
- Sequencia obrigatoria, todas as condicoes avaliadas, em velas reais: captura,
  cruzamento 10/21 apos a captura com no maximo 3 velas, MACD do lado e a favor,
  EMA50, ate 1 ATR da EMA21, volume 1.2x, BOS/CHoCH, contexto H1/H4, veto BTC
  (sem dado do BTC = bloqueia).
- Zona = apenas Order Block/FVG.
- RR: TP1 >= 2 e TP2 = 3 (tolerancia 0.05 por arredondamento de preco).
- Risco: 0.5% padrao, 0.75% maximo, inclusive APEX.
- Um trade aberto por ativo; 4h entre registros do mesmo ativo e direcao;
  trava de arquivo; tracker ilegivel bloqueia.

## Integridade (exigida antes da liberacao)
- Regras formalizadas: cruzamento com mais de 3 velas e atrasado; mesmo ativo e
  direcao somente apos 4h; sem dado valido do BTC (ausente, incompleto ou com mais
  de 9h) o sinal e bloqueado.
- livro.py: leitura estrita, trava do sistema, gravacao atomica e mesclada por id.
- Historico ausente, ilegivel ou com registros a menos: o bot para e nada e commitado.
- O registro vai ao GitHub antes do cartao; sem isso o cartao nao sai.
- So a instancia com K12_EMISSOR=true analisa e envia.
- Workflow nao sobrescreve conflitos (removido -X theirs).
- TradingView removido do ciclo (enviava sem registro). Erro no validador bloqueia.

## Riscos que permanecem
- VPS com codigo antigo ignora estas protecoes: precisa estar desligada.
- Push sem confirmacao e rede fora: pode sobrar registro aberto sem cartao.
- Falha no envio do Telegram: registro sem cartao.

## Fora do escopo
Stops, BE (ja 1.5R), indicadores, pontuacao.

## Riscos
Sem backtest. Pode ficar dias sem sinal.

## Rollback
Reverter o commit; ou GATILHO_SENIOR_EXIGIR=false (so a sequencia).

## Aceitacao
Testes aprovados. Homologacao e paper trading pendentes.

## Resultado da validacao (25/12)
- 69 testes aprovados, incluindo processos simultaneos, reinicio e dois clones git.
- Revisao independente: 8 falhas encontradas e corrigidas.
- Nao executado: ciclo real no GitHub Actions, MEXC e Telegram.
- Velas da MEXC inacessiveis neste ambiente: sem replay dos ativos e sem backtest.
- 9 cartoes (FF 30m e 1h, ETHFI, AIN, LIGHT, FOGO, EDEN, GRIFFAIN, ESPORTS): todos
  marcados "fora da sequencia" pelo proprio bot, logo 0 aprovados e 9 bloqueados.
- 78 fechados, apenas regras verificaveis no registro (risco, RR, ativo aberto):
  32 seriam barrados (5 ganhos, -15.9R); 46 nao (9 ganhos, -11.8R). Nao e backtest.
