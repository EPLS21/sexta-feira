"""O cérebro: entende o pedido, executa habilidades e responde."""
from __future__ import annotations

import re
import threading
from datetime import datetime

from . import events, intents, llm
from .config import config
from .skills import SKILLS, run
from .skills.arquivos import fatos_memoria

PERSONALIDADES = {
    "mordomo": "Você é elegante, educada e levemente irônica, como uma mordoma britânica de um gênio bilionário. "
               "Trate o usuário por '{tratamento}'. Frases curtas e refinadas.",
    "divertida": "Você é animada, bem-humorada e usa gírias leves do Brasil. Faz piadinhas curtas.",
    "profissional": "Você é objetiva, clara e eficiente. Sem enrolação.",
    "sarcastica": "Você é sarcástica e espirituosa, mas sempre ajuda de verdade no fim.",
    "zen": "Você é calma, gentil e tranquila, transmite paz.",
}

SIM = re.compile(r"^(sim|pode|claro|confirmo|confirma|manda|ok|okay|beleza|vai|isso|pode sim|faz|faça|bora|positivo)\b", re.I)
NAO = re.compile(r"^(não|nao|cancela|deixa|para|esquece|negativo|nem)\b", re.I)


class Brain:
    def __init__(self) -> None:
        self.historico: list[dict] = []
        self.pendente: tuple[str, dict] | None = None
        self.lock = threading.Lock()
        self.cancelado = False

    # ----- prompt -----
    def system_prompt(self) -> str:
        nome = config["nome_assistente"]
        trat = config["tratamento"] or "senhor"
        pers = PERSONALIDADES.get(config["personalidade"], PERSONALIDADES["mordomo"]).format(tratamento=trat)
        fatos = fatos_memoria()
        agora = datetime.now().strftime("%A, %d/%m/%Y %H:%M")
        p = (f"Você é {nome}, uma assistente pessoal de voz que vive no computador do usuário"
             f"{' (' + config['nome_usuario'] + ')' if config['nome_usuario'] else ''}. {pers}\n"
             f"Agora: {agora}.\n"
             "REGRAS: responda SEMPRE em português do Brasil, em no máximo 2 frases curtas, pois sua resposta será "
             "falada em voz alta. Não use markdown, listas, emojis nem asteriscos. "
             "Quando o pedido exigir uma ação (tocar música, abrir app, timer, lembrete, clima, dólar, contas, "
             "arquivos, PC), CHAME A FERRAMENTA certa em vez de só dizer que vai fazer. Pode chamar várias. "
             "Se o usuário contar algo pessoal importante (trabalho, gostos, nomes de pessoas), use lembrar_fato. "
             "Para traduzir, responda você mesma com a tradução.")
        if fatos:
            p += "\nO que você sabe sobre o usuário: " + "; ".join(fatos[-30:])
        return p

    # ----- entrada principal -----
    def processar(self, texto: str) -> str:
        texto = self._limpar(texto)
        if not texto:
            return ""
        with self.lock:
            self.cancelado = False
            events.emit("usuario", texto=texto)
            events.set_state("pensando")
            try:
                resposta = self._processar(texto)
            except Exception as e:
                resposta = f"Tive um problema: {e}"
            self.historico += [{"role": "user", "content": texto}, {"role": "assistant", "content": resposta}]
            self.historico = self.historico[-16:]
            if resposta and not self.cancelado:
                if config["modo_so_executar"] and not self.pendente:
                    events.emit("resposta", texto=resposta)
                    events.set_state("repouso")
                else:
                    events.say(resposta)
            else:
                events.set_state("repouso")
            return resposta

    def cancelar(self) -> None:
        self.cancelado = True
        self.pendente = None
        events.emit("parar_fala")
        events.set_state("repouso")

    def _limpar(self, texto: str) -> str:
        t = texto.strip()
        for w in sorted(config["palavra_ativacao"], key=len, reverse=True):
            t = re.sub(rf"^\W*(ei|ok|olá|ola|oi)?\W*{re.escape(w)}\W*", "", t, flags=re.I)
        t = re.sub(r"\b(por favor|pfv|por gentileza)\b", "", t, flags=re.I)
        return re.sub(r"\s+", " ", t).strip(" ,.")

    def _processar(self, texto: str) -> str:
        # 1) confirmação pendente
        if self.pendente:
            nome, args = self.pendente
            if SIM.search(texto):
                self.pendente = None
                return run(nome, args)
            if NAO.search(texto):
                self.pendente = None
                return "Tudo bem, cancelado."
            self.pendente = None  # outro assunto: esquece a pendência

        # 2) atalhos rápidos (um ou vários pedidos)
        partes = intents.dividir_pedidos(texto)
        resolvidos = [intents.interpretar(p) for p in partes]
        if all(resolvidos):
            respostas = []
            for nome, args in resolvidos:
                if self.cancelado:
                    break
                r = self._executar(nome, args)
                respostas.append(r)
                if self.pendente:
                    break
            return " ".join(x for x in respostas if x)

        # 3) IA com ferramentas
        if config["cerebro"] == "simples":
            return "Não entendi esse pedido. No modo simples eu só entendo comandos diretos."
        return self._com_ia(texto)

    def _executar(self, nome: str, args: dict) -> str:
        sk = SKILLS.get(nome)
        if sk and sk.permission:
            regra = (config["permissoes"] or {}).get(sk.permission, "perguntar")
            if regra == "nunca":
                return "Essa ação está bloqueada nas suas configurações."
            if regra == "perguntar":
                self.pendente = (nome, args)
                try:
                    return sk.confirm(**args) if sk.confirm else f"Posso executar {nome}?"
                except TypeError:
                    return f"Posso executar {nome}?"
        events.emit("acao", habilidade=nome, args=args)
        return run(nome, args)

    def _com_ia(self, texto: str) -> str:
        tools = [s.tool_schema() for s in SKILLS.values()]
        msgs = [{"role": "system", "content": self.system_prompt()}] + self.historico[-10:] + \
               [{"role": "user", "content": texto}]
        try:
            for _ in range(5):  # até 5 rodadas de ferramentas
                if self.cancelado:
                    return ""
                r = llm.chat(msgs, tools)
                if not r["tool_calls"]:
                    return self._para_fala(r["content"]) or "Pronto."
                msgs.append({"role": "assistant", "content": r["content"], "tool_calls": r["tool_calls"]})
                for c in r["tool_calls"]:
                    saida = self._executar(c["name"], c["args"])
                    if self.pendente:
                        return saida  # pergunta de confirmação vai direto para o usuário
                    msgs.append({"role": "tool", "content": saida or "ok", "tool_call_id": c["id"], "name": c["name"]})
            return "Fiz o que pude."
        except llm.LLMErro as e:
            return (f"Não consegui falar com a IA. {e}" if config["cerebro"] != "ollama" else
                    "Minha IA local não está respondendo. Verifique se o Ollama está aberto e o modelo foi baixado.")

    @staticmethod
    def _para_fala(txt: str) -> str:
        t = re.sub(r"[*_#`>]+", "", txt or "")
        t = re.sub(r"^\s*[-•]\s*", "", t, flags=re.M)
        return re.sub(r"\s+", " ", t).strip()


brain = Brain()
