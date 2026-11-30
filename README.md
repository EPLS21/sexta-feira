# Sexta-feira

**Assistente pessoal de voz para o PC: grátis, de código aberto e que roda no seu computador.**

Diga *"Sexta-feira"* e ela toca música, marca lembretes, cuida das suas tarefas, mostra o clima e o dólar, organiza arquivos, verifica o PC e conversa com você. A IA local é grátis, não tem mensalidade e não pede cadastro.

> Projeto independente, escrito do zero. Não usa código, marca nem voz de nenhum produto ou filme.

## 🆕 Versão 2.0 — Sexta-Feira em todos os seus aparelhos

Agora a Sexta-Feira também mora no seu **celular**. Leia um QR Code na tela do PC e pronto:
fale com ela pelo celular, de casa ou de fora de casa, e veja seus aparelhos ao vivo.

| | |
|---|---|
| 📱 **App Android** | [**Baixar o APK**](https://github.com/EPLS21/sexta-feira/raw/main/apk/sexta-feira.apk) · Android 8 ou mais novo |
| 🔗 **Conexão por QR Code** | O PC mostra o código, o celular lê, e conecta. Fora de casa, pelo Tailscale (grátis) |
| 🎙️ **Voz** | "Sexta-Feira, abra o bloco de notas no computador" — no PC ou no celular |
| 🏝️ **Ilha dinâmica** | Pílula no topo da tela com o que ela ouviu, resultados e confirmações |
| ✨ **Interface nova** | Animações fluidas que acompanham monitores de 90/120/144 Hz |
| 🔐 **Seguro** | Cada comando é assinado; desligar o PC sempre pede o seu clique |
| 👏 **Novo na 2.2** | Duas palmas acordam a Sexta-Feira, só a **sua** voz ativa, mesma voz no PC e no celular, ajustes sincronizados |
| 🗣️ **Novo na 2.1** | Diga "Sexta-Feira" para o celular a qualquer hora, ouça a resposta falada e **ligue o PC à distância** — [guia](dispositivos/DOCUMENTATION/LIGAR_O_PC.md) |

### Instalar a 2.0 em 3 passos
1. **No PC**: baixe este repositório (botão verde **Code → Download ZIP**), extraia e dê dois cliques em **`instalar-dispositivos.bat`**. Ele cria o atalho **Sexta-Feira** na Área de Trabalho.
2. **Tailscale**: instale no PC e no celular ([tailscale.com/download](https://tailscale.com/download)) com a mesma conta. Na Sexta-Feira do PC: **Celular → Ativar acesso remoto**.
3. **No celular**: instale o [**APK**](https://github.com/EPLS21/sexta-feira/raw/main/apk/sexta-feira.apk), abra e toque em **Ler QR Code do PC**.

Guia completo: [`dispositivos/DOCUMENTATION/SEXTA_FEIRA.md`](dispositivos/DOCUMENTATION/SEXTA_FEIRA.md) · O que mudou: [`CHANGELOG.md`](CHANGELOG.md)

> O assistente de voz da versão 1 (abaixo) continua igual: `instalar.bat` e `iniciar.bat`.

---

## O que ela faz

| Fale assim | O que acontece |
|---|---|
| "Sexta-feira, toca Henrique e Juliano" | Toca no YouTube (ou abre no Spotify) |
| "timer de 10 minutos para a pizza" | Timer com nome no topo da tela |
| "me lembra de ligar pro cliente em 30 minutos" | Lembrete com aviso falado e notificação |
| "me acorda amanhã às 7" | Alarme com som |
| "vai chover hoje?" / "clima em São Paulo amanhã" | Previsão (Open-Meteo) |
| "quanto está o dólar?" | Cotação ao vivo (AwesomeAPI) |
| "quanto é 15% de 230" | Contas por voz |
| "traduz para inglês bom dia" | Tradução pela IA |
| "notícias de hoje" / "notícias de tecnologia" | Manchetes do dia |
| "anota que preciso comprar café" | Lista de tarefas/compras |
| "procura o arquivo relatório" | Acha e abre a pasta |
| "organiza minha área de trabalho" | Separa em pastas; **pede confirmação** e dá para desfazer |
| "modo estudo" | Pomodoro: 25 min de foco e 5 de pausa |
| "como está meu PC?" / "meu PC tá travado" | CPU, memória, disco, bateria e o que mais pesa |
| "limpa o PC" | Apaga arquivos temporários (com confirmação) |
| "desliga o PC em 30 minutos" | Só depois do seu "sim"; "cancela o desligamento" desfaz |
| "gera uma senha de 20" | Senha forte, já copiada |
| "copia meu pix" | Copia sua chave Pix |
| "cara ou coroa" / "conta uma piada" | 🙂 |
| "quantos dias faltam pro Natal?" | Contagem de dias |
| "abre o Chrome" / "abre o YouTube" / "abre Downloads" | Programas, sites e pastas |
| "abre o Claude e faz um site pra mim" | Manda a tarefa para o **Claude Code** (ou Codex) e mostra o terminal ao vivo |
| "toca Spotify e dá uma verificada no PC" | Vários pedidos de uma vez |
| "eu trabalho com design" → depois "eu trabalho com o quê?" | **Memória** do que você conta, com mapa de ideias |
| "bebi água" | Contador de copos e lembrete de hidratação |

### Outras funções
- **Barra no topo da tela** que expande ao passar o mouse: relógio, água, timers, lembretes, tarefas, anotações, histórico do que você copiou, uso do PC e ajustes.
- **Modo imersivo** (Ctrl+Alt+F): tela cheia no estilo HUD, com o orbe reagindo à voz.
- **Segurar para falar**: segure **Ctrl+Alt+Espaço** e fale. Um toque rápido cancela o que ela estiver fazendo.
- **Some sozinha** quando um jogo ou vídeo está em tela cheia.
- **Modo só executar**: ela faz o pedido e fica quieta.
- **Personalidades**: mordomo elegante, divertida, profissional, sarcástica ou zen.
- **Permissões**: você decide o que ela pode fazer sozinha (desligar, organizar, fechar programas, Claude Code).

## Vozes

| Voz | Tipo |
|---|---|
| **Sexta-feira 🎀** (padrão), Ava, Vivienne, Raquel (PT), Emily (irlandesa) | Femininas, grátis, precisam de internet |
| Antônio, Francisca, Thalita (BR), Duarte (PT) | Neurais, grátis, precisam de internet |
| Brian e Andrew multilíngues, Ryan e Thomas britânicos | Neurais, grátis, precisam de internet |
| Faber, Cadu, Jeff, Edresson | **Offline** (Piper), rodam no seu PC |

**Estilos** que valem para qualquer voz: Normal, **Sexta-feira** (firme e ágil), **Mordomo 🎩** (mais grave e pausado), **Robô fofinho 🤖**, Robô clássico e IA futurista.

> Nenhuma voz imita um ator ou personagem real. A combinação "Antônio + Mordomo" dá aquele tom de assistente elegante de filme.

## Cérebro (IA)

| Opção | Custo | Observação |
|---|---|---|
| **Ollama (padrão)** | Grátis, local | Modelo `qwen3:4b-instruct`. Roda bem em GPUs de 6 GB, como a RTX 3050 |
| Groq / Gemini / OpenRouter | Grátis com sua chave | Mais inteligente, precisa de internet |
| ChatGPT / Claude | Pago, com sua chave | O mais inteligente |
| Modo simples | Grátis | Sem IA: entende só os comandos diretos da tabela |

Os comandos da tabela funcionam **na hora, mesmo sem IA**. A IA entra para conversas, traduções e pedidos fora do padrão.

## Privacidade
- A palavra de ativação (Vosk) e o reconhecimento de voz (Whisper) rodam **no seu PC**. Sua voz não vai para a internet.
- Tarefas, notas, memória e configurações ficam em `%APPDATA%\SextaFeira`.
- O histórico do que você copia fica só na memória e é apagado quando ela fecha.
- Internet só para: clima, notícias, cotações, vozes online, música e IA na nuvem (se você escolher).

## Instalação (Windows 10/11)

Requisitos: [Python 3.11+](https://www.python.org/downloads/), [Node.js LTS](https://nodejs.org) e, para a IA grátis, [Ollama](https://ollama.com).

```powershell
git clone https://github.com/EPLS21/sexta-feira.git
cd sexta-feira
.\instalar.bat
.\iniciar.bat
```

Na primeira vez ela baixa o modelo de ativação (31 MB) e o Whisper (cerca de 500 MB).

### Rodar só pelo terminal (para testar)
```powershell
.venv\Scripts\python -m sexta --texto
```

### Testes
```powershell
.venv\Scripts\python tests\test_intents.py
```

## Estrutura

```
sexta/
  brain.py          cérebro: atalhos rápidos -> IA com ferramentas -> confirmação
  intents.py        entende os pedidos comuns sem IA
  llm.py            Ollama, Groq, Gemini, OpenRouter, OpenAI, Anthropic
  skills/           habilidades (cada uma vira uma ferramenta para a IA)
  voz/ouvir.py      palavra de ativação, segurar-para-falar e Whisper
  voz/tts.py        vozes online e offline, estilos (mordomo, robô...)
  servidor.py       WebSocket local que liga o núcleo à interface
ui/                 interface Electron (barra do topo + modo imersivo)
```

### Criar uma habilidade nova
```python
from sexta.skills.registry import skill, P

@skill("dizer_oi", "Cumprimenta alguém pelo nome.", {"nome": P("string", "Nome da pessoa")}, ["nome"])
def dizer_oi(nome: str):
    return f"Olá, {nome}!"
```
Pronto: a IA já sabe usar.

## Próximos passos
- [ ] App no celular pela rede Wi-Fi (QR Code)
- [ ] Spotify com capa, fila e escolha de aparelho (API oficial)
- [ ] Google Agenda
- [ ] Widgets na área de trabalho
- [ ] Treinar a própria palavra de ativação falando 4 vezes
- [ ] Instalador `.exe` (electron-builder)
- [ ] Mac e Linux testados

## Licença
MIT. Use, modifique e compartilhe à vontade.
