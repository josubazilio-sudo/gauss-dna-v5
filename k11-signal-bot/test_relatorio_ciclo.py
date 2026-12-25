import trade_tracker as tt


def test_contagem_antiga_fica_fora(monkeypatch):
    base = {"symbol": "X", "direcao": "LONG", "timeframe": "30m", "score": 90, "rvol": 1.5}
    antigo = {**base, "data": "25/12/2026", "hora": "19:35", "resultado": "STOP", "r_obtido": -1}
    novo = {**base, "data": "26/12/2026", "hora": "08:00", "resultado": "TP2", "r_obtido": 2}
    monkeypatch.setattr(tt, "_carregar", lambda: [antigo, novo])
    rel = tt.relatorio_2h()
    assert "Total: 1 sinais" in rel and "Losses: 0" in rel and "1/50" in rel
