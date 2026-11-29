"""Inicia a Sexta-feira.

    python -m sexta              núcleo + voz (a interface Electron conecta sozinha)
    python -m sexta --texto      conversa pelo terminal, sem microfone (bom para testar)
    python -m sexta --sem-voz    núcleo sem microfone
"""
from __future__ import annotations

import argparse
import sys
import threading


class _Tee:
    def __init__(self, *alvos):
        self.alvos = alvos

    def write(self, s):
        for a in self.alvos:
            try:
                a.write(s)
                a.flush()
            except Exception:
                pass

    def flush(self):
        pass


def _log_em_arquivo() -> None:
    """Copia tudo que o núcleo imprime para %APPDATA%/SextaFeira/sexta.log (ajuda a achar problemas)."""
    from .config import DATA_DIR
    arq = open(DATA_DIR / "sexta.log", "w", encoding="utf-8", buffering=1)
    sys.stdout = _Tee(sys.stdout, arq)
    sys.stderr = _Tee(sys.stderr, arq)


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    _log_em_arquivo()
    ap = argparse.ArgumentParser(prog="sexta")
    ap.add_argument("--texto", action="store_true", help="modo terminal")
    ap.add_argument("--sem-voz", action="store_true", help="não usar microfone")
    ap.add_argument("--mudo", action="store_true", help="não falar em voz alta")
    a = ap.parse_args()

    from . import events
    from .brain import brain
    from .config import config
    from .skills import produtividade, sistema

    produtividade.iniciar_agendador()
    sistema.iniciar_monitores()

    if a.mudo:
        config.data["voz_ativa"] = False
    # o TTS respeita config["voz_ativa"] a cada fala, então dá para ligar/desligar a voz pelos ajustes
    from .voz.tts import TTS
    TTS()

    if a.texto:
        events.on("resposta", lambda e: print(f"\n{config['nome_assistente']}: {e['texto']}"))
        print(f"{config['nome_assistente']} pronta. Digite seu pedido (ou 'sair').")
        while True:
            try:
                t = input("\nVocê: ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if t.lower() in ("sair", "exit", "quit"):
                break
            brain.processar(t)
        return

    if not a.sem_voz:
        from .voz.ouvir import Ouvido
        ouvido = Ouvido(ao_ouvir=lambda t: threading.Thread(target=brain.processar, args=(t,), daemon=True).start(),
                        ao_cancelar=brain.cancelar)
        ouvido.iniciar()

    from . import servidor
    try:
        servidor.rodar()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
