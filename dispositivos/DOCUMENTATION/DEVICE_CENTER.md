# JARVIS Device Center

Painel central que mostra os dispositivos (PC, POCO F7, S20 FE), se estão online, e envia uma solicitação
para qualquer um deles: "JARVIS, abra meu projeto no computador."

## Instalação (Windows 10)

1. Instale o Python 3.11+ (marque "Add python.exe to PATH").
2. Dê dois cliques em `install.bat`.
3. Edite `CONFIG\pc_agent.toml`: informe a pasta do seu projeto em `[projects]` (`default = '...'`).
4. Dê dois cliques em `criar_atalho.bat`: cria o atalho **JARVIS** na Área de Trabalho. Abra o JARVIS por ele (ou por `start_jarvis.bat`).
   É um programa com janela própria do Windows (Tkinter, que vem com o Python); não usa navegador. Ele liga o Core e o agente
   do PC por dentro, e fechar a janela encerra tudo.
5. `diagnostico.bat` mostra o que está configurado; `stop_jarvis.bat` encerra o que sobrar.

## Parear um dispositivo

1. Na janela do JARVIS, clique em **Parear dispositivo**: aparece um código `XXXX-XXXX` válido por 5 minutos, de uso único.
2. Neste PC: clique em **Parear este PC agora**. Pronto: o PC fica online sem reiniciar nada.
3. Celulares: o app Android **ainda não existe** (ver limitações). O protocolo está descrito abaixo.

## Usar

Escreva no **Comando central** ou escolha o dispositivo pelos botões. Exemplos: "abra meu projeto no computador",
"abra o bloco de notas no computador", "pesquise arquivos relatório", "minimize todas as janelas", "bloqueie a tela",
"avise no S20 carregue o celular". Ações sensíveis (ex.: desligar o PC) só são enviadas depois de você
clicar em **Confirmar**. **Parar tudo** suspende o envio e faz os agentes recusarem comandos.
Se o dispositivo estiver offline, o comando fica na fila (24 h) e é entregue quando ele voltar.

## OpenJarvis (IA)

Pedidos diretos são entendidos por regras em português (offline). Frases livres vão ao
[OpenJarvis](https://github.com/open-jarvis/OpenJarvis), que só pode escolher uma ação do catálogo e um dispositivo
existente; o Core valida tudo. Para ativar: instale o OpenJarvis, rode
`jarvis serve --host 127.0.0.1 --port 8000 --engine ollama --model qwen3:8b --agent simple` e ajuste `[ai]` em
`CONFIG\jarvis.toml`. Sem ele, o painel indica "IA local desativada/offline" e as regras continuam funcionando.

## Segurança

- Token individual por dispositivo (só o hash fica no Core); token de administrador em `CONFIG\admin_token.txt`.
- Cada comando é assinado (HMAC-SHA256) e tem validade; o agente recusa assinatura inválida, expirado ou repetido.
- Nenhum programa ou caminho vem da rede: o agente só usa o que está em `CONFIG\pc_agent.toml`.
- O Core escuta só em `127.0.0.1`. Para os celulares, use o IP Tailscale do PC em `[server] host`; não exponha à internet.
  A criptografia do tráfego entre aparelhos vem do Tailscale (ou de TLS configurado no Core).

## Protocolo dos dispositivos (para o app Android)

WebSocket em `/ws/device` com `Authorization: Bearer <token>`. O Core envia `welcome` e `command`
(`id, action, params, issued_at, expires_at, sig`); o dispositivo responde `hello` (capacidades), `ack`, `result`
(`ok`, `detail`) e `ping` a cada 15 s. Veja `NETWORK/jarvis_protocol` (catálogo de ações) e
`ANDROID/simulador` (cliente de referência em Python).

## Limitações conhecidas

- **App Android não existe.** Há apenas um simulador em Python usado nos testes; os celulares só ficam online se algo
  falar o protocolo acima.
- As operações do Windows (abrir, janelas, bloquear, desligar, voz) **não foram executadas em um Windows real**:
  os testes rodaram em Linux com um backend simulado. Valide no seu PC (`diagnostico.bat` e testes manuais).
- O agente confirma que o programa foi iniciado, não que a janela apareceu.
- O OpenJarvis foi testado contra um servidor simulado, não contra uma instalação real.
- **A janela Tkinter nunca foi aberta de verdade** (o ambiente de desenvolvimento não tem Tk). A lógica (cliente da API, pareamento, estado→tela, botões) foi testada com um Tk simulado e com um Core real; o visual precisa ser conferido por você.
- Os `.bat` não foram executados num Windows. O pareamento por QR Code, a voz e os gestos não fazem parte desta entrega.
- No painel, o WebSocket real só foi testado em memória; o servidor `uvicorn` aqui não tinha o pacote `websockets`.
  A janela e o painel web usam consultas periódicas ao Core. O painel web (`INTERFACE/device_center`) segue disponível em http://127.0.0.1:8765 como alternativa.
