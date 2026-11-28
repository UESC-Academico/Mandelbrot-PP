"""Gera figuras (PNG/PGFPlots) e tabelas (PNG/LaTeX) a partir da planilha CUDA."""

import argparse
from datetime import datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # Permite exportar em máquinas sem interface gráfica.
import matplotlib.pyplot as plt
from openpyxl import load_workbook

from planilha_cuda import APROVADA, ESTADOS_APROVADOS, ORDEM_ESTRATEGIAS, normalizar_status


# Mesmo estilo serifado e mesma resolução de exportação das etapas anteriores.
plt.rcParams.update({
    "font.family": "serif",
    "font.serif": ["STIXGeneral", "CMU Serif", "Times New Roman", "DejaVu Serif"],
    "mathtext.fontset": "stix",
    "axes.edgecolor": "#333333",
    "axes.linewidth": 0.8,
    "grid.color": "#E0E0E0",
    "grid.linewidth": 0.6,
    "figure.dpi": 300,
})

GRUPOS = (
    ("blocos", "Blocos", "Caso padrão"),
    ("zoom", "Zoom", "Zoom dos cavalos-marinhos"),
    ("resolucao", "Resolução", "Resolução em GPU fixa"),
)
METRICAS = (
    ("tempo", "Tempos de execução", "Mediana (ms)", ("kernel", "h2d", "d2h", "total")),
    ("speedup", "Speedup", "Speedup (×)", ("speedup", "speedup_kernel")),
    ("eficiencia", "Eficiência por SM", "Eficiência / SM (%)", ("eficiencia_sm",)),
    ("fbc", "Balanceamento de carga", "FBC", ("fbc",)),
    ("simt", "Eficiência SIMT", "Eficiência SIMT (%)", ("simt",)),
    ("parcela_d2h", "Parcela da transferência PCIe", "PCIe / total (%)", ("parcela_d2h",)),
)
# Rótulo, cor e marcadores equivalentes para Matplotlib e PGFPlots.
ESTILOS = {
    "kernel": ("Kernel", "1F77B4", "o", "*"),
    "h2d": ("H2D", "9467BD", "D", "diamond*"),
    "d2h": ("D2H", "E87E16", "^", "triangle*"),
    "total": ("Total", "2C862C", "s", "square*"),
    "speedup": ("Speedup total", "1F77B4", "o", "*"),
    "speedup_kernel": ("Speedup kernel", "2C862C", "s", "square*"),
    "eficiencia_sm": ("Eficiência / SM", "6F4E9E", "D", "diamond*"),
    "fbc": ("FBC (clock64)", "B83B3B", "o", "*"),
    "simt": ("Eficiência SIMT", "1F77B4", "o", "*"),
    "parcela_d2h": ("PCIe / total", "E87E16", "^", "triangle*"),
    "dynamic": ("dynamic (8×8)", "B83B3B", "o", "*"),
    "warp_dyn": ("warp_dyn (256)", "6F4E9E", "s", "square*"),
    "padrao": ("Padrão (4096²)", "2B607D", "o", "*"),
    "zoom": ("Zoom (MAX_ITER=5000)", "477C66", "s", "square*"),
}


def numero(valor):
    return float(valor) if isinstance(valor, (int, float)) else None


def ler_tabela(aba, parar_vazio=False):
    linhas = aba.iter_rows(min_row=6, values_only=True)
    colunas = next(linhas, None)
    if not colunas or colunas[0] is None:
        return []
    resultado = []
    for valores in linhas:
        if valores[0] is None:
            if parar_vazio:
                break
            continue
        resultado.append(dict(zip(colunas, valores)))
    return resultado


def chave_ordenacao_bloco(bloco_txt):
    partes = str(bloco_txt).replace("x", "×").split("×")
    try:
        nums = [int(p) for p in partes]
    except ValueError:
        return (0, 0, 0)
    bx = nums[0]
    by = nums[1] if len(nums) > 1 else 1
    return (bx * by, bx, by)


