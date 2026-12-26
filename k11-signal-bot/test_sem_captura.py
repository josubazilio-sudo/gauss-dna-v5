from final_emission_gate import validar_emissao

BASE = dict(symbol="X", direcao="LONG", timeframe="30m", entrada=100, stop=98,
            tp1=103, tp2=105, rr=2.5, entry_quality=80, bos_ok=True,
            sweep_ok=False, tem_zona_institucional=True, rvol=1.5)


def test_sem_captura_nao_bloqueia():
    _, motivos, _ = validar_emissao(dict(BASE))
    assert not any("SEM_LIQUIDEZ" in m for m in motivos)


def test_estrutura_e_zona_continuam_obrigatorias():
    _, motivos, _ = validar_emissao(dict(BASE, bos_ok=False, tem_zona_institucional=False))
    assert any("SEM_BOS_CHOCH" in m for m in motivos)
    assert any("SEM_ZONA" in m for m in motivos)
