"""Arquivos, memória de longo prazo e integração com Claude Code / Codex."""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

from ..config import Store
from .registry import P, skill

WINDOWS = os.name == "nt"
memoria = Store("memoria", {"fatos": []})
desfazer_log = Store("desfazer_organizacao", [])

CATEGORIAS = {
    "Imagens": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg", ".heic", ".ico"},
    "PDFs": {".pdf"},
    "Documentos": {".doc", ".docx", ".odt", ".txt", ".rtf", ".md"},
    "Planilhas": {".xls", ".xlsx", ".csv", ".ods"},
    "Apresentações": {".ppt", ".pptx", ".odp"},
    "Vídeos": {".mp4", ".mkv", ".avi", ".mov", ".webm"},
    "Músicas": {".mp3", ".wav", ".flac", ".ogg", ".m4a"},
    "Compactados": {".zip", ".rar", ".7z", ".tar", ".gz"},
    "Instaladores": {".exe", ".msi"},
    "Código": {".py", ".js", ".ts", ".html", ".css", ".json", ".java", ".c", ".cpp"},
}


def _desktop() -> Path:
    for p in (Path.home() / "Desktop", Path.home() / "OneDrive" / "Desktop", Path.home() / "Área de Trabalho"):
        if p.exists():
            return p
    return Path.home() / "Desktop"


def _categoria(f: Path) -> str | None:
    for nome, exts in CATEGORIAS.items():
        if f.suffix.lower() in exts:
            return nome
    return None


@skill("procurar_arquivo", "Procura arquivos pelo nome nas pastas do usuário e abre a pasta do melhor resultado.",
       {"nome": P("string", "Parte do nome do arquivo"), "abrir": P("boolean", "Abrir o arquivo encontrado")}, ["nome"])
def procurar_arquivo(nome: str, abrir: bool = False):
    alvo = nome.lower().strip()
    raizes = [Path.home() / d for d in ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music", "OneDrive")]
    achados: list[Path] = []
    inicio = time.time()
    for r in raizes:
        if not r.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(r):
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in ("node_modules", "__pycache__", "AppData")]
            for fn in filenames:
                if alvo in fn.lower():
                    achados.append(Path(dirpath) / fn)
            if time.time() - inicio > 8 or len(achados) > 50:
                break
    if not achados:
        return f"Não achei nenhum arquivo com '{nome}'."
    achados.sort(key=lambda p: -p.stat().st_mtime)
    melhor = achados[0]
    if WINDOWS:
        if abrir:
            os.startfile(melhor)
        else:
            subprocess.Popen(["explorer", "/select,", str(melhor)])
    txt = f"Achei {len(achados)} arquivo(s). O mais recente é {melhor.name}, em {melhor.parent.name}."
    return txt + (" Abrindo." if abrir else " Abri a pasta para você.")


def _plano_organizacao() -> dict[str, list[Path]]:
    plano: dict[str, list[Path]] = {}
    for f in _desktop().iterdir():
        if f.is_file() and f.suffix.lower() not in (".lnk", ".url", ".ini") and (c := _categoria(f)):
            plano.setdefault(c, []).append(f)
    return plano


def _confirmar_organizacao():
    plano = _plano_organizacao()
    if not plano:
        return "A área de trabalho já está organizada. Posso confirmar mesmo assim?"
    n = sum(len(v) for v in plano.values())
    detalhe = ", ".join(f"{len(v)} {k.lower()}" for k, v in plano.items())
    return f"Achei {n} arquivos soltos: {detalhe}. Posso organizar em pastas?"


@skill("organizar_area_de_trabalho", "Organiza os arquivos soltos da área de trabalho em pastas por tipo (dá para desfazer).",
       permission="organizar_arquivos", confirm=_confirmar_organizacao)
def organizar_area_de_trabalho():
    plano = _plano_organizacao()
    if not plano:
        return "Nada para organizar."
    base = _desktop() / "Sexta-feira Organizado"
    movidos = []
    for cat, arquivos in plano.items():
        destino = base / cat
        destino.mkdir(parents=True, exist_ok=True)
        for f in arquivos:
            novo = destino / f.name
            i = 1
            while novo.exists():
                novo = destino / f"{f.stem} ({i}){f.suffix}"
                i += 1
            shutil.move(str(f), str(novo))
            movidos.append([str(f), str(novo)])
    desfazer_log.data = movidos
    desfazer_log.save()
    return f"Pronto! Organizei {len(movidos)} arquivos em 'Sexta-feira Organizado'. Se quiser, eu desfaço."