def ler_resultados(arquivo):
    livro = load_workbook(arquivo, read_only=True, data_only=True)
    try:
        resumo = livro["Resumo"]
        contexto = str(resumo["A3"].value or "").casefold()
        demo = any(marca in contexto for marca in ("demonstra", "fict", "sintét"))

        sms = 0
        if "Ambiente" in livro.sheetnames:
            val_sms = livro["Ambiente"]["B7"].value
            if isinstance(val_sms, (int, float)):
                sms = int(val_sms)

        carga = {linha["ID"]: linha for linha in ler_tabela(livro["Grade e carga"])}
        casos = []
        for linha in ler_tabela(resumo):
            status = normalizar_status(linha["Corretude"])
            if status not in ESTADOS_APROVADOS:
                continue
            total = numero(linha.get("Total (ms)"))
            if total is None or total <= 0:
                raise ValueError(f'{linha["ID"]}: tempo total ausente ou inválido.')
            kernel = numero(linha.get("Kernel (ms)"))
            h2d = numero(linha.get("H2D (ms)"))
            d2h = numero(linha.get("D2H (ms)"))
            serial = numero(linha.get("Serial (ms)"))

            diag = carga.get(linha["ID"], {})
            minimo = numero(diag.get("Mín. (ciclos)"))
            maximo = numero(diag.get("Máx. (ciclos)"))
            if maximo and minimo is not None:
                fbc = (maximo - minimo) / maximo
            else:
                fbc = numero(diag.get("FBC (clock64)"))

            simt_raw = (numero(diag.get("Eficiência SIMT"))
                        if "Eficiência SIMT" in diag else numero(diag.get("Atividade SIMT est.")))
            sp_tot = (serial / total) if serial is not None else None
            sp_ker = (serial / kernel) if (serial is not None and kernel and kernel > 0) else None
            efic_sm = (100.0 * sp_tot / sms) if (sp_tot is not None and sms > 0) else None
            pcie_ms = (h2d or 0.0) + d2h if d2h is not None else None

            casos.append({
                "id": linha["ID"],
                "grupo": linha["Experimento"],
                "estrategia": linha.get("Estratégia") or "2d",
                "lado": int(linha["Lado (px)"]),
                "bloco": str(linha["Bloco (X×Y)"]),
                "status": status,
                "kernel": kernel,
                "h2d": h2d if (h2d is not None and h2d > 0) else None,
                "h2d_bruto": h2d,
                "d2h": d2h,
                "total": total,
                "serial": serial,
                "speedup": sp_tot,
                "speedup_kernel": sp_ker,
                "eficiencia_sm": efic_sm,
                "fbc": fbc,
                "simt": 100.0 * simt_raw if simt_raw is not None else None,
                "parcela_d2h": 100.0 * pcie_ms / total if pcie_ms is not None else None,
            })

        forte = []
        if "Escalabilidade Forte" in livro.sheetnames:
            for linha in ler_tabela(livro["Escalabilidade Forte"]):
                total = numero(linha.get("Total (ms)"))
                if total is None or total <= 0:
                    continue
                kernel = numero(linha.get("Kernel (ms)"))
                h2d = numero(linha.get("H2D (ms)"))
                d2h = numero(linha.get("D2H (ms)"))
                serial = numero(linha.get("Serial (ms)"))
                nb = int(linha["Blocos no Grid"])
                active_sms = int(linha["SMs Ativos"])
                sp_tot = (serial / total) if serial is not None else None
                sp_ker = (serial / kernel) if (serial is not None and kernel and kernel > 0) else None
                simt_raw = numero(linha.get("Eficiência SIMT"))
                forte.append({
                    "id": linha["ID"],
                    "estrategia": linha["Estratégia"],
                    "bloco": str(linha["Bloco"]),
                    "grid_blocks": nb,
                    "active_sms": active_sms,
                    "threads_total": int(linha["Threads Totais"]),
                    "total": total,
                    "kernel": kernel,
                    "h2d": h2d,
                    "d2h": d2h,
                    "serial": serial,
                    "speedup": sp_tot,
                    "speedup_kernel": sp_ker,
                    "eficiencia_ativo": (100.0 * sp_tot / active_sms) if (sp_tot and active_sms > 0) else None,
                    "eficiencia_sm": (100.0 * sp_tot / sms) if (sp_tot and sms > 0) else None,
                    "simt": 100.0 * simt_raw if simt_raw is not None else None,
                    "fbc": numero(linha.get("FBC (clock64)")),
                })

        comparacao = []
        if "Comparação" in livro.sheetnames:
            # Calcula melhores CUDA diretamente de `casos` como fallback para fórmulas ainda não avaliadas.
            melhores_cuda = {}
            for caso_chave, grp in (("normal", "Blocos"), ("zoom", "Zoom")):
                cand = [c for c in casos if c["grupo"] == grp]
                if cand:
                    mt = min(cand, key=lambda c: c["total"])
                    mk = min(cand, key=lambda c: c["kernel"])
                    melhores_cuda[caso_chave] = (mt, mk)

            for linha in ler_tabela(livro["Comparação"], parar_vazio=True):
                if "Caso" not in linha or "Paradigma" not in linha:
                    continue
                caso_txt = str(linha["Caso"])
                caso_chave = "zoom" if "zoom" in caso_txt.casefold() else "normal"
                parad = str(linha["Paradigma"])
                unid = int(linha.get("Unidades¹") or 1)
                ser_s = numero(linha.get("Serial (s)"))
                par_s = numero(linha.get("Paralelo (s)"))
                comm_s = numero(linha.get("Comm. / D2H (s)"))

                if (ser_s is None or par_s is None) and caso_chave in melhores_cuda:
                    mt, mk = melhores_cuda[caso_chave]
                    if parad == "Serial" and mt["serial"]:
                        ser_s = par_s = mt["serial"] / 1000.0
                        comm_s = 0.0
                    elif parad == "CUDA (total)" and mt["serial"]:
                        ser_s = mt["serial"] / 1000.0
                        par_s = mt["total"] / 1000.0
                        comm_s = ((mt["h2d_bruto"] or 0.0) + (mt["d2h"] or 0.0)) / 1000.0
                    elif parad == "CUDA (kernel)" and mk["serial"]:
                        ser_s = mk["serial"] / 1000.0
                        par_s = mk["kernel"] / 1000.0
                        comm_s = 0.0

                if par_s is None or par_s <= 0:
                    continue
                sp = (ser_s / par_s) if ser_s else None
                efic = (100.0 * sp / unid) if (sp and unid > 0) else None
                comparacao.append({
                    "caso": caso_chave,
                    "caso_label": caso_txt,
                    "paradigma": parad,
                    "ambiente": str(linha.get("Ambiente") or ""),
                    "configuracao": str(linha.get("Configuração") or ""),
                    "unidades": unid,
                    "serial": ser_s,
                    "tempo": par_s,
                    "comm": comm_s or 0.0,
                    "speedup": sp,
                    "eficiencia": efic,
                })

        return casos, forte, comparacao, demo
    finally:
        livro.close()


