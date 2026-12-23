# Disk Replace Wizard • Extensão da Web GUI no servidor

Versão 1.1.0-beta para avaliação em laboratório

O pacote instala o assistente no nó Proxmox VE. A interface é servida pelo pveproxy já existente. Os utilizadores não instalam extensões, scripts ou certificados no navegador. A substituição, as duas autorizações e o acompanhamento do estado ficam na interface. Só a administração do pacote exige acesso root ao nó.

**Estado da validação** — testes de lógica e de integração simulada. A extensão é de terceiros e depende de detalhes internos do Proxmox. A versão não foi executada num hipervisor Proxmox real. Ainda faltam a validação visual no navegador, o ensaio em armazenamento descartável e o teste de arranque físico. Usa primeiro um laboratório da mesma versão do nó.

## 1. Instalação

### Repositório APT público

Este canal beta independente destina-se a nós de laboratório amd64 com APT 2.4 ou posterior. O ficheiro de configuração inclui a chave pública restrita a esta origem. Verifica a impressão digital ou o hash por um canal independente antes de confiar na chave.

Chave APT · `95F8 94A1 FDBB 5F99 E57C 7C7E 193D 1E4D 39B5 B36D`

Em cada nó de teste, como root, configura a origem uma única vez.

```bash
(
  set -eu
  src=$(mktemp)
  trap 'rm -f -- "$src"' EXIT
  curl -fsSL https://banaipept.github.io/disk-replace-wizard/apt/disk-replace-wizard.sources -o "$src"
  echo "f11d7b93ba01a1323d914afd18e8931780a3d077065ccb7ad93d6b8c9e9a7fb0  $src" | sha256sum -c -
  install -m 0644 "$src" /etc/apt/sources.list.d/disk-replace-wizard.sources
  apt update
  apt-cache policy disk-replace-wizard
)
```

Para a primeira instalação usa `apt-get install disk-replace-wizard`. O instalador verifica a compatibilidade e ativa a extensão em modo de leitura. Para atualizar, com os índices APT já atualizados, basta executar o comando habitual.

```bash
apt-get upgrade
```

Se o índice estiver desatualizado, executa primeiro `apt-get update`. O upgrade também atualiza outros pacotes elegíveis. Reserva uma janela de manutenção e mantém uma consola independente disponível. A desativação é automática antes de substituir os ficheiros. O instalador volta a verificar a compatibilidade, prepara a interface e repõe a extensão. Os serviços de gestão podem reiniciar. Se houver uma operação pendente, um bloqueio de escrita ou um registo inválido, a atualização pode parar. Não interrompas a substituição para forçar a atualização.

**Primeira migração da 0.6 ou 0.7** — o pacote antigo apaga a configuração de ativação antes de passar o controlo ao novo instalador. A extensão fica ativa em modo de leitura nos nós compatíveis, mesmo que estivesse desligada. Apenas para a manter desligada nesta migração, cria previamente o ficheiro vazio `/etc/disk-replace-wizard.disabled` como root. A partir da 0.8, o próprio comando de desativação guarda essa preferência. A atualização revoga autorizações temporárias e permissões de escrita de laboratório.

O APT mantém os pacotes assinados 0.6.0~beta, 0.7.0~beta, 0.8.0~beta, 0.9.0~beta e 1.0.0~beta. As versões anteriores ao canal APT continuam no GitHub. Para deixar de acompanhar este canal, remove apenas `/etc/apt/sources.list.d/disk-replace-wizard.sources` e atualiza o índice.

### Alternativa com o pacote avulso

