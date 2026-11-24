"""Preenche o modelo Excel com os dados do benchmark CUDA."""

import argparse
import json
from pathlib import Path
from statistics import median

from openpyxl import load_workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.chart.data_source import AxDataSource, NumData, NumVal, StrData, StrRef, StrVal
from openpyxl.chart.series import SeriesLabel
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.workbook.properties import CalcProperties


MODELO = Path(__file__).resolve().parents[1] / "CUDA" / "Modelo_Resultados_CUDA.xlsx"
FORMATO_MS = "#,##0.000"
GRUPOS = ("Blocos", "Zoom", "Resolução")
APROVADA = "Aprovada (exata)"
APROVADA_TOLERANCIA = "Aprovada (tolerância)"
ESTADOS_APROVADOS = (APROVADA, APROVADA_TOLERANCIA)


def normalizar_status(status):
    # Mantém a leitura dos arquivos gerados antes da mudança de classificação.
    return {"Exata": APROVADA, "Requer justificativa": APROVADA_TOLERANCIA}.get(status, status)


def linha(ws, numero, valores):
    for coluna, valor in enumerate(valores, 1):
        ws.cell(numero, coluna).value = valor


def tabela(ws, linhas, colunas, formats=None):
    ultima = max(7, 6 + len(linhas))
    # O modelo deixa linhas preparadas para toda a bateria oficial.
    for r in range(7, max(ws.max_row, ultima) + 1):
        for c in range(1, colunas + 1):
            ws.cell(r, c).value = None
    for r, dados in enumerate(linhas, 7):
        linha(ws, r, dados)
        for coluna, formato in (formats or {}).items():
            ws.cell(r, coluna).number_format = formato
    ws.auto_filter.ref = f"A6:{get_column_letter(colunas)}{ultima}"


def medianas(medicoes):
    return [median(coluna) if None not in coluna else None for coluna in zip(*(m[1:] for m in medicoes))]


def pintar_status(ws, coluna, quantidade):
    if not quantidade:
        return
    for rotulo, cor, fundo in [("Reprovada", "9C2732", "FCE8EB"),
                              (APROVADA_TOLERANCIA, "23536D", "E5F1F8"),
                              ("Sem VRAM", "7F4C07", "FFF0CC"),
                              ("Bloco indisponível", "7F4C07", "FFF0CC")]:
        ws.conditional_formatting.add(
            f"{coluna}7:{coluna}{6 + quantidade}",
            FormulaRule(formula=[f'${coluna}7="{rotulo}"'], font=Font(color=cor, bold=True),
                        fill=PatternFill("solid", fgColor=fundo)),
        )


def buscar_resumo(caso_id, coluna, ultima, aba="Resumo!"):
    return f'INDEX({aba}${coluna}$7:${coluna}${ultima},MATCH("{caso_id}",{aba}$A$7:$A${ultima},0))'


def graficos(ws, grupos, ultima):
    # Cada gráfico tem vinte linhas reservadas. Os dados ficam à direita.
    for i, grupo in enumerate(GRUPOS):
        casos = [c for c in grupos[grupo] if c["status"] in ESTADOS_APROVADOS and c.get("medicoes")]
        topo = 5 + i * 21
        if not casos:
            ws.cell(topo + 1, 1).value = "Aguardando medições de casos aprovados."
            continue
        ws.cell(topo + 1, 1).value = None
        for col, label in enumerate(("Configuração", "Kernel", "D2H", "Total"), 12):
            ws.cell(topo, col).value = label
        rotulos = []
        for r, c in enumerate(casos, topo + 1):
            rotulo = f'{c["n"]} px' if grupo == "Resolução" else f'{c["bx"]}×{c["by"]}'
            rotulos.append(rotulo)
            ws.cell(r, 12).value = rotulo
            for col, origem in enumerate("FHE", 13):
                celula = ws.cell(r, col)
                celula.value = f"={buscar_resumo(c['id'], origem, ultima)}"
                celula.number_format = FORMATO_MS
        chart = BarChart()
        chart.type = "col"
        chart.grouping = "clustered"
        chart.overlap = 0
        chart.y_axis.title = "Mediana (ms)"
        chart.legend.position = "b"
        chart.width, chart.height = 23, 8.5
        chart.add_data(Reference(ws, min_col=13, max_col=15, min_row=topo,
                                 max_row=topo + len(casos)), titles_from_data=True)
        categorias = Reference(ws, min_col=12, min_row=topo + 1, max_row=topo + len(casos))
        rotulos_cache = StrData(ptCount=len(casos), pt=[StrVal(idx=i, v=v) for i, v in enumerate(rotulos)])
        tempos = [medianas(c["medicoes"]) for c in casos]
        legendas = [("Kernel", "2B607D", 1), ("D2H", "CB852F", 3), ("Total", "477C66", 0)]
        for serie, (nome, cor, metrica) in zip(chart.series, legendas):
            serie.tx = SeriesLabel(v=nome)
            serie.cat = AxDataSource(strRef=StrRef(f=str(categorias), strCache=rotulos_cache))
            serie.val.numRef.numCache = NumData(
                formatCode=FORMATO_MS, ptCount=len(casos),
                pt=[NumVal(idx=i, v=m[metrica]) for i, m in enumerate(tempos)],
            )
            serie.graphicalProperties.solidFill = cor
            serie.graphicalProperties.line.noFill = True
        ws.add_chart(chart, f"A{topo + 2}")


