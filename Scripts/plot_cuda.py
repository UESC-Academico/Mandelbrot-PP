"""Gera figuras e tabelas do relatório CUDA a partir da planilha de resultados."""

import argparse
from datetime import datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # Permite exportar em máquinas sem interface gráfica.
import matplotlib.pyplot as plt
from openpyxl import load_workbook

from planilha_cuda import APROVADA, ESTADOS_APROVADOS, normalizar_status


# Mesmo estilo serifado e mesma resolução de exportação da etapa MPI.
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
    ("speedup", "Speedup", "Speedup (×)", ("speedup",)),
    ("fbc", "Balanceamento de carga", "FBC", ("fbc",)),
    ("simt", "Atividade SIMT estimada", "Atividade estimada (%)", ("simt",)),
    ("parcela_d2h", "Parcela da transferência", "D2H / total (%)", ("parcela_d2h",)),
)
# Rótulo, cor e marcadores equivalentes para Matplotlib e PGFPlots.
ESTILOS = {
    "kernel": ("Kernel", "1F77B4", "o", "*"),
    "h2d": ("H2D", "9467BD", "D", "diamond*"),
    "d2h": ("D2H", "E87E16", "^", "triangle*"),
    "total": ("Total", "2C862C", "s", "square*"),
    "speedup": ("Speedup", "1F77B4", "o", "*"),
    "fbc": ("FBC", "1F77B4", "o", "*"),
    "simt": ("Atividade SIMT estimada", "1F77B4", "o", "*"),
    "parcela_d2h": ("D2H / total", "E87E16", "^", "triangle*"),
}


def ler_tabela(aba):
    linhas = aba.iter_rows(min_row=6, values_only=True)
    colunas = next(linhas, None)
    if not colunas or colunas[0] != "ID":
        raise ValueError(f'A aba "{aba.title}" não tem o cabeçalho esperado na linha 6.')
    return [dict(zip(colunas, valores)) for valores in linhas if valores[0] is not None]


def ler_resultados(arquivo):
    livro = load_workbook(arquivo, read_only=True, data_only=True)
    try:
        resumo = livro["Resumo"]
        contexto = str(resumo["A3"].value or "").casefold()
        demo = any(marca in contexto for marca in ("demonstra", "fict", "sintét"))
        carga = {linha["ID"]: linha for linha in ler_tabela(livro["Grade e carga"])}
        casos = []
        for linha in ler_tabela(resumo):
            status = normalizar_status(linha["Corretude"])
            if status not in ESTADOS_APROVADOS:
                continue
            total = linha["Total (ms)"]
            if not isinstance(total, (int, float)) or total <= 0:
                raise ValueError(f'{linha["ID"]}: tempo total ausente ou inválido.')
            serial, d2h = linha["Serial (ms)"], linha["D2H (ms)"]
            diagnostico = carga.get(linha["ID"], {})
            minimo, maximo = diagnostico.get("Mín. (ciclos)"), diagnostico.get("Máx. (ciclos)")
            simt = diagnostico.get("Atividade SIMT est.")
            # O Excel pode ainda não ter recalculado as fórmulas do arquivo exportado.
            casos.append({
                "id": linha["ID"], "grupo": linha["Experimento"], "lado": linha["Lado (px)"],
                "bloco": linha["Bloco (X×Y)"], "status": status, "kernel": linha["Kernel (ms)"],
                "h2d": linha["H2D (ms)"] or None, "d2h": d2h, "total": total,
                "speedup": serial / total if serial is not None else None,
                "fbc": (maximo - minimo) / maximo if maximo and minimo is not None else None,
                "simt": 100 * simt if simt is not None else None,
                "parcela_d2h": 100 * d2h / total if d2h is not None else None,
            })
        return casos, demo
    finally:
        livro.close()


def latex(texto):
    especiais = {
        "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
        "{": r"\{", "}": r"\}", "\\": r"\textbackslash{}", "×": r"\ensuremath{\times}",
    }
    return "".join(especiais.get(c, c) for c in str(texto))


def exportar_grafico(caminho, titulo, eixo_x, eixo_y, rotulos, series):
    posicoes = list(range(len(rotulos)))
    fig, ax = plt.subplots(figsize=(6.8, 4.2), layout="constrained")
    legenda = len(series) > 1
    limite = (0, 1) if eixo_y == "FBC" else (0, 100) if "(%)" in eixo_y else (0, None)
    marcas = ",".join(map(str, posicoes))
    r_tex = ",".join("{" + latex(rotulo) + "}" for rotulo in rotulos)
    tex = [
        r"% Preâmbulo: \usepackage{pgfplots} e \pgfplotsset{compat=1.18}",
        r"\begin{tikzpicture}", r"\begin{axis}[",
        r"  width=0.95\linewidth, height=6cm, grid=major,",
        r"  major grid style={draw=gray!22}, unbounded coords=jump,",
        f"  title={{{latex(titulo)}}}, xlabel={{{latex(eixo_x)}}}, ylabel={{{latex(eixo_y)}}},",
        f"  xmin=-0.25, xmax={posicoes[-1] + 0.25}, ymin=0,",
        f"  xtick={{{marcas}}}, xticklabels={{{r_tex}}},",
        r"  legend style={at={(0.5,-0.19)}, anchor=north, legend columns=-1},",
    ]
    if limite[1] is not None:
        tex.append(f"  ymax={limite[1]},")
    tex.append("]")

    for chave, valores in series:
        nome, cor, marcador, marca_tex = ESTILOS[chave]
        ax.plot(posicoes, [float("nan") if v is None else v for v in valores],
                color=f"#{cor}", marker=marcador, linewidth=1.4, label=nome)
        cor_latex = "cuda" + chave.replace("_", "")
        tex.append(rf"\definecolor{{{cor_latex}}}{{HTML}}{{{cor}}}")
        pontos = " ".join(f"({x},{'nan' if v is None else format(v, '.12g')})"
                          for x, v in zip(posicoes, valores))
        tex.append(rf"\addplot[color={cor_latex}, mark={marca_tex}, line width=1pt] coordinates {{{pontos}}};")
        if legenda:
            tex.append(rf"\addlegendentry{{{latex(nome)}}}")
    tex.extend([r"\end{axis}", r"\end{tikzpicture}"])

    ax.set(xlabel=eixo_x, ylabel=eixo_y, ylim=limite, xlim=(-0.25, posicoes[-1] + 0.25))
    ax.set_xticks(posicoes, rotulos)
    ax.set_title(titulo, fontweight="bold", pad=10)
    ax.grid(axis="y")
    ax.set_axisbelow(True)
    if legenda:
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.16), ncols=len(series))
    fig.savefig(caminho.with_suffix(".png"), dpi=300, bbox_inches="tight")
    plt.close(fig)
    caminho.with_suffix(".tex").write_text("\n".join(tex) + "\n", encoding="utf-8")


