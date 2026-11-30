# Assistente no celular e ligar o PC à distância (versão 2.1)

## 1. Falar com a Sexta-Feira pelo celular

- No app, toque no microfone e fale. **A resposta sai falada no celular** ("Certo. Abrir bloco de notas no PC." e, quando o PC terminar, "Pronto.").
- **Ouvir "Sexta-Feira" sempre**: no app, **Ajustes → Assistente no celular → Ouvir "Sexta-Feira" sempre**.
  - Na primeira vez o app baixa a voz offline (~31 MB). O reconhecimento roda **no próprio celular**: só o texto do pedido vai para o PC.
  - Fica uma notificação fixa "Sexta-Feira está ouvindo" (o Android exige isso para usar o microfone em segundo plano).
  - Quando o Android perguntar, permita **ignorar a otimização de bateria**; sem isso ele pode desligar a escuta com a tela apagada.
  - Depois de reiniciar o celular, abra o app uma vez para a escuta voltar (regra do Android para o microfone).
  - Exemplos: "Sexta-Feira, abra o explorador de arquivos no computador", "Sexta-Feira, ligue o computador". Ou diga só "Sexta-Feira", espere o "Sim?" e faça o pedido.

## 2. Ligar o PC à distância

Como funciona: quando o PC está desligado, a Sexta-Feira dele também está. Por isso **um celular que fica em casa** (ex.: o S20 FE no carregador, no Wi-Fi) recebe o pedido do outro celular pela rede Tailscale e manda o "sinal de ligar" (Wake-on-LAN) para o PC na rede de casa.

### No celular que fica em casa (S20 FE)
1. Instale o app 2.1 e o Tailscale (mesma conta).
2. Com o PC ligado, abra o app → **Ajustes → Este celular fica em casa e liga o PC**.
3. Permita ignorar a otimização de bateria. Deixe-o no Wi-Fi de casa e no carregador.

### No celular que anda com você (POCO F7)
Abra o app uma vez com o PC ligado (ele guarda o necessário). Depois, com o PC desligado:
- abra o app → tela **"O PC não respondeu"** → **Ligar o PC**; ou
- diga **"Sexta-Feira, ligue o computador"** (com a escuta ligada).

O app espera o PC voltar (até ~2 min) e abre a Sexta-Feira sozinho.

### No PC (uma vez) — você faz, a Sexta-Feira não mexe nisso sozinha
1. **Gerenciador de Dispositivos → Adaptadores de rede →** sua placa (Wi-Fi ou cabo) **→ Propriedades**:
   - aba **Gerenciamento de Energia**: marque **"Permitir que este dispositivo ative o computador"** e **"Permitir apenas um pacote mágico..."**;
   - aba **Avançado**: ative **Wake on Magic Packet** (e, no Wi-Fi, **Wake on WLAN / WoWLAN** se existir).
2. Desative a **Inicialização rápida**: Painel de Controle → Opções de Energia → *Escolher a função dos botões de energia* → desmarque **Ligar inicialização rápida**.
3. Na **BIOS/UEFI**, ative **Wake on LAN** / **Power On by PCI-E** (o nome muda por fabricante).
4. Para a Sexta-Feira abrir sozinha depois de ligar, deixe o atalho dela na pasta Inicializar (`Win + R` → `shell:startup`).

> ⚠️ **Wi-Fi**: a maioria dos PCs **não liga pelo Wi-Fi depois de desligado por completo** — pelo Wi-Fi costuma funcionar só a partir da **suspensão**. Se o seu não ligar, use **Suspender** em vez de Desligar, ou ligue o PC no roteador por **cabo de rede**.

### Segurança
- O celular de casa só escuta no endereço do **Tailscale** (nunca no Wi-Fi nem na internet) e só sabe fazer uma coisa: mandar o sinal de ligar.
- Cada pedido é assinado com uma chave que o PC entrega aos seus celulares, vale por 2 minutos e não pode ser repetido.
- Remover um celular no PC (Aparelhos → Remover) também tira dele o papel de retransmissor.
