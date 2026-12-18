# Avell Fan no STORM 570 TI

Esta variante atende ao **Avell 570 TI, placa STORM 570 TI, SKU NB004703, EC 1.14**. A referência de hardware usa Ubuntu 26.04.1 amd64, kernel 7.0.0-48-generic e Secure Boot ativo com a chave local do DKMS cadastrada. Outros kernels e revisões ainda precisam de validação.

O aplicativo identifica o modelo pelo DMI. No STORM, usa a telemetria de `avell570` e os perfis de `avell-storm570` publicados pelo [módulo WMI V46](../storm570/driver/storm570_wmi.c). As ventoinhas ficam sob controle do firmware no uso diário. Para o C62 LIV, continuam disponíveis o serviço, o editor de curvas e o driver originais do [Avell Fan](../README.md).

## Começar sem alterar o notebook

Com o módulo V46 já carregado e os perfis nativos habilitados, rode na raiz do clone, sem sudo.

```bash
./avell-fan status
./avell-fan curva estado
./avell-fan-gui
```

No STORM, `./testar.sh` sem argumentos faz a mesma leitura de `status`. Se o driver estiver ausente, instale a variante correta antes de prosseguir. O painel mostra temperaturas de CPU e GPU, PWM solicitado em porcentagem e o histórico dos últimos cinco minutos. A conversão dos contadores para RPM ainda não foi calibrada.

## Pacotes para Ubuntu amd64

**Use apenas a variante STORM neste modelo.** O instalador e o pacote genéricos usam outro controlador WMI. O pacote de interface STORM declara conflito com `avell-fan`. Se já houver uma instalação manual em `/usr/local` ou um serviço legado em execução, confira a migração antes de remover pacotes. Quem já tem o driver e o Avell Luz pode testar a interface diretamente pelo clone.

Com Git, Make, dpkg-dev e os cabeçalhos correspondentes ao kernel, gere os três pacotes sem sudo. O módulo precisa da API de `platform_profile` do kernel de referência.

```bash
./packaging/build-storm570.sh
cd dist/storm570
sha256sum -c SHA256SUMS
sudo apt install ./avell-storm570-dkms_46-1+storm1_amd64.deb ./avell-luz_0.2.0-1+storm1_amd64.deb ./avell-fan-storm570_1.1+storm1_amd64.deb
```

Revise a transação do APT. Em uma instalação com o pacote genérico anterior, o APT propõe removê-lo e substituir sua interface pela variante STORM. O pacote `python3-gi-cairo` é necessário para desenhar o gráfico. O DKMS compila o módulo para a máquina de destino. Com Secure Boot, confirme a assinatura e o cadastro da chave antes de depender da carga no próximo boot. A instalação não substitui o módulo já carregado. Após inicializar, confira o vínculo antes de testar os controles.

```bash
dkms status -m avell-storm570
modinfo -F signer storm570_wmi
cat /sys/module/storm570_wmi/version
cat /sys/module/storm570_wmi/parameters/perfis_nativos
powerprofilesctl list
avell-fan status
```

O esperado é versão 46, parâmetro `Y` e driver de plataforma `platform_profile`. O pacote da interface não instala o serviço de controle legado, módulos TUXEDO ou regras de sessão. Para remover só a interface, use `sudo apt remove avell-fan-storm570`. Os pacotes `avell-luz` e `avell-storm570-dkms` podem ser removidos separadamente. A remoção do DKMS só se reflete no módulo em memória após descarregamento ou novo boot.

## Botão físico e painel Energia

| Comando | Ubuntu | Firmware | LED |
| --- | --- | --- | --- |
| `avell-fan perfil economia` | Economia de energia | Office | Verde |
| `avell-fan perfil equilibrado` | Balanceado | Game | Azul |
| `avell-fan perfil desempenho` | Desempenho | Turbo | Roxo |

O botão de velocímetro e o painel usam o mesmo perfil de plataforma. `avell-fan proximo` percorre os modos disponíveis. O aplicativo usa `powerprofilesctl` e confere a resposta na plataforma. Turbo exige a fonte AC0. Em `custom`, com o controlador ocupado ou com seletores desconhecidos, o driver pode recusar a troca. Verifique a leitura após usar o botão físico. O controle de carga da bateria, o Fn Lock e os comandos manuais do C62 ficam indisponíveis nesta variante.