def exportar_tabela(caminho, titulo, rotulos, dados):
    colunas = [
        ("kernel", "Kernel (ms)"), ("h2d", "H2D (ms)"), ("d2h", "D2H (ms)"),
        ("total", "Total (ms)"), ("speedup", "Speedup"), ("fbc", "FBC"),
        ("simt", "SIMT est. (%)"),
    ]
    colunas = [(chave, nome) for chave, nome in colunas if any(c[chave] is not None for c in dados)]
    cabecalhos = ["Configuração", *(nome for _, nome in colunas), "Corretude"]
    linhas = [
        [rotulo, *("—" if caso[chave] is None else f'{caso[chave]:.3f}'.replace(".", ",")
                   for chave, _ in colunas), "Exata" if caso["status"] == APROVADA else "Tolerância"]
        for rotulo, caso in zip(rotulos, dados)
    ]
    tex = [
        "% " + titulo,
        r"% Preâmbulo: \usepackage{booktabs}",
        r"\begin{tabular}{" + "l" + "r" * len(colunas) + "l}",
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
    fig, ax = plt.subplots(figsize=(max(7.0, 1.16 * len(cabecalhos)), 0.7 + 0.32 * len(linhas)),
                           layout="constrained")
    ax.axis("off")
    ax.set_title(titulo, fontweight="bold", pad=7)
    tabela = ax.table(cellText=linhas, colLabels=cabecalhos, cellLoc="center",
                      colWidths=[n / sum(larguras) for n in larguras], bbox=(0, 0, 1, 1))
    tabela.auto_set_font_size(False)
    tabela.set_fontsize(10)
    for (linha, _), celula in tabela.get_celld().items():
        celula.set_edgecolor("#D5DEE5")
        celula.set_linewidth(0.5)
        if linha == 0:
            celula.set_facecolor("#20384B")
            celula.set_text_props(color="white", weight="bold")
        elif linha % 2:
            celula.set_facecolor("#F0F4F7")
    fig.savefig(caminho.with_suffix(".png"), dpi=300, bbox_inches="tight")
    plt.close(fig)


def gerar_relatorio(casos, demo, pasta):
    figuras, tabelas = pasta / "Graphs", pasta / "Tables"
    figuras.mkdir(parents=True)
    tabelas.mkdir()
    for prefixo, grupo, titulo in GRUPOS:
        dados = [c for c in casos if c["grupo"] == grupo]
        if not dados:
            continue
        if grupo == "Resolução":
            medidos = {c["lado"] for c in dados}
            dados.extend(c for c in casos if c["id"] == "B-32x8" and c["lado"] not in medidos)
            dados.sort(key=lambda c: c["lado"])
            rotulos = [f'{c["lado"]}×{c["lado"]}' for c in dados]
            eixo_x = "Resolução (pixels)"
        else:
            dados.sort(key=lambda c: tuple(map(int, c["bloco"].split("×"))))
            rotulos = [c["bloco"] for c in dados]
            eixo_x = "Bloco CUDA (X×Y)"
        if demo:
            titulo += " (demonstração)"
        for nome, metrica, eixo_y, chaves in METRICAS:
            series = [(k, [c[k] for c in dados]) for k in chaves if any(c[k] is not None for c in dados)]
            if series:
                exportar_grafico(figuras / f"fig_{prefixo}_{nome}", f"{titulo} · {metrica}",
                                 eixo_x, eixo_y, rotulos, series)
        exportar_tabela(tabelas / f"tabela_{prefixo}", titulo, rotulos, dados)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("planilha", type=Path, help="arquivo Resultados_Mandelbrot_CUDA.xlsx")
    parser.add_argument("--saida", type=Path, help="pasta nova para Graphs e Tables")
    args = parser.parse_args()
    try:
        casos, demo = ler_resultados(args.planilha)
        if not any(c["grupo"] in ("Blocos", "Zoom", "Resolução") for c in casos):
            raise ValueError("A planilha não tem configurações CUDA aprovadas para exportar.")
        pasta = args.saida or args.planilha.resolve().parent / "Relatorio_CUDA"
        if pasta.exists():
            data = datetime.now().strftime("%Y-%m-%d_%H%M%S_%f")
            pasta = pasta.with_name(f"{pasta.name}_{data}")
        gerar_relatorio(casos, demo, pasta)
    except (KeyError, OSError, TypeError, ValueError) as exc:
        parser.exit(1, f"Erro ao gerar o relatório CUDA: {exc}\n")
    print(f"Gráficos (PNG/PGFPlots) e tabelas (PNG/LaTeX): {pasta}")


if __name__ == "__main__":
    main()