def latex(texto):
    especiais = {
        "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
        "{": r"\{", "}": r"\}", "\\": r"\textbackslash{}", "×": r"\ensuremath{\times}",
    }
    return "".join(especiais.get(c, c) for c in str(texto))


def exportar_grafico(caminho, titulo, eixo_x, eixo_y, rotulos, series, rotacionar_x=False):
    posicoes = list(range(len(rotulos)))
    fig, ax = plt.subplots(figsize=(7.0, 4.3), layout="constrained")
    legenda = len(series) > 1
    limite = (0, 1.05) if eixo_y == "FBC" else (0, 105) if "(%)" in eixo_y else (0, None)
    marcas = ",".join(map(str, posicoes))
    r_tex = ",".join("{" + latex(rotulo) + "}" for rotulo in rotulos)
    tex = [
        r"% Preâmbulo: \usepackage{pgfplots} e \pgfplotsset{compat=1.18}",
        r"\begin{tikzpicture}", r"\begin{axis}[",
        r"  width=0.95\linewidth, height=6.2cm, grid=major,",
        r"  major grid style={draw=gray!22}, unbounded coords=jump,",
        f"  title={{{latex(titulo)}}}, xlabel={{{latex(eixo_x)}}}, ylabel={{{latex(eixo_y)}}},",
        f"  xmin=-0.25, xmax={posicoes[-1] + 0.25}, ymin=0,",
        f"  xtick={{{marcas}}}, xticklabels={{{r_tex}}},",
        r"  legend style={at={(0.5,-0.22)}, anchor=north, legend columns=-1},",
    ]
    if rotacionar_x:
        tex.append(r"  x tick label style={rotate=20, anchor=east},")
    if limite[1] is not None:
        tex.append(f"  ymax={limite[1]},")
    tex.append("]")

    for chave, valores in series:
        nome, cor, marcador, marca_tex = ESTILOS[chave]
        ax.plot(posicoes, [float("nan") if v is None else v for v in valores],
                color=f"#{cor}", marker=marcador, linewidth=1.5, label=nome)
        cor_latex = "cuda" + chave.replace("_", "")
        tex.append(rf"\definecolor{{{cor_latex}}}{{HTML}}{{{cor}}}")
        pontos = " ".join(f"({x},{'nan' if v is None else format(v, '.12g')})"
                          for x, v in zip(posicoes, valores))
        tex.append(rf"\addplot[color={cor_latex}, mark={marca_tex}, line width=1pt] coordinates {{{pontos}}};")
        if legenda:
            tex.append(rf"\addlegendentry{{{latex(nome)}}}")
    tex.extend([r"\end{axis}", r"\end{tikzpicture}"])

    ax.set(xlabel=eixo_x, ylabel=eixo_y, ylim=limite, xlim=(-0.25, posicoes[-1] + 0.25))
    ax.set_xticks(posicoes, rotulos, rotation=18 if rotacionar_x else 0,
                  ha="right" if rotacionar_x else "center")
    ax.set_title(titulo, fontweight="bold", pad=10)
    ax.grid(axis="y")
    ax.set_axisbelow(True)
    if legenda:
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.18), ncols=min(len(series), 4))
    fig.savefig(caminho.with_suffix(".png"), dpi=300, bbox_inches="tight")
    plt.close(fig)
    caminho.with_suffix(".tex").write_text("\n".join(tex) + "\n", encoding="utf-8")