def preencher_planilha(dados, destino):
    wb = load_workbook(MODELO)
    wb.calculation = CalcProperties(calcMode="auto", fullCalcOnLoad=True)
    resumo, validacao, carga, medicoes = (wb[n] for n in ("Resumo", "Validação", "Grade e carga", "Medições"))
    comparacao, ambiente, painel = (wb[n] for n in ("Comparação", "Ambiente", "Gráficos"))
    casos = [dict(c, status=normalizar_status(c["status"])) for c in dados["casos"]]
    grupos = {g: [c for c in casos if c["grupo"] == g] for g in GRUPOS}
    legados = [c for c in casos if c["grupo"] in {"Forte", "Fraca"}]
    ordenados = [c for grupo in GRUPOS for c in grupos[grupo]] + legados
    seriais = {s["id"]: medianas(s["medicoes"])[0] for s in dados["seriais"]}
    resumo_linhas = {c["id"]: r for r, c in enumerate(ordenados, 7)}
    ultima = 6 + len(ordenados)
    sms = dados["ambiente"].get("SMs", 0)
    max_threads_sm = dados["ambiente"].get("Max threads/SM", 0)
    resumo["A3"] = f'{dados["perfil"]} · {dados["situacao"]} · 5 repetições por configuração'
    if legados:
        resumo["A3"].value += " · Forte/Fraca são registros legados de grade 1D em GPU fixa"
        carga["A3"].value = "Forte e Fraca legados usam grade 1D limitada. As dimensões registradas são as dos ladrilhos."

    linhas_resumo, linhas_validacao, linhas_carga, linhas_medicoes = [], [], [], []
    for s in [*dados["seriais"], *ordenados]:
        for medicao in s.get("medicoes", []):
            tempos = medicao if len(medicao) == 5 else [*medicao, None, None, None]
            linhas_medicoes.append([s["id"], s["grupo"], s["modo"], s["n"], *tempos,
                                     s.get("status", "Referência serial")])

    for c in ordenados:
        r = resumo_linhas[c["id"]]
        total, kernel, h2d, d2h = medianas(c["medicoes"]) if c.get("medicoes") else (None,) * 4
        tempo_serial = seriais.get(c.get("serial_id"))
        criterios = ",".join(f'L{r}="{estado}"' for estado in ESTADOS_APROVADOS)
        linhas_resumo.append([
            c["id"], c["grupo"], c["n"], f'{c["bx"]}×{c["by"]}', total, kernel, h2d, d2h,
            f'=IF(E{r}>0,H{r}/E{r},"")' if total is not None else None,
            f'=IF(AND(E{r}>0,M{r}>0,OR({criterios})),M{r}/E{r},"")' if total is not None else None,
            f'=IF(ISNUMBER(J{r}),J{r}/Ambiente!$B$7,"")' if sms and total is not None else None,
            c["status"], tempo_serial,
        ])
        diferentes, maxima, pixels = c.get("corretude", [None, None, None])
        linhas_validacao.append([
            c["id"], c["grupo"], c["n"], 5000 if c["modo"] == "desbalanceamento" else 1000,
            pixels, diferentes, f"=F{r}/E{r}" if pixels else None, maxima, c["status"],
            c.get("disco"), f'{c["id"]}.bin + .ppm' if "disco" in c else None, c["observacao"],
        ])
        gx, gy, grade, residentes, regs, compartilhada = c.get("grade", [None] * 6)
        ciclos_min, ciclos_max, atividade = c.get("carga", [None, None, -1])
        linhas_carga.append([
            c["id"], c["grupo"], f"{gx}×{gy}" if gx is not None else None,
            grade, c["bx"] * c["by"], residentes, regs, compartilhada,
            (residentes * c["bx"] * c["by"] / max_threads_sm) if residentes and max_threads_sm else None,
            ciclos_min, ciclos_max, f"=(K{r}-J{r})/K{r}" if ciclos_max else None,
            atividade if atividade >= 0 else None,
        ])

    dec = {5: FORMATO_MS, 6: FORMATO_MS, 7: FORMATO_MS, 8: FORMATO_MS}
    tabela(resumo, linhas_resumo, 13, {3: "#,##0", **dec, 9: "0.0%", 10: '0.00"x"',
                                      11: "0.0%", 13: FORMATO_MS})
    tabela(validacao, linhas_validacao, 12, {3: "#,##0", 4: "#,##0", 5: "#,##0",
                                            6: "#,##0", 7: "0.000000%", 10: FORMATO_MS})
    tabela(carga, linhas_carga, 13, {4: "#,##0", 8: "#,##0", 9: "0.0%", 10: "#,##0",
                                    11: "#,##0", 12: "0.000000", 13: "0.0%"})
    tabela(medicoes, linhas_medicoes, 10, {4: "#,##0", **{col: FORMATO_MS for col in range(6, 10)}})
    pintar_status(resumo, "L", len(ordenados))
    pintar_status(validacao, "I", len(ordenados))

    aprovados = [c for c in grupos["Blocos"] if c["status"] in ESTADOS_APROVADOS and c.get("medicoes")]
    if aprovados:
        melhor_total = min(aprovados, key=lambda c: medianas(c["medicoes"])[0])
        melhor_kernel = min(aprovados, key=lambda c: medianas(c["medicoes"])[1])
        total_id, kernel_id = melhor_total["id"], melhor_kernel["id"]
        resumo["C4"] = f"={buscar_resumo(total_id, 'D', ultima, '')}"
        resumo["D4"] = f"={buscar_resumo(total_id, 'E', ultima, '')}"
        resumo["H4"] = f"={buscar_resumo(kernel_id, 'D', ultima, '')}"
        resumo["I4"] = f"={buscar_resumo(kernel_id, 'F', ultima, '')}"
        resumo["D4"].number_format = resumo["I4"].number_format = '0.000" ms"'
        if dados["perfil"] == "Oficial":
            linha(comparacao, 9, ["CUDA", "Execução atual", "=Resumo!C4", sms,
                                  f"={buscar_resumo(total_id, 'M', ultima)}/1000", "=Resumo!D4/1000",
                                  f"={buscar_resumo(total_id, 'J', ultima)}",
                                  f"={buscar_resumo(total_id, 'K', ultima)}", "Bateria atual • SMs como denominador"])

    ambiente["B7"] = sms or None
    ambiente["B8"] = dados["perfil"]
    ambiente["B9"] = dados["inicio"]
    ambiente["B10"] = dados["situacao"]
    ambiente["B11"] = dados.get("erro", "").splitlines()[0] if dados.get("erro") else None
    if "Limite de resolução (px)" in dados["ambiente"]:
        ambiente["A31"] = "Limite de resolução (px)"
    for r in range(12, 32):
        nome = ambiente.cell(r, 1).value
        ambiente.cell(r, 2).value = dados["ambiente"].get(nome)
    for c in ("B16", "B17", "B22", "B23", "B31"):
        ambiente[c].number_format = "#,##0"

    if grupos["Resolução"]:
        base = [c for c in grupos["Blocos"] if c["id"] == "B-32x8"]
        grupos["Resolução"] = base + grupos["Resolução"]
    graficos(painel, grupos, ultima)

    temporario = destino.with_suffix(".tmp.xlsx")
    wb.save(temporario)
    temporario.replace(destino)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dados", type=Path, help="dados_cuda.json")
    args = parser.parse_args()
    with args.dados.open(encoding="utf-8") as entrada:
        preencher_planilha(json.load(entrada), args.dados.with_name("Resultados_Mandelbrot_CUDA.xlsx"))
