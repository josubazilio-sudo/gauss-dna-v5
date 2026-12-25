"""Livro de trades (k11_trades.json): unico ponto de leitura e gravacao.

- arquivo ilegivel: erro (LivroCorrompido), nunca lista vazia
- gravacao travada, atomica e mesclada por id: nenhum registro some
- publicar(): leva o registro ao GitHub antes de o cartao ser enviado
"""
import contextlib
import json
import os
import subprocess
import threading
import time


class LivroCorrompido(Exception):
    pass


class FalhaPersistencia(Exception):
    pass


class _Livro(list):
    base = None   # {id: registro} no momento da leitura


_local = threading.local()
_rlock = threading.RLock()


@contextlib.contextmanager
def trava(caminho):
    """Trava entre processos; o sistema a libera se o processo morrer."""
    with _rlock:
        if getattr(_local, "nivel", 0):
            yield
            return
        with open(caminho + ".lock", "a+b") as f:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX)
            _local.nivel = 1
            try:
                yield
            finally:
                _local.nivel = 0
                if os.name == "nt":
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def _ler_disco(caminho):
    if not os.path.exists(caminho):
        return []
    try:
        with open(caminho, encoding="utf-8-sig") as f:
            dados = json.load(f)
    except (OSError, ValueError) as e:
        raise LivroCorrompido(f"{caminho}: {e}") from e
    if not isinstance(dados, list) or not all(isinstance(t, dict) for t in dados):
        raise LivroCorrompido(f"{caminho}: formato inesperado")
    ids = [t.get("id") for t in dados]
    if len(ids) != len(set(ids)):
        raise LivroCorrompido(f"{caminho}: ids repetidos")
    return dados


def _copia(registro):
    return json.loads(json.dumps(registro))


def ler(caminho):
    livro = _Livro(_ler_disco(caminho))
    livro.base = {t.get("id"): _copia(t) for t in livro}
    return livro


def _escrever(caminho, dados):
    tmp = f"{caminho}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dados, f, indent=2, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, caminho)


def gravar(caminho, livro):
    """Aplica sobre o disco so o que este leitor mudou."""
    base = getattr(livro, "base", None) or {}
    with trava(caminho):
        disco = _ler_disco(caminho)
        por_id = {t.get("id"): t for t in disco}
        for t in livro:
            chave, antes = t.get("id"), base.get(t.get("id"))
            if antes is None:
                if chave in por_id and por_id[chave] != t:
                    raise FalhaPersistencia(f"id {chave} ja usado por outro registro")
                if chave not in por_id:
                    disco.append(t)
                    por_id[chave] = t
                continue
            if chave not in por_id:
                raise LivroCorrompido(f"{caminho}: registro #{chave} desapareceu")
            por_id[chave].update({k: v for k, v in t.items() if k not in antes or antes[k] != v})
        _escrever(caminho, disco)
    if isinstance(livro, _Livro):
        livro.base = {t.get("id"): _copia(t) for t in livro}


def conferir(caminho):
    """Antes de usar ou commitar: existe, e legivel e tem tudo o que o git tem."""
    if not os.path.exists(caminho):
        raise LivroCorrompido(f"{caminho}: ausente")
    atuais = {t.get("id") for t in _ler_disco(caminho)}
    pasta, nome = os.path.split(os.path.abspath(caminho))
    r = subprocess.run(["git", "-C", pasta, "show", f"HEAD:./{nome}"], capture_output=True)
    if r.returncode:
        return   # fora de um repositorio: nada com que comparar
    try:
        salvos = {t.get("id") for t in json.loads(r.stdout.decode("utf-8-sig"))}
    except (ValueError, AttributeError):
        return   # o commit anterior ja era ilegivel
    if salvos - atuais:
        raise LivroCorrompido(f"{caminho}: faltam {len(salvos - atuais)} registros do historico")


def _git(pasta, *args, ok=(0,)):
    r = subprocess.run(["git", "-C", pasta, *args], capture_output=True, text=True, timeout=120)
    if r.returncode not in ok:
        raise FalhaPersistencia(f"git {args[0]}: {r.stderr.strip()[:200]}")
    return r.returncode


def publicar(caminho, mensagem, ramo="master"):
    """Commit + push do livro. Se outro emissor gravou antes, nao envia."""
    pasta, nome = os.path.split(os.path.abspath(caminho))
    criado = False
    conferir(caminho)

    def buscar():
        for tentativa in range(3):
            try:
                return _git(pasta, "fetch", "--quiet", "origin", ramo)
            except (FalhaPersistencia, subprocess.TimeoutExpired):
                if tentativa == 2:
                    raise
                time.sleep(2 * (tentativa + 1))

    try:
        for _ in range(3):
            buscar()
            if _git(pasta, "diff", "--quiet", f"HEAD...origin/{ramo}", "--", nome, ok=(0, 1)):
                raise FalhaPersistencia("outro processo alterou o historico no GitHub")
            if not criado:
                _git(pasta, "add", "--", nome)
                _git(pasta, "commit", "--quiet", "-m", mensagem, "--", nome)
                criado = True
            if _git(pasta, "rebase", "--quiet", "--autostash", f"origin/{ramo}", ok=(0, 1, 128)):
                _git(pasta, "rebase", "--abort", ok=(0, 128))
                raise FalhaPersistencia("conflito ao sincronizar")
            if not _git(pasta, "push", "--quiet", "origin", f"HEAD:{ramo}", ok=(0, 1)):
                return
        raise FalhaPersistencia("push recusado")
    except (FalhaPersistencia, OSError, subprocess.TimeoutExpired) as e:
        if criado:
            try:
                buscar()
                if not _git(pasta, "merge-base", "--is-ancestor", "HEAD", f"origin/{ramo}", ok=(0, 1)):
                    return   # o push chegou, apesar do erro
            except (FalhaPersistencia, subprocess.TimeoutExpired):
                pass
            _git(pasta, "reset", "--quiet", "--mixed", "HEAD~1")
        raise FalhaPersistencia(str(e)) from e