def exportar_barras(caminho, titulo, eixo_x, eixo_y, rotulos, series, rotacionar_x=False):
    posicoes = list(range(len(rotulos)))
    n_ser = len(series)
    largura = 0.72 / max(n_ser, 1)
    fig, ax = plt.subplots(figsize=(7.2, 4.3), layout="constrained")
    limite = (0, 1.05) if eixo_y == "FBC" else (0, 105) if "(%)" in eixo_y else (0, None)
    marcas = ",".join(map(str, posicoes))
    r_tex = ",".join("{" + latex(rotulo) + "}" for rotulo in rotulos)
    tex = [
        r"% Preâmbulo: \usepackage{pgfplots} e \pgfplotsset{compat=1.18}",
        r"\begin{tikzpicture}", r"\begin{axis}[",
        r"  ybar, bar width=10pt, width=0.95\linewidth, height=6.2cm, grid=major,",
        r"  major grid style={draw=gray!22}, enlarge x limits=0.14,",
        f"  title={{{latex(titulo)}}}, xlabel={{{latex(eixo_x)}}}, ylabel={{{latex(eixo_y)}}},",
        f"  ymin=0, xtick={{{marcas}}}, xticklabels={{{r_tex}}},",
        r"  legend style={at={(0.5,-0.22)}, anchor=north, legend columns=-1},",
    ]
    if rotacionar_x:
        tex.append(r"  x tick label style={rotate=18, anchor=east},")
    if limite[1] is not None:
        tex.append(f"  ymax={limite[1]},")
    tex.append("]")

    for idx, (chave, valores) in enumerate(series):
        nome, cor, _m, _mt = ESTILOS[chave]
        desloc = (idx - (n_ser - 1) / 2.0) * largura
        xs = [p + desloc for p in posicoes]
        ys = [0.0 if v is None else v for v in valores]
        ax.bar(xs, ys, width=largura * 0.92, color=f"#{cor}", label=nome)
        cor_latex = "cuda" + chave.replace("_", "")
        tex.append(rf"\definecolor{{{cor_latex}}}{{HTML}}{{{cor}}}")
        pontos = " ".join(f"({x},{format(y, '.12g')})" for x, y in zip(posicoes, ys))
        tex.append(rf"\addplot[fill={cor_latex}, draw=none] coordinates {{{pontos}}};")
        if n_ser > 1:
            tex.append(rf"\addlegendentry{{{latex(nome)}}}")
    tex.extend([r"\end{axis}", r"\end{tikzpicture}"])

    ax.set(xlabel=eixo_x, ylabel=eixo_y, ylim=limite)
    ax.set_xticks(posicoes, rotulos, rotation=15 if rotacionar_x else 0,
                  ha="right" if rotacionar_x else "center")
    ax.set_title(titulo, fontweight="bold", pad=10)
    ax.grid(axis="y")
    ax.set_axisbelow(True)
    if n_ser > 1:
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.18), ncols=min(n_ser, 4))
    fig.savefig(caminho.with_suffix(".png"), dpi=300, bbox_inches="tight")
    plt.close(fig)
    caminho.with_suffix(".tex").write_text("\n".join(tex) + "\n", encoding="utf-8")