@skill("desfazer_organizacao", "Desfaz a última organização da área de trabalho.")
def desfazer_organizacao():
    if not desfazer_log.data:
        return "Não tenho nada para desfazer."
    n = 0
    for orig, novo in reversed(desfazer_log.data):
        if Path(novo).exists() and not Path(orig).exists():
            shutil.move(novo, orig)
            n += 1
    desfazer_log.data = []
    desfazer_log.save()
    base = _desktop() / "Sexta-feira Organizado"
    for d in sorted(base.rglob("*"), reverse=True) if base.exists() else []:
        if d.is_dir() and not any(d.iterdir()):
            d.rmdir()
    if base.exists() and not any(base.iterdir()):
        base.rmdir()
    return f"Desfeito. Devolvi {n} arquivos para a área de trabalho."


# ---------- Memória ----------
@skill("lembrar_fato", "Guarda na memória algo importante que o usuário contou sobre si (trabalho, gostos, pessoas).",
       {"fato": P("string", "O fato em uma frase, ex.: 'O usuário trabalha com design'")}, ["fato"])
def lembrar_fato(fato: str):
    f = fato.strip()
    if f and f not in memoria.data["fatos"]:
        memoria.data["fatos"].append(f)
        memoria.save()
    return "Guardei isso na memória."


@skill("o_que_voce_sabe", "Diz o que a Sexta-feira lembra sobre o usuário.")
def o_que_voce_sabe():
    fatos = memoria.data["fatos"]
    if not fatos:
        return "Ainda não sei muita coisa sobre você. Me conte!"
    return "O que eu sei: " + "; ".join(fatos[-10:]) + "."


@skill("esquecer_fato", "Apaga da memória fatos que contenham um texto.", {"texto": P("string", "Texto ou 'tudo'")}, ["texto"])
def esquecer_fato(texto: str):
    antes = len(memoria.data["fatos"])
    if texto.lower() in ("tudo", "todos"):
        memoria.data["fatos"] = []
    else:
        memoria.data["fatos"] = [f for f in memoria.data["fatos"] if texto.lower() not in f.lower()]
    memoria.save()
    return f"Esqueci {antes - len(memoria.data['fatos'])} coisa(s)."


def fatos_memoria() -> list[str]:
    return memoria.data["fatos"]


# ---------- Claude Code / Codex ----------
def _confirm_claude(tarefa: str, pasta: str = "", ferramenta: str = "claude"):
    return f"Posso abrir o {ferramenta or 'Claude Code'} para: {tarefa}?"


@skill("delegar_programador", "Manda uma tarefa pesada de programação para o Claude Code (ou Codex) instalado no PC, "
       "abrindo um terminal onde dá para acompanhar ao vivo.",
       {"tarefa": P("string", "O que pedir, ex.: 'faz um site de portfólio'"),
        "pasta": P("string", "Pasta do projeto (opcional; padrão Documentos/Projetos Sexta-feira)"),
        "ferramenta": P("string", "claude ou codex")}, ["tarefa"],
       permission="claude_code", confirm=_confirm_claude)
def delegar_programador(tarefa: str, pasta: str = "", ferramenta: str = "claude"):
    exe = "codex" if ferramenta and "codex" in ferramenta.lower() else "claude"
    if not shutil.which(exe):
        return f"Não achei o {exe} instalado neste PC."
    destino = Path(pasta) if pasta else Path.home() / "Documents" / "Projetos Sexta-feira"
    destino.mkdir(parents=True, exist_ok=True)
    tarefa_seg = tarefa.replace('"', "'")
    if WINDOWS:
        if shutil.which("wt"):
            subprocess.Popen(["wt", "-d", str(destino), exe, tarefa_seg])
        else:
            subprocess.Popen(f'start "Sexta-feira -> {exe}" /D "{destino}" cmd /k {exe} "{tarefa_seg}"', shell=True)
    else:
        subprocess.Popen(["x-terminal-emulator", "-e", exe, tarefa_seg], cwd=destino)
    return f"Abri o {exe.capitalize()} na pasta {destino.name} com a tarefa. Pode acompanhar no terminal."