O pacote `disk-replace-wizard_1.1.0-beta_all.deb` da release tem assinatura OpenPGP incorporada e uma assinatura externa. A chave `release-key.asc` é exclusiva da release. A chave `archive.gpg` assina os índices APT. Com uma cópia fidedigna do repositório, descarrega os ficheiros da release para uma pasta vazia e executa aí `bash /caminho/scripts/verify-release.sh "$TRUSTED_RELEASE_FINGERPRINT"` antes de instalar. Usa a impressão digital da release recebida separadamente. Consulta também a verificação de proveniência no README. Depois de verificar, instala com `apt install ./disk-replace-wizard_1.1.0-beta_all.deb`. A ativação é automática.

Se precisares de diagnosticar uma falha, usa `disk-replace-wizard-plugin status` e `disk-replace-wizard-plugin check`. Após corrigir a incompatibilidade podes reativar com `disk-replace-wizard-plugin enable`.

**Por defeito, a extensão funciona em modo só de leitura.** Permite consultar, simular e acompanhar operações. Apenas num nó de laboratório isolado com discos descartáveis, o administrador pode ativar a escrita com `disk-replace-wizard-plugin enable --lab-writes`. A opção expira quando o nó reinicia. Para voltar ao modo de leitura usa `disk-replace-wizard-plugin read-only`. A mudança de modo invalida os planos temporários. Cada substituição continua a ser confirmada integralmente na interface.

Se faltar o ficheiro temporário da interface, consulta `journalctl -u disk-replace-wizard-render.service -b` antes de continuar.

Acede diretamente ao endereço HTTPS habitual do nó, inicia sessão como root@pam e usa Ctrl+F5. Em cluster instala e ativa o pacote nos nós que servem a interface e nos nós de destino. Valida primeiro a ligação direta a cada nó.

O instalador testa a configuração dos serviços antes de ativar. Em caso de erro no arranque ou na verificação da vista do pveproxy, tenta retirar as configurações adicionadas e reiniciar os serviços originais. Isto não garante a recuperação de uma falha externa. Verifica sempre o acesso após a operação.

## 2. Como utilizar a janela modal

1. Abre **Nó → Discos → ZFS → Detalhes da pool** e seleciona o membro REMOVED, UNAVAIL, FAULTED ou OFFLINE. O botão **Substituir disco…** aparece na barra da árvore ZFS.
2. Clica nos painéis da **origem** e do **destino** para consultar as informações disponíveis. A origem é o membro em falha. O membro saudável aparece à parte em **Membros ZFS saudáveis**. Não uses o seu número de série em nenhum dos campos. A informação corresponde ao inventário da seleção. Fecha e reabre se houver alterações físicas.
3. Escolhe o destino e carrega em **Simular**. A lista inclui candidatos sujeitos à validação detalhada. Compara o nó, a pool, o membro, o percurso, a capacidade e o identificador com o inventário físico. Partições, tabelas ou assinaturas detetadas bloqueiam uma nova substituição. Uma assinatura vazia não comprova que não existam dados.
4. Introduz manualmente os dois identificadores completos, respeitando a ordem e as maiúsculas. Transcreve a frase ZFS com a pool e o GUID numérico. Confirma os backups e que o destino está livre de qualquer utilização. O plano dura dez minutos desde a criação.
5. Clica em **Iniciar substituição**. O servidor repete as verificações e cria uma autorização de utilização única, válida por 120 segundos e limitada pela validade do plano. Revê os identificadores na janela final e confirma ou cancela. Não é pedida autorização na Shell. O botão de cancelar antes do envio evita a execução na interface. Uma autorização ainda não usada expira no servidor. Fechar uma janela não interrompe uma operação já enviada.
6. Consulta a tarefa do Proxmox. Quando fechares o visualizador, abre-se o estado da pool. Podes voltar a abrir **Estado e arranque** na barra ZFS, mesmo quando o membro antigo já desapareceu. Usa **Atualizar** para acompanhar a reconstrução. Se a ligação cair, consulta as tarefas e o estado antes de repetir qualquer operação.
7. Numa pool de dados confirma os membros esperados, ONLINE e zero erros. Para a pool do sistema completa também o passo de arranque, descrito abaixo.

