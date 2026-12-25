import pandas as pd
import gatilho_senior as g


def serie(direcao="LONG"):
    n = 40
    df = pd.DataFrame({"low": [100.0]*n, "high": [102.0]*n, "close": [101.0]*n, "volume": [10.0]*n,
                       "ema10": [99.0]*n, "ema21": [100.0]*n, "ema50": [100.5]*n,
                       "macd_hist": [-1.0]*n, "atr": [2.0]*n})
    df.loc[36, ["low", "close", "volume"]] = [98.0, 100.5, 20.0]
    df.loc[38:, "ema10"] = 100.4
    df.loc[39, "macd_hist"] = 0.5
    if direcao == "SHORT":  # espelho em torno de 100
        low, high = df["low"].copy(), df["high"].copy()
        df["low"], df["high"] = 200-high, 200-low
        for c in ("close", "ema10", "ema21", "ema50"):
            df[c] = 200-df[c]
        df["macd_hist"] = -df["macd_hist"]
    return df


def test_sequencia_completa_nos_dois_lados():
    for d in ("LONG", "SHORT"):
        ok, texto = g.avaliar(serie(d), d)
        assert ok, texto


def test_recusas():
    casos = {"low": (36, 100.0, "captura"), "volume": (36, 10.0, "volume"),
             "macd_hist": (39, -2.0, "MACD"), "close": (39, 105.0, "esticado")}
    for col, (i, v, motivo) in casos.items():
        df = serie(); df.loc[i, col] = v
        ok, texto = g.avaliar(df, "LONG")
        assert not ok and motivo in texto, texto


def test_gate_bloqueia_sem_gatilho(monkeypatch):
    import config, final_emission_gate as f
    monkeypatch.setattr(f, "validar_emissao", lambda s: (True, [], {}))
    monkeypatch.setattr(g, "registrar", lambda s: None)
    monkeypatch.setattr("trade_tracker.duplicado", lambda s: None)
    monkeypatch.setattr(config, "LONG_GATE_ATIVO", False)
    monkeypatch.setattr(config, "GATILHO_SENIOR_EXIGIR", True)
    assert f.bloquear_emissao({"direcao": "SHORT", "gatilho_ok": False}, "t")
    assert not f.bloquear_emissao({"direcao": "SHORT", "gatilho_ok": True}, "t")
    monkeypatch.setattr(config, "GATILHO_SENIOR_EXIGIR", False)
    assert not f.bloquear_emissao({"direcao": "SHORT", "gatilho_ok": False}, "t")


def test_contra_tendencia(monkeypatch):
    import config, final_emission_gate as f
    subindo = pd.DataFrame({"close": [105.0], "ema10": [104.0], "ema21": [103.0], "ema50": [101.0]})
    assert g.contra_tendencia(subindo, "SHORT")
    assert not g.contra_tendencia(subindo, "LONG")
    monkeypatch.setattr(f, "validar_emissao", lambda s: (True, [], {}))
    monkeypatch.setattr(g, "registrar", lambda s: None)
    monkeypatch.setattr("trade_tracker.duplicado", lambda s: None)
    monkeypatch.setattr(config, "LONG_GATE_ATIVO", False)
    monkeypatch.setattr(config, "BLOQUEAR_CONTRA_TENDENCIA", True)
    monkeypatch.setattr(config, "GATILHO_SENIOR_EXIGIR", False)
    assert f.bloquear_emissao({"direcao": "SHORT", "contra_tendencia": True}, "t")
    assert not f.bloquear_emissao({"direcao": "SHORT", "contra_tendencia": False}, "t")
