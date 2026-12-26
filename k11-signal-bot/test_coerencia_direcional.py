"""Casos obrigatorios da missao de coerencia direcional (RFC 26/12/2026)."""
import pandas as pd
import pytest

import final_emission_gate as gate
import gatilho_senior as g
from k10_engine import K10Engine
from test_gatilho_senior import serie

LADOS = ("LONG", "SHORT")


def sinal_valido(d):
    s = 1 if d == "LONG" else -1
    return {"direcao": d, "timeframe": "30m", "entrada": 100.0, "stop": 100 - 2*s,
            "tp1": 100 + 4*s, "tp2": 100 + 5*s, "rr": 2.5, "entry_quality": 80,
            "bos_ok": True, "sweep_ok": True, "tem_zona_institucional": True, "rvol": 1.5,
            "capital": 200.0, "risco_pct_aplicado": 0.75, "risco_usdt": 1.5, "posicao": 75.0}


def recusa(df, d, motivo):
    ok, texto = g.avaliar(df, d)
    assert not ok and motivo in texto, texto


@pytest.mark.parametrize("d", LADOS)
def test_captura_e_cruzamento_posterior(d):
    ok, texto = g.avaliar(serie(d), d)
    assert ok, texto


@pytest.mark.parametrize("d", LADOS)
@pytest.mark.parametrize("vela", (35, 36))
def test_cruzamento_antes_ou_na_vela_da_captura(d, vela):
    df = serie(d)
    df.loc[vela:, "ema10"] = df.loc[39, "ema10"]
    df.loc[vela:38, "ema10"] = df.loc[38, "ema10"]
    recusa(df, d, "nao e posterior")


@pytest.mark.parametrize("d,hist", (("LONG", -0.2), ("SHORT", 0.2)))
def test_macd_melhorando_mas_do_lado_contrario(d, hist):
    df = serie(d)
    df.loc[39, "macd_hist"] = hist
    recusa(df, d, "lado contrario")


@pytest.mark.parametrize("d,preco", (("LONG", 98.5), ("SHORT", 101.5)))
def test_captura_invalidada(d, preco):
    df = serie(d)
    df.loc[37, "close"] = preco - (1 if d == "LONG" else -1)
    recusa(df, d, "invalidada")


@pytest.mark.parametrize("d", LADOS)
@pytest.mark.parametrize("preco", (95.0, 105.0))
def test_longe_da_ema21_em_valor_absoluto(d, preco):
    df = serie(d)
    df.loc[39, "ema50"] = preco - (1 if d == "LONG" else -1)
    df.loc[39, "close"] = preco
    df.loc[36, ["low", "high"]] = [90.0, 101.0] if d == "LONG" else [99.0, 110.0]
    recusa(df, d, "esticado")


@pytest.mark.parametrize("d,col,v", (("LONG", "high", 102.0), ("SHORT", "low", 98.0)))
def test_nivel_proximo(d, col, v):
    df = serie(d)
    df.loc[20, col] = v
    recusa(df, d, "muito perto")


@pytest.mark.parametrize("d,col,v", (("LONG", "high", 101.0), ("SHORT", "low", 99.0)))
def test_sem_pivo_nao_e_espaco_livre(d, col, v):
    df = serie(d)
    df.loc[10, col] = v
    recusa(df, d, "sem pivo")


@pytest.mark.parametrize("d", LADOS)
def test_movimento_ja_consumido(d):
    df = serie(d)
    s = 1 if d == "LONG" else -1
    df.loc[35:, "open"] = df.loc[35:, "close"] - s * 0.1
    recusa(df, d, "consumido")


def btc(d, contra):
    s = 1 if d == "LONG" else -1
    lado = -s if contra else s
    return pd.DataFrame({"macd_hist": [0.0, lado*1.0], "close": [100.0, 100.0 + lado],
                         "ema21": [100.0, 100.0]})


@pytest.mark.parametrize("d", LADOS)
def test_btc_h4_contra_bloqueia_e_a_favor_libera(d):
    assert g.checar_btc(lambda: btc(d, True), d)
    assert g.checar_btc(lambda: btc(d, False), d) is None


@pytest.mark.parametrize("d", LADOS)
def test_falha_na_consulta_do_btc_bloqueia(d):
    def cair():
        raise RuntimeError("MEXC fora")
    assert g.checar_btc(cair, d) == "BTC H4 nao verificado"


def test_vela_aberta_fica_fora():
    motor = K10Engine.__new__(K10Engine)
    motor._calc = lambda df: df
    df = pd.DataFrame({"close": [1.0, 2.0, 999.0]})
    assert motor._velas_fechadas(df)["close"].tolist() == [1.0, 2.0]


@pytest.mark.parametrize("d,contrario", (("LONG", "SHORT"), ("SHORT", "LONG")))
def test_direcao_contraria_a_estrutura(d, contrario):
    recusa(serie(d), contrario, "")


@pytest.mark.parametrize("d", LADOS)
def test_sinal_base_passa(d):
    assert gate.validar_emissao(sinal_valido(d))[0]


@pytest.mark.parametrize("d", LADOS)
@pytest.mark.parametrize("campo", ("stop", "tp1", "tp2"))
def test_geometria_incorreta(d, campo):
    s = sinal_valido(d)
    s[campo] = 200.0 - s[campo]
    motivos = gate.validar_emissao(s)[1]
    assert any("RR_OUT" not in m for m in motivos), motivos


@pytest.mark.parametrize("d", LADOS)
@pytest.mark.parametrize("distancia", (3.0, 7.0))
def test_rr_fora_da_faixa(d, distancia):
    s = sinal_valido(d)
    s["tp2"] = 100 + distancia * (1 if d == "LONG" else -1)
    motivos = gate.validar_emissao(s)[1]
    assert any("RR_OUT_OF_RANGE" in m for m in motivos), motivos


def test_continuacao_desligada_por_padrao():
    assert g.CONTINUACAO is False
