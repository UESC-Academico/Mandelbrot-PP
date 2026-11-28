"""Compila, executa e registra os experimentos de CUDA no computador com GPU."""

import argparse
import csv
from dataclasses import asdict, dataclass
from datetime import datetime
import json
import math
import os
from pathlib import Path
import platform
import shlex
import shutil
import subprocess
import sys

from planilha_cuda import APROVADA, APROVADA_TOLERANCIA, ESTADOS_APROVADOS, preencher_planilha


RAIZ = Path(__file__).resolve().parents[1]
REPETICOES = 5
NORMAL = "normal"
ZOOM = "desbalanceamento"

CONFIGS_OFICIAIS = [
    ("2d", 8, 8), ("2d", 16, 8), ("2d", 16, 16), ("2d", 32, 8),
    ("2d", 8, 32), ("2d", 32, 16), ("2d", 32, 32),
    ("2d_const", 8, 8), ("2d_const", 16, 16), ("2d_const", 32, 8), ("2d_const", 32, 32),
    ("1d", 64, 1), ("1d", 128, 1), ("1d", 256, 1), ("1d", 512, 1), ("1d", 1024, 1),
    ("dynamic", 8, 8), ("dynamic", 16, 16), ("dynamic", 32, 8), ("dynamic", 32, 32),
    ("warp_dyn", 64, 1), ("warp_dyn", 128, 1), ("warp_dyn", 256, 1), ("warp_dyn", 512, 1), ("warp_dyn", 1024, 1),
]
CONFIGS_RAPIDAS = [
    ("2d", 8, 8), ("2d", 16, 16), ("2d", 32, 8), ("2d", 32, 32),
    ("2d_const", 16, 16),
    ("1d", 256, 1),
    ("dynamic", 8, 8), ("dynamic", 16, 16),
    ("warp_dyn", 64, 1), ("warp_dyn", 256, 1),
]
VALIDACAO = {
    0: (APROVADA, ""),
    2: ("Reprovada", "Fora da tolerância da seção 5.5."),
    3: (APROVADA_TOLERANCIA, "Dentro da tolerância numérica. Justifique a divergência no relatório."),
}


@dataclass(frozen=True)
class Caso:
    id: str
    grupo: str
    estrategia: str
    n: int
    modo: str
    bx: int
    by: int
    blocos_grid: int = 0
    salvar_imagem: bool = False


def bloco_rotulo(bx, by):
    return f"{bx}x{by}" if by > 1 else str(bx)


def blocos_escalabilidade_forte(sms, rapido=False):
    if rapido:
        return sorted({1, min(2, sms), max(1, sms), max(2, 2 * sms)})
    valores = []
    p = 1
    while p < sms:
        valores.append(p)
        p *= 2
    valores.extend([sms, 2 * sms, 4 * sms])
    return sorted(set(v for v in valores if v >= 1))


def planejar(rapido, selecao="todos", sms=20):
    n = 259 if rapido else 4096
    configs = CONFIGS_RAPIDAS if rapido else CONFIGS_OFICIAIS
    casos = []
    for opcao, prefixo, grupo, modo in [
        ("padrao", "B", "Blocos", NORMAL),
        ("zoom", "Z", "Zoom", ZOOM),
    ]:
        if selecao in ("todos", opcao):
            for strat, bx, by in configs:
                rot = bloco_rotulo(bx, by)
                casos.append(Caso(
                    f"{prefixo}-{strat}-{rot}", grupo, strat, n, modo, bx, by,
                    salvar_imagem=(strat == "2d" and (bx, by) == (16, 16)),
                ))

    if selecao in ("todos", "forte"):
        for strat, bx, by in [("dynamic", 8, 8), ("warp_dyn", 256, 1)]:
            for nb in blocos_escalabilidade_forte(sms, rapido=rapido):
                casos.append(Caso(f"F-{strat}-{nb}", "Escalabilidade Forte", strat, n, NORMAL, bx, by, blocos_grid=nb))

    if selecao in ("todos", "resolucao"):
        lados = [n, 2 * n] if rapido else [1024, 2048, 4096, 8192, 16384]
        casos.extend(Caso(f"R-{lado}", "Resolução", "2d", lado, NORMAL, 8, 8) for lado in lados)
    return casos