O idioma é obtido a partir de PVELangCookie, depois Proxmox.defaultLang, língua da página e, em último caso, inglês. O catálogo contém 37 variantes. O suporte por idioma depende também da versão do Proxmox. O estado ZFS, identificadores, termos técnicos, utilitários externos e alguns diagnósticos mantêm o texto original. As traduções não foram revistas por falantes nativos de todos os idiomas. O aspeto usa os componentes da interface ativa. A demonstração local inclui simulação independente dos temas claro e escuro.

## 3. Identificação dos discos

| Situação | Confirmação |
|---|---|
| Número de série disponível | Transcrever a série completa |
| Membro removido com by-id ATA verificável pelo modelo de um par saudável | Série inferida do by-id guardado. A ficha indica ZFS by-id |
| Membro indisponível sem série recuperável | GUID numérico do membro, confirmado com zpool status -g |
| Disco presente sem série e com WWN | WWN completo |
| Destino sem série e sem WWN | Apenas consulta e simulação. A escrita requer uma identidade recuperável após reiniciar |
| Identificação ambígua, duplicada ou apenas /dev/sdX | Operação bloqueada |

Se a porta antiga já estiver ocupada, a ficha separa a unidade atual do membro avariado. Confirma o GUID do membro quando faltar prova da sua identidade física. O servidor rejeita sobreposições entre origem, destino e membros saudáveis e repete as verificações de topologia dentro da reserva. «Sem assinaturas conhecidas» não exclui a existência de dados.

A porta by-path identifica a ligação física. Não identifica permanentemente o SSD. Confirma a baía e a cablagem no local. Não mexas em discos, controladoras ou atribuições de VMs durante a operação. O assistente volta a verificar a identidade, o identificador da ligação, o nó, o arranque atual, os GUIDs, o modelo, a geometria e a topologia. Uma troca física entre uma verificação e a abertura de um dispositivo por outra ferramenta continua a ser possível.

A ficha apresenta, quando disponíveis, modelo, fabricante, revisão, identificador, WWN, tamanho, setores, ligação, endereços, aliases, partições e sistemas de ficheiros. Um disco retirado pode ter apenas os dados registados no ZFS. O assistente não monta as partições nem recupera ficheiros. Na janela de arranque a origem é histórica e o destino passa a ser o novo membro.

### Exemplo fictício da demonstração

| Função | Referência |
|---|---|
| Pool | lab-01 / rpool |
| Origem a substituir | DEMOOLD0001 · REMOVED |
| Destino proposto | Demo SSD B · DEMONEW0003 · WWN 0x5000000000000003 |
| Membro saudável a manter | DEMOGOOD002 · WWN 0x5000000000000002 |
| Perfil de exemplo | Legacy BIOS e GRUB · ESP CAFE-0101 |

O ficheiro demo.html é local e não envia pedidos ao servidor. Abre a modal automaticamente. Os seletores de idioma, tema, tipo de arranque e presença de série são exclusivos da demonstração. Todos os dados do exemplo são fictícios. No servidor os identificadores são obtidos do próprio nó.

## 4. Deteção automática e arranque

O firmware e o gestor de arranque são determinados separadamente. A extensão cruza /sys/firmware/efi com proxmox-boot-tool status, compara o UUID da ESP saudável e verifica Secure Boot em UEFI. Não permite escolher um gestor arbitrário na API.

| Firmware | Configuração da ESP saudável | Inicialização prevista |
|---|---|---|
| BIOS Legacy | grub | proxmox-boot-tool init ESP grub |
| UEFI | grub | proxmox-boot-tool init ESP grub |
| UEFI, Secure Boot desligado | uefi | proxmox-boot-tool init ESP, para systemd-boot |

