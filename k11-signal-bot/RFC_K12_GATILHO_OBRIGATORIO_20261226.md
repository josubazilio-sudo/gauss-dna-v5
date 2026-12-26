# RFC K12: gatilho senior obrigatorio (26/12/2026)

**Objetivo e motivacao:** pedido do usuario: so emitir sinal com volume entrando, medias se afastando e suporte/resistencia observados.
**Arquivos:** gatilho_senior.py, config.py, test_gatilho_senior.py.
**Regras:** sequencia anterior (captura, cruzamento EMA10x21, MACD, EMA50, preco nao esticado, volume >= 1.2x, BTC H4) mais EMA10-21 se afastando e 1.0 ATR livre ate o pivo (2 velas cada lado, 100 velas) a frente.
**Impacto:** muito menos sinais, talvez dias sem nenhum.
**Riscos:** sem replay nem backtest; o 1.0 ATR e escolha inicial, nao validada.
**Implementacao:** flag passa a True por padrao.
**Rollback:** GATILHO_SENIOR_EXIGIR=false no k12.yml, ou reverter o commit.
**Aceitacao:** 50 trades fechados em simulacao antes de usar dinheiro real.