def comando(args, codigos=(0,), **opcoes):
    retorno = subprocess.run(args, cwd=RAIZ, capture_output=True, text=True,
                             encoding="utf-8", errors="replace", **opcoes)
    if retorno.returncode not in codigos:
        detalhe = retorno.stderr.strip() or retorno.stdout.strip()
        raise RuntimeError(f"Falhou: {shlex.join(map(str, args))}\n{detalhe}")
    return retorno.stdout


def consulta(args):
    try:
        return comando(args, timeout=15).strip() or "Indisponível"
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        return "Indisponível"


def informacoes_host():
    if os.name == "nt":
        import winreg

        chave = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, chave) as registro:
                cpu = winreg.QueryValueEx(registro, "ProcessorNameString")[0].strip()
        except OSError:
            cpu = platform.processor() or "Indisponível"
        ram = consulta(["powershell", "-NoProfile", "-Command",
                        "(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory"])
        ram = int(ram) if ram.isdigit() else ram
    else:
        cpu = platform.processor() or platform.machine()
        info = Path("/proc/cpuinfo")
        if info.is_file():
            for linha in info.read_text().splitlines():
                if linha.startswith("model name"):
                    cpu = linha.split(":", 1)[1].strip()
                    break
        try:
            ram = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
        except (OSError, ValueError):
            ram = "Indisponível"
    return {"CPU": cpu, "RAM host (bytes)": ram, "Sistema operacional": platform.platform(),
            "Python": platform.python_version(), "Threads lógicas do host": os.cpu_count() or "Indisponível"}


