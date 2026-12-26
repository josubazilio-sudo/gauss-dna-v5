import pandas as pd
import gatilho_senior as g


def serie(direcao="LONG"):
    n = 40
    df = pd.DataFrame({"low": [100.0]*n, "high": [101.0]*n, "close": [101.0]*n, "volume": [10.0]*n,
                       "ema10": [99.0]*n, "ema21": [100.0]*n, "ema50": [100.5]*n,
                       "macd_hist": [-1.0]*n, "atr": [2.0]*n, "open": [101.0]*n})
    df.loc[10, "high"] = 110.0  # pivo de resistencia distante
    df.loc[36, ["low", "close", "volume"]] = [98.0, 100.5, 20.0]
    df.loc[38:, "ema10"] = 100.4
    df.loc[39, "ema10"] = 100.6
    df.loc[39, "macd_hist"] = 0.5
    if direcao == "SHORT":  # espelho em torno de 100
        low, high = df["low"].copy(), df["high"].copy()
        df["low"], df["high"] = 200-high, 200-low
        for c in ("open", "close", "ema10", "ema21", "ema50"):
            df[c] = 200-df[c]
        df["macd_hist"] = -df["macd_hist"]
    return df


def test_sequencia_completa_nos_dois_lados():
    for d in ("LONG", "SHORT"):
        ok, texto = g.avaliar(serie(d), d)
        assert ok, texto


def test_recusas():
    casos = {"volume": (36, 10.0, "volume"),
             "macd_hist": (39, -2.0, "MACD"), "close": (39, 105.0, "esticado")}
    for col, (i, v, motivo) in casos.items():
        df = serie(); df.loc[i, col] = v
        ok, texto = g.avaliar(df, "LONG")
        assert not ok and motivo in texto, texto


def test_gate_bloqueia_sem_gatilho(monkeypatch):
    import config, final_emission_gate as f
    monkeypatch.setattr(f, "validar_emissao", lambda s: (True, [], {}))
    monkeypatch.setattr(g, "registrar", lambda s: None)
    monkeypatch.setattr(config, "LONG_GATE_ATIVO", False)
    monkeypatch.setattr(config, "GATILHO_SENIOR_EXIGIR", True)
    assert f.bloquear_emissao({"direcao": "SHORT", "gatilho_ok": False}, "t")
    assert not f.bloquear_emissao({"direcao": "SHORT", "gatilho_ok": True}, "t")
    monkeypatch.setattr(config, "GATILHO_SENIOR_EXIGIR", False)
    assert not f.bloquear_emissao({"direcao": "SHORT", "gatilho_ok": False}, "t")


def test_medias_precisam_se_afastar():
    df = serie(); df.loc[39, "ema10"] = 100.4
    ok, texto = g.avaliar(df, "LONG")
    assert not ok and "afastando" in texto, texto


def test_resistencia_ou_suporte_muito_perto():
    for d, col, v, nome in (("LONG", "high", 102.0, "resistencia"), ("SHORT", "low", 98.0, "suporte")):
        df = serie(d); df.loc[20, col] = v
        ok, texto = g.avaliar(df, d)
        assert not ok and nome in texto, texto


def test_obrigatorio_por_padrao(monkeypatch):
    import importlib, config
    monkeypatch.delenv("GATILHO_SENIOR_EXIGIR", raising=False)
    assert importlib.reload(config).GATILHO_SENIOR_EXIGIR


def test_continuacao_por_cruzamento_sem_captura(monkeypatch):
    monkeypatch.setattr(g, "CONTINUACAO", True)
    for d, col in (("LONG", "low"), ("SHORT", "high")):
        df = serie(d); df.loc[36, col] = df.loc[35, col]; df.loc[39, "volume"] = 20.0; df["ema50"] = 99.0 if d == "LONG" else 101.0
        ok, texto = g.avaliar(df, d)
        assert ok and "continuacao: cruzamento" in texto, texto


def test_continuacao_por_repique_na_ema50(monkeypatch):
    monkeypatch.setattr(g, "CONTINUACAO", True)
    n = 40
    df = pd.DataFrame({"low": [98.0]*n, "high": [99.0]*n, "close": [98.0]*n, "volume": [10.0]*n,
                       "ema10": [98.6]*n, "ema21": [99.0]*n, "ema50": [100.0]*n,
                       "macd_hist": [-0.5]*n, "atr": [2.0]*n, "open": [98.0]*n})
    df.loc[10, "low"] = 90.0
    df.loc[37, ["high", "volume"]] = [100.2, 20.0]
    df.loc[39, ["ema10", "macd_hist"]] = [98.4, -0.8]
    ok, texto = g.avaliar(df, "SHORT")
    assert ok and "repique" in texto, texto
    df.loc[37, "high"] = 99.0
    ok, texto = g.avaliar(df, "SHORT")
    assert not ok and "sem cruzamento nem repique" in texto, texto