Os estados incompatíveis, variáveis UEFI inacessíveis, ESP ambígua, combinações mistas e GRUB antigo sem gestão por proxmox-boot-tool ficam bloqueados. O perfil exige raiz ZFS com /ROOT/ e mirror de dois discos com tabela GPT de três partições, BIOS, ESP e ZFS. O disco saudável é lido para exportar a GPT. A nova tabela usa GUIDs diferentes.

Em **Estado e arranque**, só depois de o mirror estar ONLINE, sem erros, com o membro correto e a ESP validada, é oferecida a ação **Formatar a nova ESP**. Revê a partição 2, transcreve novamente os identificadores de origem e destino e a frase GRUB ou systemd-boot com o identificador do destino. Marca a confirmação e executa. Cada atualização elegível cria uma autorização para a ESP que expira em 120 segundos. O backend repete as verificações antes da escrita e valida o registo do novo UUID no final.

A formatação explícita atua sobre a ESP do destino. O `proxmox-boot-tool init` sincroniza todas as ESP registadas e pode alterar o arranque UEFI. Antes de confirmares, verifica a lista de UUIDs e identificadores dos discos. Os UUIDs sem dispositivo disponível aparecem como desconhecidos. Se a lista, as associações ou os kernels mudarem, o assistente bloqueia a operação. O membro ZFS saudável pode receber atualizações de arranque. O ZFS escreve metadados normais nos restantes membros. Não há limpeza global automática de UUIDs antigos. Não reinicies o servidor antes de terminar e verificar a tarefa de arranque. Confirma a ordem do firmware e testa o arranque redundante em manutenção, com recuperação disponível. Não existe garantia de arranque físico baseada apenas no estado do software.

### Recuperação pela interface na v1.1

Em **Estado e arranque**, o símbolo ↶ assinala a última fase registada. A secção ↓ mostra o estado atual da pool. A consulta que se segue a uma falha de ligação não volta a enviar o pedido de escrita.

- Só depois de uma revisão manual e de um novo arranque, a opção `CLOSE` permite encerrar uma operação interrompida se o assistente reconhecer a topologia original ou a substituição e não detetar uma escrita ativa. Confirma os dois identificadores e a frase apresentada. O estado `CLOSED_AFTER_REVIEW` não declara sucesso nem repete comandos de disco.
- Se uma atualização legítima de kernel alterar os ficheiros, `RENEW` permite registar novas evidências verificadas e conserva as anteriores. Para concluir, volta a testar o arranque independente. Uma alteração de firmware ou do carregador pode exigir revisão externa.
- O assistente guarda uma imagem das ESP registadas dos outros discos em `/var/lib/disk-replace-wizard-esp/` antes de iniciar a sincronização. Reserva espaço para todas as imagens e mais 1 GiB. Protege estes ficheiros e gere a retenção. A restauração não é automática.
- O registo de manutenção em `/var/lib/disk-replace-wizard-maintenance/` sobrevive a reinícios. O serviço de recuperação só tenta restaurar a integração depois de o dpkg concluir a configuração. Para diagnóstico, consulta `journalctl -u disk-replace-wizard-recover.service`.
- Verifica a presença de `lsinitramfs` para a pool de arranque. A atualização não força a instalação de novas dependências específicas do firmware. O índice APT assinado tem 90 dias de validade.

Cada escrita de laboratório requer uma unidade transitória do systemd com política de acesso a dispositivos. A atividade observada no processo que a lança pode divergir da atividade da ferramenta. Consulta o diário do serviço indicado no registo. Mantém a exclusividade da manutenção durante todo o ensaio. A política não controla alterações físicas, outros administradores ou acessos internos do kernel.

## 5. Como funciona a extensão no servidor

A integração é local, experimental e não pertence ao catálogo oficial do Proxmox. Não abre outra porta, não requer extensão no navegador, não injeta uma extensão através da conta de utilizador e não substitui arquivos do fornecedor no disco.