def exportar_tabela_generica(caminho, titulo, cabecalhos, linhas, alinhamentos):
    tex = [
        "% " + titulo,
        r"% Preâmbulo: \usepackage{booktabs}",
        r"\begin{tabular}{" + "".join(alinhamentos) + "}",
        r"\toprule",
        " & ".join(latex(h) for h in cabecalhos) + r" \\",
        r"\midrule",
        *(" & ".join(latex(c) for c in linha) + r" \\" for linha in linhas),
        r"\bottomrule",
        r"\end{tabular}",
    ]
    caminho.with_suffix(".tex").write_text("\n".join(tex) + "\n", encoding="utf-8")

    larguras = [max(len(nome), *(len(linha[i]) for linha in linhas)) + 4
                for i, nome in enumerate(cabecalhos)]
    fig, ax = plt.subplots(
        figsize=(max(7.2, 1.08 * len(cabecalhos)), max(2.2, 0.75 + 0.30 * len(linhas))),
        layout="constrained",
    )
    ax.axis("off")
    ax.set_title(titulo, fontweight="bold", pad=7)
    tab = ax.table(cellText=linhas, colLabels=cabecalhos, cellLoc="center",
                   colWidths=[n / sum(larguras) for n in larguras], bbox=(0, 0, 1, 1))
    tab.auto_set_font_size(False)
    tab.set_fontsize(9.5)
    for (linha_i, _), celula in tab.get_celld().items():
        celula.set_edgecolor("#D5DEE5")
        celula.set_linewidth(0.5)
        if linha_i == 0:
            celula.set_facecolor("#20384B")
            celula.set_text_props(color="white", weight="bold")
        elif linha_i % 2:
            celula.set_facecolor("#F0F4F7")
    fig.savefig(caminho.with_suffix(".png"), dpi=300, bbox_inches="tight")
    plt.close(fig)


def fmt_num(valor, casas=3):
    return "—" if valor is None else f"{valor:.{casas}f}".replace(".", ",")


def exportar_tabela_grupo(caminho, titulo, dados, incluir_estrategia=False):
    colunas = [
        ("kernel", "Kernel (ms)", 3),
        ("h2d", "H2D (ms)", 3),
        ("d2h", "D2H (ms)", 3),
        ("total", "Total (ms)", 3),
        ("speedup", "Speedup", 2),
        ("speedup_kernel", "Sp. Kernel", 2),
        ("eficiencia_sm", "Efic./SM (%)", 1),
        ("fbc", "FBC", 4),
        ("simt", "SIMT (%)", 2),
    ]
    colunas = [(c, n, d) for c, n, d in colunas if any(caso[c] is not None for caso in dados)]
    if incluir_estrategia:
        cabecalhos = ["Estratégia", "Bloco", *(n for _, n, _ in colunas), "Corretude"]
        alinhs = ["l", "c"] + ["r"] * len(colunas) + ["l"]
        linhas = [
            [caso["estrategia"], caso["bloco"], *(fmt_num(caso[c], d) for c, _, d in colunas),
             "Exata" if caso["status"] == APROVADA else "Tolerância"]
            for caso in dados
        ]
    else:
        cabecalhos = ["Configuração", *(n for _, n, _ in colunas), "Corretude"]
        alinhs = ["l"] + ["r"] * len(colunas) + ["l"]
        linhas = [
            [caso["_rotulo"], *(fmt_num(caso[c], d) for c, _, d in colunas),
             "Exata" if caso["status"] == APROVADA else "Tolerância"]
            for caso in dados
        ]
    exportar_tabela_generica(caminho, titulo, cabecalhos, linhas, alinhs)


