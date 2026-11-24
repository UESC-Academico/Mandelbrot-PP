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
BLOCOS = [(8, 8), (16, 16), (32, 8), (32, 32)]
VALIDACAO = {
    0: (APROVADA, ""),
    2: ("Reprovada", "Fora da tolerância da seção 5.5."),
    3: (APROVADA_TOLERANCIA, "Dentro da tolerância numérica. Justifique a divergência no relatório."),
}


@dataclass(frozen=True)
class Caso:
    id: str
    grupo: str
    n: int
    modo: str
    bx: int
    by: int
    salvar_imagem: bool = False


def planejar(rapido, selecao="todos"):
    n = 259 if rapido else 4096
    casos = [
        Caso(f"{prefixo}-{bx}x{by}", grupo, n, modo, bx, by,
             salvar_imagem=(bx, by) == (16, 16))
        for opcao, prefixo, grupo, modo in [
            ("padrao", "B", "Blocos", NORMAL), ("zoom", "Z", "Zoom", ZOOM)
        ]
        if selecao in ("todos", opcao)
        for bx, by in BLOCOS
    ]
    if selecao in ("todos", "resolucao"):
        lados = [2 * n] if rapido else [2 * n, 4 * n]
        # Na bateria completa, B-32x8 já fornece o ponto base de resolução.
        if selecao == "resolucao":
            lados.insert(0, n)
        casos.extend(Caso(f"R-{lado}", "Resolução", lado, NORMAL, 32, 8) for lado in lados)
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
        elif tipo == "carga":
            minimo, maximo, atividade = campos
            resultado[tipo] = [int(minimo), int(maximo), float(atividade)]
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
    # O JSON guarda também as observações, os parâmetros e as causas de casos pendentes.
    arquivo = pasta / "dados_cuda.json"
    temp = arquivo.with_suffix(".tmp")
    temp.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(arquivo)
    with (pasta / "medicoes_cuda.csv").open("w", newline="", encoding="utf-8-sig") as saida:
        csv_saida = csv.writer(saida)
        csv_saida.writerow(["id", "grupo", "modo", "largura_px", "repeticao", "total_ms",
                            "kernel_ms", "h2d_ms", "d2h_ms", "validacao"])
        for caso in [*dados["seriais"], *dados["casos"]]:
            for medicao in caso.get("medicoes", []):
                tempos = medicao if len(medicao) == 5 else [*medicao, None, None, None]
                csv_saida.writerow([caso["id"], caso["grupo"], caso["modo"], caso["n"], *tempos,
                                    caso.get("status", "Referência serial")])


def executar(args, pasta, dados):
    nvcc = shutil.which("nvcc")
    if not nvcc:
        raise RuntimeError("nvcc não encontrado. Confira o CUDA Toolkit e o PATH.")
    exe = pasta / ("mandelbrot_cuda.exe" if os.name == "nt" else "mandelbrot_cuda")
    flags = ["-O3", "-std=c++17", "--fmad=false", f"-arch={args.arch}",
             f"-Xcompiler={'/fp:strict' if os.name == 'nt' else '-ffp-contract=off'}"]
    compilar = [nvcc, *flags, "CUDA/mandelbrot_cuda.cu", "Common/mandelbrot.c", "-o", str(exe)]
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
                  "Max threads/bloco kernel", "Max threads/SM"):
        gpu[chave] = int(gpu[chave])
    dados["ambiente"].update(gpu)
    casos = planejar(args.rapido, args.caso)
    dados["casos"] = [dict(asdict(caso), status="Pendente", observacao="") for caso in casos]
    salvar_dados(pasta, dados)

    # Processar um tamanho/região por vez limita o espaço de disco necessário para a referência.
    entradas = dict.fromkeys((caso.n, caso.modo) for caso in casos)
    for n, modo in entradas:
        indices = [i for i, caso in enumerate(casos) if (caso.n, caso.modo) == (n, modo)]
        if args.max_lado and n > args.max_lado:
            for i in indices:
                dados["casos"][i].update(status="Fora do limite", observacao="Excede o limite de resolução escolhido.")
            salvar_dados(pasta, dados)
            continue
        # A matriz usa 4 bytes/pixel e o diagnóstico requer até 8 bytes/bloco.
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
                if caso.bx * caso.by > gpu["Max threads/bloco kernel"]:
                    linha.update(status="Bloco indisponível", observacao="Excede o limite deste kernel na GPU.")
                    salvar_dados(pasta, dados)
                    continue
                print(f"CUDA {caso.id} | {n}×{n} | aquecimento + {REPETICOES} medições", flush=True)
                cmd = [exe, "gpu", str(n), modo, str(caso.bx), str(caso.by), str(REPETICOES), referencia]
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
    parser.add_argument("--caso", choices=("todos", "padrao", "zoom", "resolucao"), default="todos",
                        help="executa a bateria completa ou somente o experimento indicado")
    parser.add_argument("--arch", default="native", help="alvo do nvcc, por exemplo sm_75")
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
