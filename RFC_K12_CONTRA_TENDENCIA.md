# RFC K12: bloquear sinal contra a tendencia (25/12/2026)

**Objetivo:** nao vender com o preco subindo nem comprar com o preco caindo.
**Motivacao:** relato do usuario; exemplo GRIFFAIN SHORT 30m de 25/12.
**Regra:** bloqueia quando EMA10 x EMA21 e o fechamento x EMA50 (velas reais
fechadas) estao ambos contra a direcao.
**Arquivos:** gatilho_senior.py, config.py, k10_engine.py, final_emission_gate.py.
**Impacto:** menos sinais. **Riscos:** sem backtest; pode barrar reversoes cedo.
**Plano:** ligado por padrao; bloqueados vao para gatilho_senior_log.ndjson.
**Rollback:** BLOQUEAR_CONTRA_TENDENCIA=false.
**Aceitacao:** nenhum cartao novo com as duas condicoes contra.
**Pendente:** homologacao, paper trading e metricas.