## Teclado, barra e iluminação de partida

A aba **Iluminação** abre o [Avell Luz](../storm570/linux/avell-luz-gui.py) em processo próprio, mantendo GTK 3 e GTK 4 separados. O pacote fornece os comandos de sessão via polkit, o perfil de exemplo e as unidades de retomada após suspensão. A política distingue a sessão local ativa da gravação de partida, que requer autorização administrativa.

```bash
avell-fan luz rgb 000000 15 --listar-teclas
avell-fan luz perfil-luz aplicar /usr/share/avell-luz/perfis/wasd-vermelho-raindrop.json --simular
avell-fan luz barra breathing --cor 00ff00 --brilho 75 --velocidade 3
avell-fan luz barra raindrop
avell-fan luz teclado apagar
avell-fan luz teclado restaurar
```

Remova `--simular` para aplicar o exemplo de WASD e setas em vermelho com Raindrop azul. Para salvar as duas composições, aplique ambas durante o boot e use `avell-fan luz perfil-luz salvar "$HOME/luz.json"`. Para restaurar uma parte, use `avell-fan luz perfil-luz aplicar "$HOME/luz.json" --dispositivo barra` ou escolha `teclado`.

As prévias abaixo não gravam a partida. Acrescente `--aplicar` somente para salvar o padrão Welcome por USB. A seleção persiste após desligar, inclusive após remover o pacote.

```bash
avell-fan luz welcome salvar-usb teclado gaming --cor ff0000
avell-fan luz welcome salvar-usb barra raindrop
```

## Curvas temporárias no clone

Os testes de bancada validaram duas curvas independentes, com 16 pontos por canal, em sessões temporárias. A prévia abaixo funciona sem escrita no controlador.

```bash
./avell-fan curva aplicar storm570/perfis-linux/M4T1-GPU30-T1-35.json --piso-cpu 40 --minutos 1 --simular
```

A aplicação física exige acompanhamento em repouso, base compatível e autorização para a escrita. Sem `--simular`, o prazo de 1 a 5 minutos é controlado pelo módulo. A CLI verifica a base, acompanha a tentativa e verifica o retorno ao firmware. Consulte `./avell-fan curva estado` e use `./avell-fan curva automatico` para solicitar o retorno antecipado. Se o controlador recusar a base ou indicar recuperação pendente, interrompa o ensaio. O estado de energia do uso diário pode ser incompatível com o da bancada. Os registros ficam em `storm570/logs/linux/novos/`, fora do Git.

## Fluidez da sessão Ubuntu (opcional)

O [guia de fluidez](../storm570/perfis-fluidez/README.md) traz os perfis de referência, as medições com 4 e 8 workers e a reversão. A partir do clone, `./avell-fan fluidez estado` apenas consulta a sessão. O comando `./avell-fan fluidez comparar 06-oomd 07-cargas` compara os arquivos de referência. O perfil 07 mantém a NVIDIA ativa, configura alertas de pressão e limita as cargas reconhecidas a uma cota de 4 CPUs, 8 GiB antes da desaceleração, teto de 12 GiB e até 4 GiB de swap. O consumo de bateria pode aumentar.

Os pacotes não ativam essas políticas. Confira UID, GPU e caminhos antes de optar por elas. Em instalações anteriores continue usando o clone que iniciou o monitor para alterar ou reverter o perfil. Os dois clones compartilham os nomes das unidades e usam caminhos diferentes.

## Verificação para colaboradores

```bash
make -C storm570 verificar
xvfb-run -a python3 tests/gui_storm570.py
make -C storm570/driver
```

Os testes offline cobrem o EC simulado, restrições de energia, leitura de sensores e transporte HID simulado. O teste GTK exercita os dois modelos com dados simulados. A compilação usa os cabeçalhos do kernel local e não carrega o módulo. O fork foi conferido em leitura no STORM. As validações físicas de botão, LEDs, suspensão, iluminação de partida e curvas temporárias vêm do port de origem. Ainda falta testar a instalação conjunta dos três pacotes e a interface em um C62 físico.

A contribuição de GuilianoRangel usa GPL-3.0-or-later, com o módulo Linux sob GPL-2.0-or-later conforme os identificadores SPDX. O transporte WMI e o teclado tomam como referência os drivers Uniwill e ITE 8291 do [TUXEDO](../vendor/tuxedo-drivers/).
