# RFC K12: entrada por continuacao (26/12/2026)

**Objetivo e motivacao:** pedido do usuario: sinalizar movimentos em andamento (medias cruzadas ou repique na EMA50) sem exigir captura de liquidez.
**Arquivos:** gatilho_senior.py, trade_tracker.py (grava gatilho_texto), test_gatilho_senior.py.
**Regras:** cruzamento EMA10x21 ou repique rejeitado na EMA50 nas ultimas 6 velas, mais medias se afastando, MACD a favor, lado certo da EMA50, ate 1.0 ATR da EMA21, 1.0 ATR livre, volume >= 1.2x e veto BTC.
**Impacto:** mais sinais. Os filtros anteriores do motor continuam valendo.
**Riscos:** sem replay nem backtest.
**Rollback:** reverter o commit.
**Aceitacao:** medir separado (gatilho_texto comeca com "continuacao"), 50 fechados em simulacao.