def gerar_relatorio(casos, forte, comparacao, demo, pasta):
    figuras, tabelas = pasta / "Graphs", pasta / "Tables"
    figuras.mkdir(parents=True)
    tabelas.mkdir()
    sufixo_demo = " (demonstração)" if demo else ""

    for prefixo, grupo, titulo in GRUPOS:
        dados = [dict(c) for c in casos if c["grupo"] == grupo]
        if not dados:
            continue
        titulo_full = titulo + sufixo_demo
        estrats = {c["estrategia"] for c in dados}
        multi_estrat = grupo in ("Blocos", "Zoom") and len(estrats) > 1

        if grupo == "Resolução":
            medidos = {c["lado"] for c in dados}
            for ref_id in ("B-2d-8x8", "B-32x8", "B-8x8"):
                base = next((dict(c) for c in casos if c["id"] == ref_id and c["lado"] not in medidos), None)
                if base:
                    dados.append(base)
                    break
            dados.sort(key=lambda c: c["lado"])
            for c in dados:
                c["_rotulo"] = f'{c["lado"]}×{c["lado"]}'
            dados_curva = dados
            rotulos = [c["_rotulo"] for c in dados_curva]
            eixo_x = "Resolução (pixels)"
        else:
            ordem_e = {e: i for i, e in enumerate(ORDEM_ESTRATEGIAS)}
            dados.sort(key=lambda c: (ordem_e.get(c["estrategia"], 99), chave_ordenacao_bloco(c["bloco"])))
            for c in dados:
                c["_rotulo"] = c["bloco"]
            dados_curva = [c for c in dados if c["estrategia"] == "2d"] if multi_estrat else dados
            rotulos = [c["bloco"] for c in dados_curva]
            eixo_x = "Bloco CUDA (X×Y)"

        for nome, metrica, eixo_y, chaves in METRICAS:
            series = [(k, [c[k] for c in dados_curva]) for k in chaves if any(c[k] is not None for c in dados_curva)]
            if series:
                sub = " (2D)" if multi_estrat else ""
                exportar_grafico(figuras / f"fig_{prefixo}_{nome}", f"{titulo_full}{sub} · {metrica}",
                                 eixo_x, eixo_y, rotulos, series)

        if multi_estrat:
            melhores = []
            for s in ORDEM_ESTRATEGIAS:
                cand = [c for c in dados if c["estrategia"] == s]
                if cand:
                    melhores.append(min(cand, key=lambda c: c["kernel"]))
            rot_m = [f'{c["estrategia"]} ({c["bloco"]})' for c in melhores]
            exportar_barras(
                figuras / f"fig_{prefixo}_estrategias_tempo",
                f"{titulo_full} · Melhor tempo por estratégia",
                "Estratégia (melhor bloco)", "Mediana (ms)", rot_m,
                [("kernel", [c["kernel"] for c in melhores]),
                 ("d2h", [c["d2h"] for c in melhores]),
                 ("total", [c["total"] for c in melhores])],
                rotacionar_x=True,
            )
            if any(c["fbc"] is not None for c in melhores):
                exportar_barras(
                    figuras / f"fig_{prefixo}_estrategias_fbc",
                    f"{titulo_full} · Balanceamento (FBC) por estratégia",
                    "Estratégia (melhor bloco)", "FBC", rot_m,
                    [("fbc", [c["fbc"] for c in melhores])],
                    rotacionar_x=True,
                )
            if any(c["simt"] is not None for c in melhores):
                exportar_barras(
                    figuras / f"fig_{prefixo}_estrategias_simt",
                    f"{titulo_full} · Eficiência SIMT por estratégia",
                    "Estratégia (melhor bloco)", "Eficiência SIMT (%)", rot_m,
                    [("simt", [c["simt"] for c in melhores])],
                    rotacionar_x=True,
                )

        exportar_tabela_grupo(tabelas / f"tabela_{prefixo}", titulo_full, dados, incluir_estrategia=multi_estrat)

    # Escalabilidade Forte
    if forte:
        por_strat = {}
        for c in forte:
            por_strat.setdefault(c["estrategia"], {})[c["grid_blocks"]] = c
        estrat_f = [s for s in ("dynamic", "warp_dyn") if s in por_strat] or sorted(por_strat)
        grids = sorted({nb for d in por_strat.values() for nb in d})
        rot_g = [str(g) for g in grids]
        for nome, metrica, eixo_y, campo in (
            ("tempo", "Tempo total", "Mediana (ms)", "total"),
            ("speedup", "Speedup total", "Speedup (×)", "speedup"),
            ("eficiencia", "Eficiência por SM ativo", "Eficiência (%)", "eficiencia_ativo"),
            ("fbc", "Balanceamento de carga", "FBC", "fbc"),
        ):
            series = [
                (s, [por_strat[s][g][campo] if g in por_strat[s] else None for g in grids])
                for s in estrat_f
                if any(g in por_strat[s] and por_strat[s][g][campo] is not None for g in grids)
            ]
            if series:
                exportar_grafico(
                    figuras / f"fig_forte_{nome}",
                    f"Escalabilidade Forte{sufixo_demo} · {metrica}",
                    "Blocos persistentes no grid", eixo_y, rot_g, series,
                )
        linhas_f = [
            [c["estrategia"], c["bloco"], str(c["grid_blocks"]), str(c["active_sms"]),
             fmt_num(c["total"], 3), fmt_num(c["kernel"], 3), fmt_num(c["speedup"], 2),
             fmt_num(c["eficiencia_ativo"], 1), fmt_num(c["fbc"], 4), fmt_num(c["simt"], 2)]
            for c in sorted(forte, key=lambda x: (x["estrategia"], x["grid_blocks"]))
        ]
        exportar_tabela_generica(
            tabelas / "tabela_forte", f"Escalabilidade Forte em GPU{sufixo_demo}",
            ["Estratégia", "Bloco", "Blocos", "SMs", "Total (ms)", "Kernel (ms)",
             "Speedup", "Efic./SM (%)", "FBC", "SIMT (%)"],
            linhas_f, ["l", "c", "r", "r", "r", "r", "r", "r", "r", "r"],
        )

    # Comparação de Paradigmas
    if comparacao:
        parads_ord = ["Serial", "OpenMP", "MPI", "CUDA (total)", "CUDA (kernel)"]
        por_caso = {"normal": {}, "zoom": {}}
        for c in comparacao:
            por_caso[c["caso"]][c["paradigma"]] = c
        parads = [p for p in parads_ord if p in por_caso["normal"] or p in por_caso["zoom"]]
        if parads:
            for nome, metrica, eixo_y, campo in (
                ("speedup", "Speedup por paradigma", "Speedup (×)", "speedup"),
                ("tempo", "Tempo de execução por paradigma", "Tempo (s)", "tempo"),
            ):
                series = []
                for chave_c, estilo_c in (("normal", "padrao"), ("zoom", "zoom")):
                    vals = [por_caso[chave_c][p][campo] if p in por_caso[chave_c] else None for p in parads]
                    if any(v is not None for v in vals):
                        series.append((estilo_c, vals))
                if series:
                    exportar_barras(
                        figuras / f"fig_comparacao_{nome}",
                        f"Comparação de Paradigmas{sufixo_demo} · {metrica}",
                        "Paradigma", eixo_y, parads, series, rotacionar_x=True,
                    )
        linhas_c = [
            ["Padrão" if c["caso"] == "normal" else "Zoom", c["paradigma"], c["configuracao"],
             str(c["unidades"]), fmt_num(c["tempo"], 4), fmt_num(c["comm"], 4),
             fmt_num(c["speedup"], 2), fmt_num(c["eficiencia"], 1)]
            for c in comparacao
        ]
        exportar_tabela_generica(
            tabelas / "tabela_comparacao", f"Comparação entre Paradigmas{sufixo_demo}",
            ["Caso", "Paradigma", "Configuração", "Unid.", "Tempo (s)", "Comm./D2H (s)", "Speedup", "Efic. (%)"],
            linhas_c, ["l", "l", "l", "r", "r", "r", "r", "r"],
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("planilha", type=Path, help="arquivo Resultados_Mandelbrot_CUDA.xlsx")
    parser.add_argument("--saida", type=Path, help="pasta nova para Graphs e Tables")
    args = parser.parse_args()
    try:
        casos, forte, comparacao, demo = ler_resultados(args.planilha)
        if not any(c["grupo"] in ("Blocos", "Zoom", "Resolução") for c in casos) and not forte:
            raise ValueError("A planilha não tem configurações CUDA aprovadas para exportar.")
        pasta = args.saida or args.planilha.resolve().parent / "Relatorio_CUDA"
        if pasta.exists():
            data = datetime.now().strftime("%Y-%m-%d_%H%M%S_%f")
            pasta = pasta.with_name(f"{pasta.name}_{data}")
        gerar_relatorio(casos, forte, comparacao, demo, pasta)
    except (KeyError, OSError, TypeError, ValueError) as exc:
        parser.exit(1, f"Erro ao gerar o relatório CUDA: {exc}\n")
    print(f"Gráficos (PNG/PGFPlots) e tabelas (PNG/LaTeX): {pasta}")


if __name__ == "__main__":
    main()