- O .deb instala o código em /usr/lib/disk-replace-wizard, os comandos disk-replace-wizard e disk-replace-wizard-plugin em /usr/sbin, documentação e uma unidade auxiliar disk-replace-wizard-render.service.
- A ativação acrescenta apenas os ficheiros 85-disk-replace-wizard.conf nas pastas /etc/systemd/system/pvedaemon.service.d e /etc/systemd/system/pveproxy.service.d. Os comandos ExecStart dos serviços passam a carregar um módulo Perl adicional. Mantém-se o modo de taint do serviço original. Não se alteram os scripts nem as unidades de origem. Configurações de arranque não reconhecidas bloqueiam a ativação.
- Uma unidade de preparação lê o bundle atual e gera uma cópia temporária com o assistente em /run/disk-replace-wizard-ui. O systemd apresenta essa cópia através de BindReadOnlyPaths apenas no espaço de montagem do pveproxy. A Web GUI original no disco permanece intacta. O pvedaemon não recebe um espaço de montagem privado. Nodes.pm, index.html.tpl e pvemanagerlib.js não são escritos pelo instalador.
- A rota POST /nodes/{node}/diskreplacewizard é registada em memória. Usa a autenticação e os controlos de pedidos do Proxmox, exige Sys.Modify e root@pam e verifica o nó. A autorização Web e a confirmação ocorrem na mesma sessão administrativa. Não constituem dois fatores de autenticação. Um administrador que controla a sessão pode utilizar diretamente a API, sujeito às validações do servidor.
- A extensão aceita apenas as operações explicitamente enumeradas. Não oferece execução livre de comandos. Os planos e registos temporários ficam em /run/disk-replace-wizard, com acesso reservado a root. As ações são registadas no journal. Não basta enviar o pedido de execução sem o plano válido e a autorização correspondente.

**Limites** — apenas uma falha por pool degradada, contadores a zero e sem outras operações detetadas. Suporta mirrors e RAIDZ simples para dados, em nós com raiz ZFS e com destino livre de partições e assinaturas. Para a raiz permite inspecionar GPT, PMBR e UFS. A escrita nesse destino fica bloqueada. Rejeita referências detetadas em VM/CT, montagens, swap, dependências, assinaturas protegidas e outras pools. Não é adequado para SAN, multipath, Ceph ou armazenamento partilhado. Não consegue identificar todos os usos externos, dispositivos atribuídos diretamente por PCI ou alterações concorrentes efetuadas por outras ferramentas. Não usa replace forçado, detach, destroy ou zap-all.

### Recuperação após uma interrupção

O registo em `/var/lib/disk-replace-wizard` é reservado a root. Guarda identificadores dos dispositivos e o histórico das fases, separado das autorizações temporárias. É preservado na remoção do pacote. A perda do sistema de ficheiros raiz pode também destruir o registo. O bloqueio cooperativo e a sondagem de acesso exclusivo não impedem todas as escritas externas ou a remoção física.

Abre **Estado e arranque** ou consulta `disk-replace-wizard status rpool`, substituindo `rpool` pelo nome correto. Compara o identificador da tarefa, a fase e o estado de ZFS. O tempo apresentado mede a duração da fase. O assistente consulta os contadores de E/S do processo e dos subprocessos visíveis aproximadamente a cada cinco segundos. STALLED sinaliza 120 segundos sem atividade observada. UNKNOWN indica uma amostra ausente ou desatualizada. O controlador e o kernel podem continuar a trabalhar. O assistente compara o PID e a hora de início com o UPID do Proxmox. Durante um envio demorado de `zpool replace`, mostra também o estado ZFS quando disponível. Nenhum alerta termina ou repete a escrita.

O registo distingue NOT_STARTED (falha confirmada no arranque do comando), STARTED (processo iniciado), UNKNOWN (resultado incerto) e EXITED (processo terminado, com código de saída). Uma recusa exige nova confirmação. Um código de erro bloqueia a recuperação automática. O código zero ainda exige a verificação do resultado no disco. O SHA-256 deteta corrupção acidental do registo. Quem dispõe de privilégios de root pode alterar o registo e recalcular o resumo.