def carregar_csv_opcional(caminho):
    if not caminho.is_file():
        return []
    with caminho.open("r", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def carregar_comparacao_cpu():
    omp_dir = RAIZ / "Results" / "OpenMP" / "CSV"
    mpi_dir = RAIZ / "Results" / "MPI" / "CSV"
    return {
        "openmp_padrao": carregar_csv_opcional(omp_dir / "resumo_schedule_chunk.csv"),
        "openmp_zoom": carregar_csv_opcional(omp_dir / "resumo_desbalanceamento.csv"),
        "openmp_forte": carregar_csv_opcional(omp_dir / "resumo_escalabilidade_forte.csv"),
        "mpi_padrao": carregar_csv_opcional(mpi_dir / "resumo_estrategia_chunk.csv"),
        "mpi_zoom": carregar_csv_opcional(mpi_dir / "resumo_desbalanceamento.csv"),
        "mpi_forte": carregar_csv_opcional(mpi_dir / "resumo_escalabilidade_forte.csv"),
    }


def extrair(stdout, serial=False):
    resultado = {"medicoes": []}
    for linha in stdout.splitlines():
        tipo, *campos = linha.split(",")
        if tipo == "medicao":
            repeticao, *tempos = campos
            tempos = [float(t) if t else None for t in tempos]
            if len(tempos) != (1 if serial else 4) or any(
                    (t is None and i != 2) or (t is not None and (not math.isfinite(t) or t < 0))
                    for i, t in enumerate(tempos)
            ) or tempos[0] <= 0:
                raise ValueError(f"Medição inválida: {linha}")
            resultado["medicoes"].append([int(repeticao), *tempos])
        elif tipo in {"grade", "corretude"}:
            resultado[tipo] = list(map(int, campos))
        elif tipo == "alocacao":
            resultado[tipo] = float(campos[0])
        elif tipo == "carga":
            if len(campos) == 5:
                c_min, c_avg, c_max, atividade, fbc_iter = campos
                resultado[tipo] = [int(c_min), float(c_avg), int(c_max), float(atividade), float(fbc_iter)]
            else:
                minimo, maximo, atividade = campos
                resultado[tipo] = [int(minimo), None, int(maximo), float(atividade), None]
        elif tipo == "disco":
            resultado[tipo] = float(campos[0])
    if [m[0] for m in resultado["medicoes"]] != list(range(1, REPETICOES + 1)):
        raise ValueError(f"Esperadas {REPETICOES} medições válidas e numeradas.")
    if not serial:
        if not {"grade", "corretude"} <= resultado.keys() or len(resultado["corretude"]) != 4:
            raise ValueError("O executável não retornou a grade e a validação completas.")
        estado, _ = VALIDACAO[resultado["corretude"][-1]]
        if estado in ESTADOS_APROVADOS and "carga" not in resultado:
            raise ValueError("O diagnóstico de carga está ausente na configuração aprovada.")
    return resultado


def salvar_dados(pasta, dados):
    arquivo = pasta / "dados_cuda.json"
    temp = arquivo.with_suffix(".tmp")
    temp.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(arquivo)
    with (pasta / "medicoes_cuda.csv").open("w", newline="", encoding="utf-8-sig") as saida:
        csv_saida = csv.writer(saida)
        csv_saida.writerow(["id", "grupo", "estrategia", "modo", "largura_px", "repeticao",
                            "total_ms", "kernel_ms", "h2d_ms", "d2h_ms", "validacao"])
        for caso in [*dados["seriais"], *dados["casos"]]:
            for medicao in caso.get("medicoes", []):
                tempos = medicao if len(medicao) == 5 else [*medicao, None, None, None]
                csv_saida.writerow([caso["id"], caso["grupo"], caso.get("estrategia", "serial"),
                                    caso["modo"], caso["n"], *tempos,
                                    caso.get("status", "Referência serial")])


def executar(args, pasta, dados):
    nvcc = shutil.which("nvcc")
    if not nvcc:
        raise RuntimeError("nvcc não encontrado. Confira o CUDA Toolkit e o PATH.")
    exe = pasta / ("mandelbrot_cuda.exe" if os.name == "nt" else "mandelbrot_cuda")
    flags = ["-O3", "-std=c++17", "--fmad=false", f"-arch={args.arch}",
             f"-Xcompiler={'/fp:strict' if os.name == 'nt' else '-ffp-contract=off'}"]
    compilar = [
        nvcc, *flags,
        "CUDA/mandelbrot_cuda.cu", "CUDA/strategies.cu", "CUDA/io.cu", "CUDA/utils.cu",
        "Common/mandelbrot.c", "-o", str(exe),
    ]
    dados["ambiente"].update(informacoes_host())
    dados["ambiente"]["nvcc / CUDA Toolkit"] = consulta([nvcc, "--version"]).replace("\n", " · ")
    dados["ambiente"]["Flags de compilação"] = " ".join(flags)
    if args.max_lado:
        dados["ambiente"]["Limite de resolução (px)"] = args.max_lado
    dados["ambiente"]["Commit de referência"] = consulta(["git", "rev-parse", "--short", "HEAD"])
    dados["ambiente"]["Driver NVIDIA (nvidia-smi)"] = consulta(
        ["nvidia-smi", "--query-gpu=index,name,driver_version,memory.total", "--format=csv,noheader"]
    ).replace("\n", " · ")
    print("Compilando a versão CUDA e a referência serial...", flush=True)
    comando(compilar)
    gpu = dict(linha.split("\t", 1) for linha in comando([exe, "info"]).splitlines() if "\t" in linha)
    for chave in ("SMs", "Warp", "VRAM total (bytes)", "VRAM livre (bytes)", "Max threads/bloco",
                  "Max threads/bloco kernel", "Max threads/SM",
                  "Max threads/bloco (2d)", "Max threads/bloco (2d_const)",
                  "Max threads/bloco (1d)", "Max threads/bloco (dynamic)",
                  "Max threads/bloco (warp_dyn)"):
        if chave in gpu:
            gpu[chave] = int(gpu[chave])
    dados["ambiente"].update(gpu)
    if not args.rapido:
        dados["comparacao_cpu"] = carregar_comparacao_cpu()

    casos = planejar(args.rapido, args.caso, sms=gpu["SMs"])
    dados["casos"] = [dict(asdict(caso), status="Pendente", observacao="") for caso in casos]
    salvar_dados(pasta, dados)

    entradas = dict.fromkeys((caso.n, caso.modo) for caso in casos)
    for n, modo in entradas:
        indices = [i for i, caso in enumerate(casos) if (caso.n, caso.modo) == (n, modo)]
        if args.max_lado and n > args.max_lado:
            for i in indices:
                dados["casos"][i].update(status="Fora do limite", observacao="Excede o limite de resolução escolhido.")
            salvar_dados(pasta, dados)
            continue
        if n * n * 4 + 64 * 1024**2 > gpu["VRAM livre (bytes)"]:
            if n <= casos[0].n:
                raise RuntimeError(f"VRAM livre insuficiente para o tamanho base {n}×{n}.")
            for i in indices:
                dados["casos"][i].update(status="Sem VRAM", observacao="Matriz + reserva de 64 MiB excedem a VRAM livre.")
            print(f"{n}×{n}: pulado por falta de VRAM livre.", flush=True)
            salvar_dados(pasta, dados)
            continue
        id_serial = f"S-{modo}-{n}"
        referencia = pasta / "referencia_temporaria.bin"
        try:
            print(f"Serial {n}×{n} | {modo} | aquecimento + {REPETICOES} medições", flush=True)
            saida = comando([exe, "serial", str(n), modo, str(REPETICOES), referencia])
            dados["seriais"].append(dict(extrair(saida, serial=True), id=id_serial, n=n,
                                         modo=modo, grupo="Serial"))
            salvar_dados(pasta, dados)
            for i in indices:
                caso, linha = casos[i], dados["casos"][i]
                linha["serial_id"] = id_serial
                limite_bloco = gpu.get(f"Max threads/bloco ({caso.estrategia})", gpu["Max threads/bloco kernel"])
                if caso.bx * caso.by > limite_bloco:
                    linha.update(status="Bloco indisponível", observacao="Excede o limite deste kernel na GPU.")
                    salvar_dados(pasta, dados)
                    continue
                print(f"CUDA {caso.id} | {caso.estrategia} | {n}×{n} | aquecimento + {REPETICOES} medições", flush=True)
                cmd = [
                    exe, "gpu", str(n), modo, str(caso.bx), str(caso.by), str(REPETICOES), referencia,
                    "--estrategia", caso.estrategia,
                ]
                if caso.blocos_grid > 0:
                    cmd += ["--blocos-grid", str(caso.blocos_grid)]
                if caso.salvar_imagem:
                    cmd += [pasta / f"{caso.id}.bin", pasta / f"{caso.id}.ppm"]
                linha.update(extrair(comando(cmd, codigos=(0, 2))))
                diferentes, maxima, pixels, estado = linha["corretude"]
                if pixels != n * n or not 0 <= diferentes <= pixels:
                    raise ValueError(f"Dados de corretude inconsistentes em {caso.id}.")
                linha["corretude"] = [diferentes, maxima, pixels]
                linha["status"], linha["observacao"] = VALIDACAO[estado]
                print(f"  {linha['status']}", flush=True)
                salvar_dados(pasta, dados)
        finally:
            referencia.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rapido", action="store_true", help="teste de integração em 259×259")
    parser.add_argument("--caso", choices=("todos", "padrao", "zoom", "forte", "resolucao"), default="todos",
                        help="executa a bateria completa ou somente o experimento indicado")
    parser.add_argument("--arch", default="native", help="alvo do nvcc, por exemplo sm_75 ou sm_86")
    parser.add_argument("--saida", type=Path, help="pasta nova para os resultados")
    parser.add_argument("--max-lado", type=int, choices=(4096, 8192, 16384),
                        help="limite de resolução da bateria oficial")
    args = parser.parse_args()
    agora = datetime.now().astimezone()
    nome = agora.strftime("%Y-%m-%d_%H%M%S_%f")
    pasta = (args.saida or (RAIZ / "Results" / "CUDA" / nome)).resolve()
    dados = {"perfil": "Rápido" if args.rapido else "Oficial", "selecao": args.caso,
             "inicio": agora.isoformat(timespec="seconds"),
             "repeticoes": REPETICOES, "situacao": "Em execução", "ambiente": {}, "seriais": [], "casos": []}
    pasta.mkdir(parents=True, exist_ok=False)
    erro = None
    try:
        executar(args, pasta, dados)
        if any(c["status"] == "Reprovada" for c in dados["casos"]):
            dados["situacao"] = "Concluído com configurações reprovadas"
            erro = "Confira as configurações reprovadas na planilha."
        elif not any(c["status"] in ESTADOS_APROVADOS for c in dados["casos"]):
            dados["situacao"] = "Nenhuma configuração aprovada"
            erro = "Nenhuma configuração aprovada. Confira os limites e a coluna Corretude."
        elif any(c["status"] == APROVADA_TOLERANCIA for c in dados["casos"]):
            dados["situacao"] = "Concluído com aprovações por tolerância"
        else:
            dados["situacao"] = "Concluído"
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        erro = str(exc)
        dados["situacao"] = "Interrompido"
        dados["erro"] = erro
    except KeyboardInterrupt:
        erro = "Benchmark interrompido pelo usuário."
        dados["situacao"] = "Interrompido"
        dados["erro"] = erro
    finally:
        salvar_dados(pasta, dados)
        preencher_planilha(dados, pasta / "Resultados_Mandelbrot_CUDA.xlsx")
        print(f"Resultados em {pasta}", flush=True)
    if erro:
        print(erro, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
