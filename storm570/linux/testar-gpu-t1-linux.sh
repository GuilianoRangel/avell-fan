#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$(realpath -- "$0")")"
node=/sys/bus/wmi/devices/ABBC0F6F-8EA1-11D1-00A0-C90629100000
escritor=(sudo dd)
if [[ ${AVELL_CURVA_GTK:-0} == 1 ]]; then
    escritor=(/usr/bin/pkexec --disable-internal-agent /usr/bin/dd)
elif [[ ${AVELL_SUDO_NAO_INTERATIVO:-0} == 1 ]]; then
    escritor=(sudo -n dd)
fi
# Apenas o caminho de curvas temporárias. Não recarrega módulos.
if [[ $# != 5 || $1 != --perfil-temporario || ! $2 =~ ^(nova|[0-9]+)$ ||
      ! $3 =~ ^(--curvas-60s|--curvas-[2-5]min)$ ]]; then
    echo 'Perfil temporário requer tentativa, duração e duas curvas.' >&2
    exit 2
fi
controle_perfil=$2
shift 2
lista='^([0-9]{1,3},){15}[0-9]{1,3}$'
if [[ $# != 3 || ! ${2:-} =~ $lista || ! ${3:-} =~ $lista ]]; then
    echo 'Informe duas curvas de 16 porcentagens, primeiro CPU e depois GPU.' >&2
    exit 2
fi
operation="split-curves${1#--curvas}=$2/$3"
# Em checkouts diferentes, a trava se refere ao mesmo dispositivo WMI.
exec {trava_ensaio}<"$node"
if [[ $controle_perfil != nova ]]; then
    # A tentativa anterior já recebeu a parada. Aguarde a conferência do seu log.
    flock "$trava_ensaio"
else
    flock -n "$trava_ensaio" || { echo 'Outro ensaio está em execução.' >&2; exit 1; }
fi
[[ $(cat /sys/module/storm570_wmi/version) =~ ^4[6789]$ && -r $node/fan_profile_state &&
   -e $node/fan_session_stop && $(cat /sys/class/dmi/id/product_sku) == NB004703 &&
   $(cat /sys/class/dmi/id/ec_firmware_release) == 1.14 ]] || {
    echo 'Requer STORM NB004703, EC 1.14 e módulo V46, V47, V48 ou V49.' >&2; exit 1
}
pasta_logs=../logs/linux/novos
if [[ ${AVELL_CURVA_GTK:-0} == 1 || $PWD == /usr/share/avell-fan/storm570/linux ]]; then
    pasta_logs=${XDG_STATE_HOME:-"$HOME/.local/state"}/avell-fan/curvas
fi
mkdir -p "$pasta_logs"
log=$(mktemp "$pasta_logs/fan-gpu-t1-linux-XXXXXXXX.log")
echo "Log: $log"
run_trial() {
    local operation=$1 result anterior
    printf "Operacao %s\n" "$operation"
    echo 'timed_history=1'
    printf 'Base\n'
    python3 stormctl.py base-bancada || return 1
    anterior=$(<"$node/fan_curve_error")
    if [[ $controle_perfil != nova && $anterior != "attempt=$controle_perfil operation=none" ]]; then
        echo 'Outra tentativa ocorreu durante a conferência da base.' >&2; return 1
    fi
    [[ $anterior =~ ^attempt=([0-9]+)\  ]] || return 1
    echo "profile_attempt=$(( (BASH_REMATCH[1] + 1) & 0xffffffff ))"
    # Each sysfs command fits in one block. A refused store must not be replayed.
    local -a bloco=(bs=4096 count=1 iflag=fullblock conv=nocreat,notrunc status=none)
    result=0
    "${escritor[@]}" of="$node/fan_gpu_t1_test" "${bloco[@]}" <<<"$operation" || result=$?
    printf 'Retorno\n'
    cat "$node/fan_control_state" "$node/fan_curve_phase" "$node/fan_curve_error"
    cat "$node/fan_m4t1_samples"
    if (( result != 0 )); then
        echo 'Ensaio recusado ou nao confirmado. Confira o erro da escrita e o numero da tentativa.'
        return "$result"
    fi
    echo "Pulso concluido, seletores restaurados e banco zerado."
}
run_trial "$operation" 2>&1 | tee "$log"
# run_trial roda no pipeline com tee. Obtenha a identidade do próprio log.
tentativa=$(sed -n 's/^profile_attempt=\([0-9][0-9]*\)$/\1/p' "$log")
python3 stormctl.py verificar-retorno --tentativa "$tentativa" | tee -a "$log"
printf 'profile_return_verified=%s\n' "$tentativa" >> "$log"
python3 stormctl.py verificar-pulso "$log"
