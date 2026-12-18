"""Medições locais sem capturar eventos de teclado, mouse ou conteúdo das janelas."""
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess
import time

MIB=1024**2

def pressure(path, kind):
    return next(int(s.split("total=")[1]) for s in path.read_text().splitlines() if s.startswith(kind+" "))

def sample(manager):
    proc=Path('/proc')
    apps=manager/'app.slice'
    session=manager/'session.slice'
    with (proc/'stat').open() as f:
        cpu=list(map(int,f.readline().split()[1:9]))
    vm=dict(line.split() for line in (proc/'vmstat').read_text().splitlines())
    mem={s.split(':')[0]:int(s.split()[1]) for s in (proc/'meminfo').read_text().splitlines()}
    events=dict(line.split() for line in (apps/'memory.events').read_text().splitlines())
    return dict(t=time.monotonic(), cpu=sum(cpu), busy=sum(cpu)-cpu[3]-cpu[4],
                memory=pressure(proc/'pressure/memory','full'), io=pressure(proc/'pressure/io','full'),
                session_cpu=pressure(session/'cpu.pressure','some'),
                swapin=int(vm['pswpin']),swapout=int(vm['pswpout']),avail=mem['MemAvailable']/1024,
                app=int((apps/'memory.current').read_text())/MIB,
                sess_swap=int((session/'memory.swap.current').read_text())/MIB,
                high=int(events['high']))

def delays(start,end):
    # Apenas os avisos já registrados pelo GNOME, sem ler dispositivos de entrada.
    try:
        out=subprocess.run(["journalctl","-b","--no-pager","--quiet","-o","cat","_COMM=gnome-shell",
            "--since",f"@{start:.6f}","--until",f"@{end:.6f}","--grep=event processing lagging behind"],
            text=True,capture_output=True,timeout=6)
    except (OSError,subprocess.TimeoutExpired):
        return None
    if out.returncode not in (0,1) or out.stderr:
        return None
    return [int(x) for x in re.findall(r"lagging behind by (\d+)ms",out.stdout)]

def measure_window(folder,manager,name,seconds,label,unchanged):
    if not (1<=seconds<=3600) or not re.fullmatch('[a-zA-Z0-9_-]{1,48}',label):
        raise ValueError("Use de 1 até 3600 segundos e um rótulo simples sem espaços.")
    print(f"Medindo {name} por {seconds} s ({label})",flush=True)
    folder.mkdir(mode=0o700, exist_ok=True)
    start=time.time()
    samples=[sample(manager)]
    for i in range(seconds):
        time.sleep(max(0,samples[0]['t']+i+1-time.monotonic()))
        if not unchanged():
            raise RuntimeError("Perfil alterado durante a medição, comparação descartada.")
        samples.append(sample(manager))
    end=time.time()
    first,last=samples[0],samples[-1]
    def delta(key):
        return last[key]-first[key]
    elapsed=delta('t')
    if abs(end-start-elapsed)>2:
        raise RuntimeError("Suspensão ou mudança de relógio durante a medição.")
    def psi(key):
        return round(delta(key)/elapsed/10000,3)
    stamp=dt.datetime.fromtimestamp(start).astimezone()
    lag=delays(start,end)
    report=dict(inicio=stamp.isoformat(),perfil=name,rotulo=label,segundos=round(elapsed,1),
        cpu_pct=round(delta("busy")*100/max(delta("cpu"),1),1),
        memoria_full_pct=psi("memory"),io_full_pct=psi("io"),sessao_cpu_some_pct=psi("session_cpu"),
        ram_disponivel_min_MiB=round(min(x['avail'] for x in samples)),
        apps_pico_MiB=round(max(x['app'] for x in samples)), eventos_high=delta('high'),
        swap_entrada_MiB=round(delta('swapin')*os.sysconf("SC_PAGE_SIZE")/MIB,1),
        swap_saida_MiB=round(delta('swapout')*os.sysconf("SC_PAGE_SIZE")/MIB,1),
        sessao_swap_final_MiB=round(last['sess_swap']), avisos_libinput_ms=lag)
    path=folder/(stamp.strftime("%Y%m%d-%H%M%S-%f")+"-"+name+".json")
    with path.open('x') as f:
        json.dump(report,f,indent=2)
        f.write("\n")
    print(json.dumps(report,indent=2))

def results(folder):
    print("Data e hora         Perfil            Rótulo          s   CPU%  RAM mín  App pico  Mem%   IO%  CPU espera%  High  Swap in/out MiB  Atraso máx.")
    for path in sorted(folder.glob("*.json")):
        r=json.loads(path.read_text())
        delays=r['avisos_libinput_ms']
        lag="n/d" if delays is None else (str(max(delays))+" ms" if delays else "sem aviso")
        print(f"{r['inicio'][:19]} {r['perfil']:<17} {r['rotulo']:<14} {r['segundos']:5g} {r['cpu_pct']:5.1f} {r['ram_disponivel_min_MiB']:6} {r['apps_pico_MiB']:9} {r['memoria_full_pct']:6.2f} {r['io_full_pct']:6.2f} {r['sessao_cpu_some_pct']:11.2f} {r['eventos_high']:5} {r['swap_entrada_MiB']:7.1f}/{r['swap_saida_MiB']:<7.1f}  {lag}")