- Em `GPT_WRITING`, o assistente valida a tabela existente. Em `GPT_VERIFIED`, pode pedir nova confirmação apenas para o replace.
- Em `REPLACE_SUBMITTING` ou `RESILVERING`, verifica a tarefa e os membros da pool. Não repitas a substituição.
- Quando o sistema não permite observar os processos descendentes, o estado mantém-se em `UNKNOWN`. A indicação `PID I/O` refere-se apenas à atividade observada no processo principal.
- Em `BOOT_INITIALIZING`, uma falha de comunicação não permite repetir o `init`. O assistente volta a verificar a pool, o registo das ESP e os ficheiros. Se não conseguir verificar o resultado, mantém o bloqueio. Uma recusa confirmada antes de lançar o processo permite voltar à fase anterior e pedir nova confirmação. Consulta a [matriz de segurança](docs/VALIDATION.md#safety-matrix).
- Depois da formatação, se a ESP puder ser validada e o comando ainda não tiver sido submetido, a ação `proxmox-boot-tool init` pede nova confirmação sem voltar a formatar. O assistente verifica o registo do UUID, o sistema de ficheiros e as entradas do GRUB ou systemd-boot. Confirma o conjunto de versões, os caminhos explícitos, a raiz ZFS e o conteúdo integral de cada kernel e initrd contra `/boot`. Em UEFI valida também a arquitetura x86-64, as secções e o ponto de entrada PE. Compara os ficheiros EFI necessários com os da ESP saudável. Versões diferentes podem bloquear a conclusão mesmo que sejam ambas legítimas. A verificação das assinaturas depende dos certificados locais e não reproduz toda a política de confiança do firmware. Configurações personalizadas podem ficar bloqueadas. Uma ESP inconsistente fica bloqueada.
- Após reiniciar o nó, uma identificação apenas por porta é insuficiente. Confirma fisicamente qualquer dúvida. Em `NEEDS_REVIEW` ou `LEGACY_REVIEW`, preserva o histórico e usa a consola independente. Não apagues os registos para desbloquear o assistente.
- `BOOT_VERIFIED` indica que as verificações lógicas passaram. O teste de arranque independente fica pendente e o APT pode atualizar a extensão.
- Se o comando `init` terminar com erro, a opção de rever a ESP pede os dois identificadores e a frase CHECK. Só verifica o resultado existente. O código de erro original fica no histórico. Se faltar uma prova, mantém o bloqueio.
- `COMPLETE` numa operação de arranque da v1.1 exige a declaração do operador após o teste independente. Os registos antigos aparecem como `LEGACY_UNVERIFIED`. Para uma pool de dados basta concluir a verificação ZFS.

### Antes e depois do arranque de teste

O motor verifica cada ESP registada e presente antes de escrever a GPT, antes da preparação de arranque e depois do init. Compara os kernels e initrds com /boot e guarda os hashes no registo privado. Uma entrada antiga sem disco aparece como desconhecida. Se faltar uma ESP que deveria estar acessível, interrompe a intervenção e investiga.

- **BIOS**. Verifica indicadores de código GRUB no MBR, conteúdo da partição EF02 e módulos i386-pc. Estes sinais não garantem que a máquina arranque.
- **UEFI**. Exige `efibootmgr`, entradas ativas em BootOrder com PARTUUID e caminho coerentes e ausência de BootNext pendente. Se existir um carregador alternativo, compara-o com o esperado.
- **GRUB e systemd-boot**. Só aceita configurações cuja seleção consiga interpretar. Menus dinâmicos, escolhas guardadas e algumas configurações geradas podem bloquear a operação. Não alteres uma configuração funcional só para ultrapassar o bloqueio.
- **Secure Boot**. Exige `sbverify` do pacote sbsigntool e os certificados de assinatura `shim.pem`, `grub.pem` e `kernel.pem` em `/etc/disk-replace-wizard/trust/`. Obtém os certificados por um canal independente do disco em análise. Os ficheiros e diretórios devem pertencer a root, sem escrita para grupo ou outros. O upgrade não instala certificados nem altera a confiança no firmware. Revogações e política MOK continuam a exigir validação própria.

Num laboratório com consola independente, testa o arranque tendo apenas o disco novo disponível para arrancar. Restabelece o mirror e confirma que está ONLINE e sem erros. Abre **Estado e arranque** na operação da pool correspondente. É necessário um novo arranque, discos identificáveis, evidências inalteradas e, em UEFI, BootCurrent associado à nova ESP. Apenas se o teste teve sucesso, confirma ambos os identificadores e a frase BOOT. A declaração fica registada. A interface não reinicia o nó, não desliga discos e não consegue provar sozinha a escolha do disco em BIOS.

Os registos da v1.1 usam o formato 2. A leitura de históricos anteriores continua suportada. Evita regressar a uma versão anterior do programa sobre registos novos.

### Exportação opcional do histórico

Para guardar cópias independentes, monta um sistema de ficheiros privado com suporte a ligações físicas em `/mnt/disk-replace-wizard-export`. O diretório montado tem de pertencer a root e ter permissões 0700. Usa armazenamento fisicamente independente para recuperação de desastres. A exportação está desligada por defeito. Para a agendar aproximadamente a cada minuto, usa `systemctl enable --now disk-replace-wizard-export.timer`. Para uma cópia pontual usa `disk-replace-wizard-plugin export`.

As cópias contêm identificadores de hardware e caminhos de discos. Restringe o acesso e gere a retenção. A exportação inclui os registos persistentes validados. Não inclui autorizações temporárias e não inicia qualquer recuperação automática.

## 6. Desativar, remover e atualizar

Para ocultar a extensão e regressar à vista normal mantendo o pacote instalado, executa `disk-replace-wizard-plugin disable`. Para remover o pacote diretamente, executa o comando abaixo.

```bash
apt remove disk-replace-wizard
```

O efeito é global para o nó. A remoção tenta desativar a integração, reinicia os serviços de gestão quando a extensão estava ativa e remove os ficheiros do pacote. Atualiza o navegador com Ctrl+F5. Não são restauradas cópias antigas do Proxmox. Um ficheiro de configuração que tenha sido modificado por terceiros é preservado e a remoção fica suspensa para revisão. Uma pendência em qualquer pool ou um registo inválido impede a remoção normal. Para recuperar apenas a interface, `disk-replace-wizard-plugin detach-ui` desativa a integração e preserva o motor e o histórico. Este comando recusa avançar enquanto houver um bloqueio de escrita. A remoção não desfaz operações em discos.

A partir da 0.8, uma configuração APT própria desativa temporariamente a extensão ativa nas transações com `pve-manager_*.deb` ou `proxmox-widget-toolkit_*.deb` e tenta repô-la no final. Esta integração não abrange ficheiros com outros nomes, instalações diretas de pacotes Proxmox por dpkg ou a transação inicial que instala esta configuração. Valida sempre a compatibilidade nas mudanças de versão principal do Proxmox. Se a interface falhar após instalar, usa a consola independente para executar disk-replace-wizard-plugin disable e verificar os serviços.

```bash
systemctl is-active pvedaemon pveproxy
journalctl -u disk-replace-wizard-render -u pveproxy -u pvedaemon -n 100
journalctl -g disk-replace-wizard
```

## 7. Validação e testes

Os testes usam uma pool fictícia e ferramentas de armazenamento simuladas. Para os executar usa `bash testar.sh` num computador com Python, Node.js 20 ou superior e Perl. Para reconstruir o instalador executa `bash scripts/package.sh` num sistema Debian com dpkg-deb.

Antes de usar em produção, valida em máquinas Proxmox descartáveis com a versão e configuração desejadas.

1. Regista pveversion -v e o estado e hashes dos ficheiros originais. Usa uma pool redundante e dois discos candidatos descartáveis. Regista os hashes dos discos inativos de controlo.
2. Instala o pacote, testa a ativação, abre a interface com o idioma e o tema pretendidos. Verifica a modal, ambas as fichas e a autorização por root@pam. Testa também utilizadores sem privilégios.
3. Confirma que a simulação não altera os discos. Troca a seleção, reconecta um candidato e confirma a recusa de identificadores ou autorizações antigos.
4. Testa o destino correto, a reconstrução e os hashes dos discos de controlo não escolhidos. Testa cada perfil de firmware num ambiente próprio e confirma o arranque com cada disco separadamente.
5. Remove o pacote e confirma os hashes originais, o estado das VMs, os serviços, o armazenamento e o acesso à interface. Testa o procedimento de recuperação antes de o usar num nó real.

## Referências

- [Guia de administração do Proxmox VE](https://pve.proxmox.com/pve-docs/pve-admin-guide.pdf)
- [OpenZFS zpool status](https://openzfs.github.io/openzfs-docs/man/v2.2/8/zpool-status.8.html) e [zpool replace](https://openzfs.github.io/openzfs-docs/man/v2.3/8/zpool-replace.8.html)
- [Isolamento de montagens pelo systemd](https://man7.org/linux/man-pages/man5/systemd.exec.5.html)
- [Discussão sobre extensões da Web GUI](https://forum.proxmox.com/threads/supported-way-to-extend-the-pve-web-ui-for-a-third-party-package.185017/)

## 8. Diagnóstico da interface

Recolhe primeiro o estado pelo SSH ou pela consola de gestão fora do navegador. Remove identificadores reais antes de partilhares resultados.

```bash
pveversion -v
disk-replace-wizard-plugin check
disk-replace-wizard-plugin status
systemctl is-active pvedaemon pveproxy
systemctl status disk-replace-wizard-render.service --no-pager -l
journalctl -b -u disk-replace-wizard-render -u pveproxy -u pvedaemon -n 100 --no-pager
systemctl cat pveproxy
ls -lah /run/disk-replace-wizard-ui/
ls -lah /usr/share/pve-manager/js/pvemanagerlib.js*
```

O serviço de geração termina depois de preparar o ficheiro. Pode aparecer inativo após uma execução bem-sucedida. Consulta o resultado, os registos e a presença do ficheiro em conjunto.

### Falta o ficheiro temporário da interface

Analisa os registos. Sem operações pendentes e numa janela de manutenção, executa o bloco seguinte. A execução para assim que um comando falhar. O reinício do proxy pode desligar as consolas Web.

```bash
systemctl daemon-reload &&
systemctl restart disk-replace-wizard-render.service &&
test -s /run/disk-replace-wizard-ui/pvemanagerlib.js &&
systemctl restart pveproxy &&
disk-replace-wizard-plugin status
```

Se persistir, verifica o erro no diário antes de repetir. Mantém intacto o JavaScript instalado pelo fornecedor.

### O estado indica sucesso mas o botão não aparece

Acede diretamente ao endereço do nó, atualiza com Ctrl+F5 ou usa uma janela privada. Abre os detalhes da pool e espera dois segundos. Na consola do navegador, `window.diskReplaceWizardInstalled` deve indicar `true` quando o script tiver iniciado. Se faltar a barra, recolhe a primeira mensagem de erro e a versão do gestor.

Se a interface estiver indisponível e não houver operação ou arranque pendente, executa `disk-replace-wizard-plugin disable` numa sessão independente. Confirma os serviços com `systemctl is-active pveproxy pvedaemon`. Uma falha após escrita num disco exige revisão manual antes de qualquer nova tentativa.
