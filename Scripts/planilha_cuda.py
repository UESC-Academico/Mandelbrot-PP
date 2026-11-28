"""Gera a planilha Excel estilizada e o modelo com os dados do benchmark CUDA."""

import argparse
import csv
import json
from pathlib import Path
from statistics import median

from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.chart.data_source import AxDataSource, NumData, NumVal, StrData, StrRef, StrVal
from openpyxl.chart.series import SeriesLabel
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.workbook.properties import CalcProperties


MODELO = Path(__file__).resolve().parents[1] / "CUDA" / "Modelo_Resultados_CUDA.xlsx"
GRUPOS_RESUMO = ("Blocos", "Zoom", "Resolução")
ORDEM_ESTRATEGIAS = ("2d", "2d_const", "1d", "dynamic", "warp_dyn")
APROVADA = "Aprovada (exata)"
APROVADA_TOLERANCIA = "Aprovada (tolerância)"
ESTADOS_APROVADOS = (APROVADA, APROVADA_TOLERANCIA)

# Paleta visual da planilha CUDA
NAVY = "20384B"
TEXT_DARK = "25394A"
TEXT_MUTED = "526677"
ZEBRA = "F0F4F7"
KPI_BG = "E8EFF5"
BORDER_COLOR = "D5DEE5"
WHITE = "FFFFFF"

F_TITLE = Font(name="Arial", size=16, bold=True, color=NAVY)
F_SUB = Font(name="Arial", size=10, bold=False, color=TEXT_MUTED)
F_SEC = Font(name="Arial", size=12, bold=True, color=NAVY)
F_HDR = Font(name="Arial", size=10, bold=True, color=WHITE)
F_CELL = Font(name="Arial", size=10, bold=False, color=TEXT_DARK)
F_KPI_LBL = Font(name="Arial", size=10, bold=True, color=TEXT_MUTED)
F_KPI_VAL = Font(name="Arial", size=10, bold=True, color=NAVY)

FILL_HDR = PatternFill("solid", fgColor=NAVY)
FILL_ZEBRA = PatternFill("solid", fgColor=ZEBRA)
FILL_KPI = PatternFill("solid", fgColor=KPI_BG)

THIN_SIDE = Side(style="thin", color=BORDER_COLOR)
NAVY_BOT = Side(style="medium", color=NAVY)
BORDER_CELL = Border(left=THIN_SIDE, right=THIN_SIDE, top=THIN_SIDE, bottom=THIN_SIDE)
BORDER_HDR = Border(left=THIN_SIDE, right=THIN_SIDE, top=THIN_SIDE, bottom=NAVY_BOT)
BORDER_KPI = Border(left=THIN_SIDE, right=THIN_SIDE, top=THIN_SIDE, bottom=THIN_SIDE)

AL_LEFT = Alignment(horizontal="left", vertical="center", wrap_text=False)
AL_LEFT_W = Alignment(horizontal="left", vertical="center", wrap_text=True)
AL_CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
AL_RIGHT = Alignment(horizontal="right", vertical="center", wrap_text=False)

FORMATO_MS = "#,##0.000"
FORMATO_SEC = "#,##0.000000"
FORMATO_INT = "#,##0"
FORMATO_PCT1 = "0.0%"
FORMATO_PCT2 = "0.00%"
FORMATO_PCT6 = "0.000000%"
FORMATO_SP = '0.00"x"'
FORMATO_FBC = "0.000000"


def normalizar_status(status):
    # Mantém compatibilidade com arquivos gerados em versões anteriores.
    mapa = {
        "Exata": APROVADA,
        "APROVADA_EXATA": APROVADA,
        "Requer justificativa": APROVADA_TOLERANCIA,
        "APROVADA_TOLERANCIA": APROVADA_TOLERANCIA,
        "REPROVADA": "Reprovada",
    }
    return mapa.get(status, status)


def formatar_bloco(bx, by):
    return f"{bx}×{by}" if by > 1 else str(bx)


def medianas(medicoes):
    if not medicoes:
        return [None, None, None, None]
    return [median(col) if None not in col else None for col in zip(*(m[1:] for m in medicoes))]


def inicializar_aba(ws, titulo, subtitulo, congelar="A7", cor_aba=None):
    ws.views.sheetView[0].showGridLines = False
    if congelar:
        ws.freeze_panes = congelar
    if cor_aba:
        ws.sheet_properties.tabColor = cor_aba
    ws.row_dimensions[1].height = 10
    ws.row_dimensions[2].height = 31
    ws.row_dimensions[3].height = 24
    ws["A2"] = titulo
    ws["A2"].font = F_TITLE
    ws["A2"].alignment = AL_LEFT
    ws["A3"] = subtitulo
    ws["A3"].font = F_SUB
    ws["A3"].alignment = AL_LEFT


def escrever_tabela(ws, linha_cabecalho, cabecalhos, linhas, alinhamentos=None,
                    formatos=None, autofiltro=True, altura_linha=20):
    ws.row_dimensions[linha_cabecalho].height = 34
    for c_idx, texto in enumerate(cabecalhos, 1):
        celula = ws.cell(linha_cabecalho, c_idx, texto)
        celula.font = F_HDR
        celula.fill = FILL_HDR
        celula.border = BORDER_HDR
        celula.alignment = AL_CENTER

    for offset, valores in enumerate(linhas, 1):
        r = linha_cabecalho + offset
        ws.row_dimensions[r].height = altura_linha
        zebra = (offset % 2 == 1)
        for c_idx, valor in enumerate(valores, 1):
            celula = ws.cell(r, c_idx, valor)
            celula.font = F_CELL
            if zebra:
                celula.fill = FILL_ZEBRA
            celula.border = BORDER_CELL
            alinh = alinhamentos[c_idx - 1] if alinhamentos else "l"
            if alinh == "c":
                celula.alignment = AL_CENTER
            elif alinh == "r":
                celula.alignment = AL_RIGHT
            elif alinh == "w":
                celula.alignment = AL_LEFT_W
            else:
                celula.alignment = AL_LEFT
            if formatos and c_idx in formatos:
                celula.number_format = formatos[c_idx]

    ultima = linha_cabecalho + max(len(linhas), 1)
    if autofiltro and linhas:
        ws.auto_filter.ref = f"A{linha_cabecalho}:{get_column_letter(len(cabecalhos))}{ultima}"
    return ultima


def ajustar_larguras(ws, larguras):
    for idx, largura in enumerate(larguras, 1):
        ws.column_dimensions[get_column_letter(idx)].width = largura


def pintar_status(ws, coluna, primeira, ultima):
    if ultima < primeira:
        return
    intervalo = f"{coluna}{primeira}:{coluna}{ultima}"
    regras = [
        (APROVADA, "1E6B47", "E6F4EC"),
        (APROVADA_TOLERANCIA, "23536D", "E5F1F8"),
        ("Reprovada", "9C2732", "FCE8EB"),
        ("Sem VRAM", "7F4C07", "FFF0CC"),
        ("Bloco indisponível", "7F4C07", "FFF0CC"),
        ("Fora do limite", "7F4C07", "FFF0CC"),
    ]
    for rotulo, cor, fundo in regras:
        ws.conditional_formatting.add(
            intervalo,
            FormulaRule(
                formula=[f'${coluna}{primeira}="{rotulo}"'],
                font=Font(name="Arial", size=10, bold=True, color=cor),
                fill=PatternFill("solid", fgColor=fundo),
            ),
        )


def buscar_aba(caso_id, coluna, ultima, aba="Resumo!"):
    return f'INDEX({aba}${coluna}$7:${coluna}${ultima},MATCH("{caso_id}",{aba}$A$7:$A${ultima},0))'


def extrair_grade(caso):
    grade = caso.get("grade") or []
    if len(grade) == 7:
        return grade
    if len(grade) == 6:
        gx, gy, total_tiles, residentes, regs, compartilhada = grade
        return [gx, gy, total_tiles, total_tiles, residentes, regs, compartilhada]
    return [None] * 7


def extrair_carga(caso):
    carga = caso.get("carga") or []
    if len(carga) == 5:
        c_min, c_avg, c_max, atividade, fbc_iter = carga
        return c_min, c_avg, c_max, atividade, fbc_iter
    if len(carga) == 3:
        c_min, c_max, atividade = carga
        return c_min, None, c_max, atividade, None
    return None, None, None, None, None


def preencher_kpis(ws_resumo, grupos, ultima):
    aprov_b = [c for c in grupos["Blocos"] if c["status"] in ESTADOS_APROVADOS and c.get("medicoes")]
    aprov_z = [c for c in grupos["Zoom"] if c["status"] in ESTADOS_APROVADOS and c.get("medicoes")]

    melhor_nt = min(aprov_b, key=lambda c: medianas(c["medicoes"])[0]) if aprov_b else None
    melhor_nk = min(aprov_b, key=lambda c: medianas(c["medicoes"])[1]) if aprov_b else None
    melhor_zt = min(aprov_z, key=lambda c: medianas(c["medicoes"])[0]) if aprov_z else None

    def expr_cfg(caso):
        if not caso:
            return "—"
        return (
            f'={buscar_aba(caso["id"], "C", ultima, "")}&" · "&'
            f'{buscar_aba(caso["id"], "E", ultima, "")}'
        )

    def expr_val(caso, col):
        return f'={buscar_aba(caso["id"], col, ultima, "")}' if caso else None

    kpis = [
        ("A4:B4", "A4", "Menor total • padrão", "C4", expr_cfg(melhor_nt), "D4", expr_val(melhor_nt, "F")),
        ("F4:G4", "F4", "Menor kernel • padrão", "H4", expr_cfg(melhor_nk), "I4", expr_val(melhor_nk, "G")),
        ("K4:L4", "K4", "Melhor total • zoom", "M4", expr_cfg(melhor_zt), "N4", expr_val(melhor_zt, "F")),
    ]
    for merge_rng, lbl_c, lbl_t, cfg_c, cfg_f, val_c, val_f in kpis:
        ws_resumo.merge_cells(merge_rng)
        ws_resumo[lbl_c] = lbl_t
        ws_resumo[lbl_c].font = F_KPI_LBL
        ws_resumo[lbl_c].alignment = AL_LEFT
        ws_resumo[cfg_c] = cfg_f
        ws_resumo[cfg_c].font = F_KPI_VAL
        ws_resumo[cfg_c].alignment = AL_CENTER
        ws_resumo[val_c] = val_f
        ws_resumo[val_c].font = F_KPI_VAL
        ws_resumo[val_c].alignment = AL_RIGHT
        ws_resumo[val_c].number_format = '0.000" ms"'
        col_ini, col_fim = merge_rng.split(":")
        for col_let in (col_ini[0], col_fim[0], cfg_c[0], val_c[0]):
            cel = ws_resumo[f"{col_let}4"]
            cel.fill = FILL_KPI
            cel.border = BORDER_KPI

    return melhor_nt, melhor_nk, melhor_zt


def preencher_comparacao(ws_cmp, dados, melhor_nt, melhor_nk, melhor_zt, ultima_resumo, sms):
    amb = dados.get("ambiente", {})
    gpu_nome = amb.get("GPU", "GPU CUDA")
    cpu_nome = amb.get("CPU", "CPU Host")
    threads_host = amb.get("Threads lógicas do host", 12)
    if not isinstance(threads_host, int):
        threads_host = 12
    gpu_lbl = f"{gpu_nome} ({sms} SMs)" if sms else gpu_nome
    cpu_lbl = f"{cpu_nome} ({threads_host} th)"

    cmp_cpu = dados.get("comparacao_cpu") or {}
    seriais = {s["id"]: medianas(s["medicoes"])[0] for s in dados.get("seriais", []) if s.get("medicoes")}

    def melhor_csv(linhas, chave_tempo="tempo"):
        validas = [r for r in (linhas or []) if r.get(chave_tempo)]
        return min(validas, key=lambda r: float(r[chave_tempo])) if validas else None

    linhas_cmp = []
    mapa_linhas = {}  # (caso_chave, paradigma) -> (excel_row, speedup_cache)

    def adicionar_bloco_caso(caso_chave, caso_lbl, best_tot, best_ker, omp_rows, mpi_rows):
        if not best_tot:
            return
        ser_ms = seriais.get(best_tot.get("serial_id"))
        ser_s = ser_ms / 1000.0 if ser_ms else None
        tid = best_tot["id"]
        kid = best_ker["id"] if best_ker else tid
        med_t = medianas(best_tot["medicoes"])
        med_k = medianas(best_ker["medicoes"]) if best_ker else med_t

        def push(parad, ambiente_lbl, cfg, unid, ser_ref, par_val, comm_val, par_num, ser_num=None):
            er = 7 + len(linhas_cmp)
            linhas_cmp.append([
                caso_lbl, parad, ambiente_lbl, cfg, unid, ser_ref, par_val, comm_val,
                f'=IF(AND(F{er}>0,G{er}>0),F{er}/G{er},"")',
                f'=IF(AND(ISNUMBER(I{er}),E{er}>0),I{er}/E{er},"")',
            ])
            base_ser = ser_num if ser_num is not None else ser_s
            sp_cache = (base_ser / par_num) if (base_ser and par_num and par_num > 0) else None
            mapa_linhas[(caso_chave, parad)] = (er, sp_cache)

        if ser_s:
            push("Serial", cpu_lbl, "Sequencial (C)", 1,
                 f'={buscar_aba(tid, "O", ultima_resumo)}/1000',
                 f'={buscar_aba(tid, "O", ultima_resumo)}/1000',
                 0.0, ser_s)

        omp_best = melhor_csv(omp_rows)
        if omp_best:
            t_omp = float(omp_best["tempo"])
            t_ser_omp = float(omp_best.get("tempo_serial") or ser_s or t_omp)
            th_omp = int(omp_best.get("threads") or threads_host)
            cfg_omp = f'{omp_best.get("schedule", "dynamic")}, {omp_best.get("chunk", "1")}'
            push("OpenMP", cpu_lbl, cfg_omp, th_omp, t_ser_omp, t_omp, 0.0, t_omp, ser_num=t_ser_omp)

        mpi_best = melhor_csv(mpi_rows)
        if mpi_best:
            t_mpi = float(mpi_best["tempo"])
            t_ser_mpi = float(mpi_best.get("tempo_serial") or ser_s or t_mpi)
            t_comm = float(mpi_best.get("comm_time") or 0.0)
            np_mpi = int(mpi_best.get("processes") or threads_host)
            cfg_mpi = f'{mpi_best.get("strategy", "dynamic")}, {mpi_best.get("chunk", "1")}'
            push("MPI", cpu_lbl, cfg_mpi, np_mpi, t_ser_mpi, t_mpi, t_comm, t_mpi, ser_num=t_ser_mpi)

        strat_t = best_tot.get("estrategia", "2d")
        strat_k = best_ker.get("estrategia", "2d") if best_ker else strat_t
        cfg_t = f'{strat_t}, {formatar_bloco(best_tot["bx"], best_tot["by"])}'
        cfg_k = f'{strat_k}, {formatar_bloco(best_ker["bx"], best_ker["by"])}' if best_ker else cfg_t
        d2h_t = ((med_t[2] or 0.0) + (med_t[3] or 0.0)) / 1000.0
        push(
            "CUDA (total)", gpu_lbl, cfg_t, sms or 1,
            f'={buscar_aba(tid, "O", ultima_resumo)}/1000',
            f'={buscar_aba(tid, "F", ultima_resumo)}/1000',
            f'=({buscar_aba(tid, "H", ultima_resumo)}+{buscar_aba(tid, "I", ultima_resumo)})/1000'
            if med_t[2] is not None else f'={buscar_aba(tid, "I", ultima_resumo)}/1000',
            med_t[0] / 1000.0,
        )
        push(
            "CUDA (kernel)", gpu_lbl, cfg_k, sms or 1,
            f'={buscar_aba(kid, "O", ultima_resumo)}/1000',
            f'={buscar_aba(kid, "G", ultima_resumo)}/1000',
            0.0, med_k[1] / 1000.0,
        )

    adicionar_bloco_caso("normal", "Padrão (MAX_ITER=1000)", melhor_nt, melhor_nk,
                         cmp_cpu.get("openmp_padrao"), cmp_cpu.get("mpi_padrao"))
    aprov_z = [c for c in dados.get("casos", [])
               if c.get("grupo") == "Zoom" and normalizar_status(c.get("status")) in ESTADOS_APROVADOS and c.get("medicoes")]
    melhor_zk = min(aprov_z, key=lambda c: medianas(c["medicoes"])[1]) if aprov_z else melhor_zt
    adicionar_bloco_caso("zoom", "Zoom (MAX_ITER=5000)", melhor_zt, melhor_zk,
                         cmp_cpu.get("openmp_zoom"), cmp_cpu.get("mpi_zoom"))

    cab_cmp = [
        "Caso", "Paradigma", "Ambiente", "Configuração", "Unidades¹",
        "Serial (s)", "Paralelo (s)", "Comm. / D2H (s)", "Speedup", "Eficiência¹",
    ]
    ultima_cmp = escrever_tabela(
        ws_cmp, 6, cab_cmp, linhas_cmp,
        alinhamentos=["l", "l", "l", "l", "r", "r", "r", "r", "r", "r"],
        formatos={5: FORMATO_INT, 6: FORMATO_SEC, 7: FORMATO_SEC, 8: FORMATO_SEC, 9: FORMATO_SP, 10: FORMATO_PCT1},
    )

    # Tabela 2: Referência histórica dos Relatórios das Etapas 1 e 2
    hist_titulo_r = ultima_cmp + 3
    ws_cmp.row_dimensions[hist_titulo_r].height = 24
    ws_cmp.cell(hist_titulo_r, 1, "Referência histórica dos Relatórios das Etapas 1 e 2 (entrada padrão 4096×4096)").font = F_SEC
    hist_hdr_r = hist_titulo_r + 1
    cab_hist = ["Versão", "Ambiente", "Configuração", "Unidades¹", "Serial (s)", "Paralelo (s)",
                "Speedup", "Eficiência¹", "Origem dos dados"]
    linhas_hist = [
        ["OpenMP", "Máquina 2 • Intel i5-12450H", "dynamic, 1", 12, 6.838324, 0.752160,
         f"=E{hist_hdr_r+1}/F{hist_hdr_r+1}", f"=G{hist_hdr_r+1}/D{hist_hdr_r+1}", "Relatório Etapa 1 • p. 17, Tabela 4"],
        ["MPI", "Máquina 2 • Intel i5-12450H", "dynamic, 1", 12, 6.989003, 1.124384,
         f"=E{hist_hdr_r+2}/F{hist_hdr_r+2}", f"=G{hist_hdr_r+2}/D{hist_hdr_r+2}", "Relatório Etapa 2 • pp. 9 e 15, Tabela 2"],
    ]
    if dados.get("perfil") == "Oficial" and ("normal", "CUDA (total)") in mapa_linhas:
        r_ct, _ = mapa_linhas[("normal", "CUDA (total)")]
        r_ck, _ = mapa_linhas[("normal", "CUDA (kernel)")]
        cfg_t = f'{melhor_nt.get("estrategia", "2d")}, {formatar_bloco(melhor_nt["bx"], melhor_nt["by"])}'
        cfg_k = f'{melhor_nk.get("estrategia", "2d")}, {formatar_bloco(melhor_nk["bx"], melhor_nk["by"])}'
        linhas_hist.append(["CUDA (total)", gpu_nome, cfg_t, sms or 1, f"=F{r_ct}", f"=G{r_ct}",
                            f"=I{r_ct}", f"=J{r_ct}", "Bateria atual • SMs como denominador"])
        linhas_hist.append(["CUDA (kernel)", gpu_nome, cfg_k, sms or 1, f"=F{r_ck}", f"=G{r_ck}",
                            f"=I{r_ck}", f"=J{r_ck}", "Bateria atual • apenas kernel GPU"])
    else:
        linhas_hist.append(["CUDA (total)", "Execução oficial pendente", None, sms or None,
                            None, None, None, None, "Preenchido automaticamente no perfil Oficial"])
    ultima_hist = escrever_tabela(
        ws_cmp, hist_hdr_r, cab_hist, linhas_hist,
        alinhamentos=["l", "l", "l", "r", "r", "r", "r", "r", "l"],
        formatos={4: FORMATO_INT, 5: FORMATO_SEC, 6: FORMATO_SEC, 7: FORMATO_SP, 8: FORMATO_PCT1},
        autofiltro=False,
    )
    ws_cmp.cell(
        ultima_hist + 2, 1,
        f"¹ OpenMP usa threads ({threads_host}), MPI usa processos ({threads_host}) e CUDA usa SMs ({sms or 'N'}) como denominador explícito de eficiência.",
    ).font = F_SUB
    ajustar_larguras(ws_cmp, [24, 15, 32, 22, 12, 13, 13, 15, 13, 36])
    return mapa_linhas


def preencher_aba_cpu(ws_cpu, cmp_cpu, cpu_nome):
    inicializar_aba(
        ws_cpu,
        f"Resultados OpenMP e MPI na mesma máquina ({cpu_nome})",
        "Carregados de Results/OpenMP/CSV e Results/MPI/CSV para comparação homogênea com o benchmark CUDA.",
        congelar="A7",
    )
    cur_r = 6
    omp_hdr = ["Schedule", "Chunk", "Threads", "Tempo (s)", "Serial (s)", "Speedup", "Eficiência", "FBC", "Fator max/avg"]
    mpi_hdr = ["Estratégia", "Chunk", "Processos", "Tempo (s)", "Comm. (s)", "Mestre (s)", "Serial (s)", "Speedup", "Eficiência", "FBC"]
    primeiro = True

    def adicionar_secao(titulo, hdr, linhas, alinhs, fmts):
        nonlocal cur_r, primeiro
        if not linhas:
            return
        if not primeiro:
            cur_r += 3
        ws_cpu.cell(cur_r - 1, 1, titulo).font = F_SEC
        cur_r = escrever_tabela(ws_cpu, cur_r, hdr, linhas, alinhamentos=alinhs, formatos=fmts, autofiltro=primeiro)
        primeiro = False

    def linhas_omp(rows):
        return [
            [r["schedule"], r["chunk"], int(r["threads"]), float(r["tempo"]), float(r["tempo_serial"]),
             float(r["speedup"]), float(r["eficiencia"]) / 100.0, float(r["fbc"]), float(r.get("fator_max_avg", 0.0))]
            for r in (rows or [])
        ]

    def linhas_mpi(rows):
        return [
            [r["strategy"], r["chunk"], int(r["processes"]), float(r["tempo"]), float(r.get("comm_time", 0.0)),
             float(r.get("master_time", 0.0)), float(r["tempo_serial"]), float(r["speedup"]),
             float(r["eficiencia"]) / 100.0, float(r["fbc"])]
            for r in (rows or [])
        ]

    adicionar_secao(
        "OpenMP — Caso Padrão (4096×4096)", omp_hdr, linhas_omp(cmp_cpu.get("openmp_padrao")),
        ["l", "c", "r", "r", "r", "r", "r", "r", "r"],
        {3: FORMATO_INT, 4: FORMATO_SEC, 5: FORMATO_SEC, 6: FORMATO_SP, 7: FORMATO_PCT1, 8: FORMATO_FBC, 9: FORMATO_FBC},
    )
    adicionar_secao(
        "OpenMP — Caso de Desbalanceamento (Zoom, MAX_ITER=5000)", omp_hdr, linhas_omp(cmp_cpu.get("openmp_zoom")),
        ["l", "c", "r", "r", "r", "r", "r", "r", "r"],
        {3: FORMATO_INT, 4: FORMATO_SEC, 5: FORMATO_SEC, 6: FORMATO_SP, 7: FORMATO_PCT1, 8: FORMATO_FBC, 9: FORMATO_FBC},
    )
    adicionar_secao(
        "MPI — Caso Padrão (4096×4096)", mpi_hdr, linhas_mpi(cmp_cpu.get("mpi_padrao")),
        ["l", "c", "r", "r", "r", "r", "r", "r", "r", "r"],
        {3: FORMATO_INT, 4: FORMATO_SEC, 5: FORMATO_SEC, 6: FORMATO_SEC, 7: FORMATO_SEC, 8: FORMATO_SP, 9: FORMATO_PCT1, 10: FORMATO_FBC},
    )
    adicionar_secao(
        "MPI — Caso de Desbalanceamento (Zoom, MAX_ITER=5000)", mpi_hdr, linhas_mpi(cmp_cpu.get("mpi_zoom")),
        ["l", "c", "r", "r", "r", "r", "r", "r", "r", "r"],
        {3: FORMATO_INT, 4: FORMATO_SEC, 5: FORMATO_SEC, 6: FORMATO_SEC, 7: FORMATO_SEC, 8: FORMATO_SP, 9: FORMATO_PCT1, 10: FORMATO_FBC},
    )

    forte_cpu = [
        ["OpenMP", "dynamic,1", int(r["threads"]), float(r["tempo"]), 0.0, float(r["tempo_serial"]),
         float(r["speedup"]), float(r["eficiencia"]) / 100.0, float(r["fbc"])]
        for r in (cmp_cpu.get("openmp_forte") or [])
    ] + [
        ["MPI", f'{r["strategy"]},{r["chunk"]}', int(r["processes"]), float(r["tempo"]),
         float(r.get("comm_time", 0.0)), float(r["tempo_serial"]), float(r["speedup"]),
         float(r["eficiencia"]) / 100.0, float(r["fbc"])]
        for r in (cmp_cpu.get("mpi_forte") or [])
    ]
    adicionar_secao(
        "Escalabilidade Forte — OpenMP e MPI",
        ["Paradigma", "Estratégia", "Unidades", "Tempo (s)", "Comm. (s)", "Serial (s)", "Speedup", "Eficiência", "FBC"],
        forte_cpu,
        ["l", "l", "r", "r", "r", "r", "r", "r", "r"],
        {3: FORMATO_INT, 4: FORMATO_SEC, 5: FORMATO_SEC, 6: FORMATO_SEC, 7: FORMATO_SP, 8: FORMATO_PCT1, 9: FORMATO_FBC},
    )
    ajustar_larguras(ws_cpu, [13, 13, 12, 13, 13, 13, 13, 12, 14, 13])


def preencher_graficos(ws_graf, grupos, casos_forte, mapa_cmp, ultima_resumo, ultima_forte):
    inicializar_aba(
        ws_graf,
        "Gráficos do benchmark CUDA",
        "Gráficos nativos vinculados às abas Resumo, Grade e carga, Escalabilidade Forte e Comparação (medianas aprovadas).",
        congelar=None,
    )
    ajustar_larguras(ws_graf, [12, 11, 11, 11, 11, 11, 11, 11, 11, 11, 3, 19, 12, 12, 12, 12])

    def adicionar_barra(topo, titulo, eixo_y, cabecalhos, linhas, series_spec, num_fmt=FORMATO_MS):
        ws_graf.merge_cells(f"A{topo}:J{topo}")
        ws_graf.row_dimensions[topo].height = 24
        cel_t = ws_graf.cell(topo, 1, titulo)
        cel_t.font = F_SEC
        cel_t.alignment = AL_LEFT

        if not linhas:
            ws_graf.cell(topo + 1, 1, "Aguardando medições de casos aprovados.").font = F_SUB
            return

        for offset, h in enumerate(cabecalhos):
            hc = ws_graf.cell(topo, 12 + offset, h)
            hc.font, hc.fill, hc.alignment, hc.border = F_HDR, FILL_HDR, AL_CENTER, BORDER_HDR

        rotulos = []
        cache = [[] for _ in series_spec]
        for idx, (rot, formulas, numericos) in enumerate(linhas, 1):
            rr = topo + idx
            ws_graf.row_dimensions[rr].height = 19
            rotulos.append(rot)
            c0 = ws_graf.cell(rr, 12, rot)
            c0.font, c0.border, c0.alignment = F_CELL, BORDER_CELL, AL_LEFT
            for s_i, (formula, num_v) in enumerate(zip(formulas, numericos)):
                cc = ws_graf.cell(rr, 13 + s_i, formula)
                cc.font, cc.border, cc.alignment, cc.number_format = F_CELL, BORDER_CELL, AL_RIGHT, num_fmt
                cache[s_i].append(num_v)

        chart = BarChart()
        chart.type = "col"
        chart.grouping = "clustered"
        chart.overlap = -10
        chart.y_axis.title = eixo_y
        chart.legend.position = "b"
        chart.width, chart.height = 22.5, 8.6
        n_pts = len(linhas)
        chart.add_data(
            Reference(ws_graf, min_col=13, max_col=12 + len(series_spec), min_row=topo, max_row=topo + n_pts),
            titles_from_data=True,
        )
        cats = Reference(ws_graf, min_col=12, min_row=topo + 1, max_row=topo + n_pts)
        cat_cache = StrData(ptCount=n_pts, pt=[StrVal(idx=i, v=v) for i, v in enumerate(rotulos)])
        for s_i, (serie, (sname, scolor)) in enumerate(zip(chart.series, series_spec)):
            serie.tx = SeriesLabel(v=sname)
            serie.cat = AxDataSource(strRef=StrRef(f=str(cats), strCache=cat_cache))
            serie.val.numRef.numCache = NumData(
                formatCode=num_fmt, ptCount=n_pts,
                pt=[NumVal(idx=i, v=v) for i, v in enumerate(cache[s_i]) if v is not None],
            )
            serie.graphicalProperties.solidFill = scolor
            serie.graphicalProperties.line.noFill = True
        ws_graf.add_chart(chart, f"A{topo + 1}")

    def ref_res(cid, col):
        return f"={buscar_aba(cid, col, ultima_resumo, 'Resumo!')}"

    def ref_grd(cid, col):
        aba_grade = "'Grade e carga'!"
        return f"={buscar_aba(cid, col, ultima_resumo, aba_grade)}"

    aprov_blocos = [c for c in grupos["Blocos"] if c["status"] in ESTADOS_APROVADOS and c.get("medicoes")]
    aprov_zoom = [c for c in grupos["Zoom"] if c["status"] in ESTADOS_APROVADOS and c.get("medicoes")]
    aprov_res = [c for c in grupos["Resolução"] if c["status"] in ESTADOS_APROVADOS and c.get("medicoes")]

    # Gráfico 1: Blocos 2D (Caso padrão)
    blocos_2d = [c for c in aprov_blocos if c.get("estrategia", "2d") == "2d"] or aprov_blocos
    g1 = []
    for c in blocos_2d:
        tot, ker, _h2d, d2h = medianas(c["medicoes"])
        g1.append((formatar_bloco(c["bx"], c["by"]),
                   [ref_res(c["id"], "G"), ref_res(c["id"], "I"), ref_res(c["id"], "F")],
                   [ker, d2h, tot]))
    adicionar_barra(
        5, "1. Blocos CUDA (2D) • Caso padrão", "Mediana (ms)",
        ["Bloco", "Kernel", "D2H", "Total"], g1,
        [("Kernel", "2B607D"), ("D2H", "CB852F"), ("Total", "477C66")],
    )

    # Gráficos 2 e 3: Zoom (melhor de cada estratégia se houver >1 estratégia; senão todos os blocos 2D)
    estrat_zoom = {c.get("estrategia", "2d") for c in aprov_zoom}
    if len(estrat_zoom) > 1:
        selecionados_z = []
        for s in ORDEM_ESTRATEGIAS:
            cand = [c for c in aprov_zoom if c.get("estrategia", "2d") == s]
            if cand:
                selecionados_z.append(min(cand, key=lambda c: medianas(c["medicoes"])[1]))
    else:
        selecionados_z = aprov_zoom

    g2, g3 = [], []
    for c in selecionados_z:
        tot, ker, _h2d, d2h = medianas(c["medicoes"])
        rot = (f'{c.get("estrategia", "2d")} ({formatar_bloco(c["bx"], c["by"])})'
               if len(estrat_zoom) > 1 else formatar_bloco(c["bx"], c["by"]))
        g2.append((rot, [ref_res(c["id"], "G"), ref_res(c["id"], "I"), ref_res(c["id"], "F")],
                   [ker, d2h, tot]))
        c_min, _c_avg, c_max, ativ, _fbc_i = extrair_carga(c)
        fbc = ((c_max - c_min) / c_max) if (c_max and c_min is not None) else c.get("fbc_cache")
        if fbc is not None or ativ is not None:
            g3.append((rot, [ref_grd(c["id"], "O"), ref_grd(c["id"], "Q")],
                       [fbc if fbc is not None else 0.0, ativ if ativ is not None else 0.0]))

    adicionar_barra(
        26, "2. Zoom (Vale dos Cavalos-Marinhos) • Tempo por estratégia", "Mediana (ms)",
        ["Configuração", "Kernel", "D2H", "Total"], g2,
        [("Kernel", "2B607D"), ("D2H", "CB852F"), ("Total", "477C66")],
    )
    adicionar_barra(
        47, "3. Zoom • Eficácia da mitigação: FBC (clock64) e Eficiência SIMT", "Fração (0 a 1)",
        ["Configuração", "FBC (clock64)", "Eficiência SIMT"], g3,
        [("FBC (clock64)", "B83B3B"), ("Eficiência SIMT", "2B607D")],
        num_fmt="0.000",
    )

    # Gráfico 4: Resolução (Escalabilidade Fraca)
    res_lista = list(aprov_res)
    if res_lista:
        lados_res = {c["n"] for c in res_lista}
        for ref_id in ("B-2d-8x8", "B-32x8", "B-8x8"):
            base = next((c for c in aprov_blocos if c["id"] == ref_id and c["n"] not in lados_res), None)
            if base:
                res_lista.append(base)
                break
        res_lista.sort(key=lambda c: c["n"])
    g4 = []
    for c in res_lista:
        tot, ker, _h2d, d2h = medianas(c["medicoes"])
        g4.append((f'{c["n"]}×{c["n"]}',
                   [ref_res(c["id"], "G"), ref_res(c["id"], "I"), ref_res(c["id"], "F")],
                   [ker, d2h, tot]))
    adicionar_barra(
        68, "4. Escalabilidade Fraca / Resolução", "Mediana (ms)",
        ["Resolução", "Kernel", "D2H", "Total"], g4,
        [("Kernel", "2B607D"), ("D2H", "CB852F"), ("Total", "477C66")],
    )

    # Gráfico 5: Escalabilidade Forte (LineChart)
    topo5 = 89
    ws_graf.merge_cells(f"A{topo5}:J{topo5}")
    ws_graf.row_dimensions[topo5].height = 24
    ws_graf.cell(topo5, 1, "5. Escalabilidade Forte • Speedup por blocos persistentes").font = F_SEC

    aprov_forte = [c for c in casos_forte if c["status"] in ESTADOS_APROVADOS and c.get("medicoes")]
    if aprov_forte:
        por_strat = {}
        for c in aprov_forte:
            s = c.get("estrategia", "dynamic")
            nb = c.get("blocos_grid") or extrair_grade(c)[3]
            por_strat.setdefault(s, {})[nb] = c
        estrat_f = [s for s in ("dynamic", "warp_dyn") if s in por_strat] or sorted(por_strat)
        grids = sorted({nb for d in por_strat.values() for nb in d})

        cab5 = ["Blocos Grid"] + [f"{s} ({formatar_bloco(next(iter(por_strat[s].values()))['bx'], next(iter(por_strat[s].values()))['by'])})" for s in estrat_f]
        for off, h in enumerate(cab5):
            hc = ws_graf.cell(topo5, 12 + off, h)
            hc.font, hc.fill, hc.alignment, hc.border = F_HDR, FILL_HDR, AL_CENTER, BORDER_HDR

        caches5 = [[] for _ in estrat_f]
        for idx_g, nb in enumerate(grids, 1):
            rr = topo5 + idx_g
            ws_graf.row_dimensions[rr].height = 19
            c0 = ws_graf.cell(rr, 12, str(nb))
            c0.font, c0.border, c0.alignment = F_CELL, BORDER_CELL, AL_CENTER
            for s_i, s in enumerate(estrat_f):
                caso_s = por_strat[s].get(nb)
                cc = ws_graf.cell(rr, 13 + s_i)
                cc.font, cc.border, cc.alignment, cc.number_format = F_CELL, BORDER_CELL, AL_RIGHT, FORMATO_SP
                if caso_s:
                    aba_forte = "'Escalabilidade Forte'!"
                    cc.value = f"={buscar_aba(caso_s['id'], 'L', ultima_forte, aba_forte)}"
                    tot_ms = medianas(caso_s["medicoes"])[0]
                    ser_ms = caso_s.get("_serial_ms")
                    caches5[s_i].append((ser_ms / tot_ms) if (ser_ms and tot_ms) else 0.0)
                else:
                    caches5[s_i].append(None)

        lchart = LineChart()
        lchart.y_axis.title = "Speedup (×)"
        lchart.x_axis.title = "Blocos persistentes no grid"
        lchart.legend.position = "b"
        lchart.width, lchart.height = 22.5, 8.6
        n_g = len(grids)
        lchart.add_data(
            Reference(ws_graf, min_col=13, max_col=12 + len(estrat_f), min_row=topo5, max_row=topo5 + n_g),
            titles_from_data=True,
        )
        cats5 = Reference(ws_graf, min_col=12, min_row=topo5 + 1, max_row=topo5 + n_g)
        cat5_cache = StrData(ptCount=n_g, pt=[StrVal(idx=i, v=str(v)) for i, v in enumerate(grids)])
        cores5 = ("B83B3B", "6F4E9E", "2B607D", "477C66")
        for s_i, (s_obj, nome_s) in enumerate(zip(lchart.series, cab5[1:])):
            s_obj.tx = SeriesLabel(v=nome_s)
            s_obj.cat = AxDataSource(strRef=StrRef(f=str(cats5), strCache=cat5_cache))
            s_obj.val.numRef.numCache = NumData(
                formatCode=FORMATO_SP, ptCount=n_g,
                pt=[NumVal(idx=i, v=v) for i, v in enumerate(caches5[s_i]) if v is not None],
            )
            s_obj.graphicalProperties.line.solidFill = cores5[s_i % len(cores5)]
            s_obj.graphicalProperties.line.width = 24000
            s_obj.marker.symbol = "circle"
        ws_graf.add_chart(lchart, f"A{topo5 + 1}")
    else:
        ws_graf.cell(topo5 + 1, 1, "Aguardando medições de Escalabilidade Forte.").font = F_SUB

    # Gráfico 6: Comparação de Paradigmas
    paradigmas_possiveis = ("Serial", "OpenMP", "MPI", "CUDA (total)", "CUDA (kernel)")
    parads = [p for p in paradigmas_possiveis if ("normal", p) in mapa_cmp]
    tem_zoom_cmp = any(("zoom", p) in mapa_cmp for p in parads)
    g6 = []
    if parads and tem_zoom_cmp:
        for p in parads:
            if ("normal", p) in mapa_cmp and ("zoom", p) in mapa_cmp:
                rn, vn = mapa_cmp[("normal", p)]
                rz, vz = mapa_cmp[("zoom", p)]
                g6.append((p, [f"='Comparação'!I{rn}", f"='Comparação'!I{rz}"], [vn or 0.0, vz or 0.0]))
        adicionar_barra(
            110, "6. Comparação de Paradigmas (mesma máquina) • Speedup", "Speedup (×)",
            ["Paradigma", "Padrão", "Zoom"], g6,
            [("Padrão", "2B607D"), ("Zoom", "477C66")],
            num_fmt=FORMATO_SP,
        )
    elif parads:
        for p in parads:
            rn, vn = mapa_cmp[("normal", p)]
            g6.append((p, [f"='Comparação'!I{rn}"], [vn or 0.0]))
        adicionar_barra(
            110, "6. Comparação de Paradigmas (mesma máquina) • Speedup", "Speedup (×)",
            ["Paradigma", "Padrão"], g6,
            [("Padrão", "2B607D")],
            num_fmt=FORMATO_SP,
        )
    else:
        adicionar_barra(
            110, "6. Comparação de Paradigmas • Speedup", "Speedup (×)",
            ["Paradigma", "Padrão"], [], [("Padrão", "2B607D")], num_fmt=FORMATO_SP,
        )


def preencher_planilha(dados, destino):
    wb = Workbook()
    wb.calculation = CalcProperties(calcMode="auto", fullCalcOnLoad=True)

    ws_resumo = wb.active
    ws_resumo.title = "Resumo"
    ws_val = wb.create_sheet("Validação")
    ws_grade = wb.create_sheet("Grade e carga")
    ws_forte = wb.create_sheet("Escalabilidade Forte")
    ws_med = wb.create_sheet("Medições")
    ws_cmp = wb.create_sheet("Comparação")

    cmp_cpu = dados.get("comparacao_cpu") or {}
    tem_cpu = any(bool(cmp_cpu.get(k)) for k in cmp_cpu)
    ws_cpu = wb.create_sheet("OpenMP e MPI") if tem_cpu else None
    ws_amb = wb.create_sheet("Ambiente")
    ws_graf = wb.create_sheet("Gráficos")

    amb = dados.get("ambiente", {})
    sms = amb.get("SMs") or 0
    max_threads_sm = amb.get("Max threads/SM") or 0
    gpu_nome = amb.get("GPU", "")
    reps = dados.get("repeticoes", 5)

    casos = [dict(c, status=normalizar_status(c.get("status", "Pendente"))) for c in dados.get("casos", [])]
    grupos = {g: [c for c in casos if c.get("grupo") == g] for g in GRUPOS_RESUMO}
    legados = [c for c in casos if c.get("grupo") in {"Forte", "Fraca"}]
    casos_forte = [c for c in casos if c.get("grupo") == "Escalabilidade Forte"]
    ordenados_resumo = [c for g in GRUPOS_RESUMO for c in grupos[g]] + legados
    todos_ordenados = [*ordenados_resumo, *casos_forte]

    seriais = {s["id"]: medianas(s["medicoes"])[0] for s in dados.get("seriais", []) if s.get("medicoes")}
    for c in casos_forte:
        c["_serial_ms"] = seriais.get(c.get("serial_id"))

    # 1. ABA RESUMO
    sub_resumo = f'{dados.get("perfil", "Oficial")} · {dados.get("situacao", "Modelo")} · {reps} repetições por configuração'
    if gpu_nome:
        sub_resumo += f" · {gpu_nome}"
    inicializar_aba(ws_resumo, "Mandelbrot em CUDA — Etapa 3", sub_resumo, congelar="A7", cor_aba=NAVY)
    ws_resumo.row_dimensions[4].height = 24
    ws_resumo.row_dimensions[5].height = 20
    ws_resumo["A5"] = (
        "Medianas em ms (1 warm-up + 5 repetições). Speedup usa o serial da mesma máquina/região. "
        "H2D inclui cudaMemcpyToSymbol (2d_const) e cudaMemset (dynamic/warp_dyn)."
    )
    ws_resumo["A5"].font = F_SUB

    cab_resumo = [
        "ID", "Experimento", "Estratégia", "Lado (px)", "Bloco (X×Y)",
        "Total (ms)", "Kernel (ms)", "H2D (ms)", "D2H (ms)", "PCIe / total",
        "Speedup Total", "Speedup Kernel", "Eficiência / SM", "Corretude",
        "Serial (ms)", "Alocação (ms)",
    ]
    linhas_resumo = []
    for idx, c in enumerate(ordenados_resumo):
        er = 7 + idx
        tot, ker, h2d, d2h = medianas(c.get("medicoes", []))
        tempo_serial = seriais.get(c.get("serial_id"))
        criterios = ",".join(f'N{er}="{estado}"' for estado in ESTADOS_APROVADOS)
        linhas_resumo.append([
            c["id"], c["grupo"], c.get("estrategia", "2d"), c["n"], formatar_bloco(c["bx"], c["by"]),
            tot, ker, h2d, d2h,
            f'=IF(F{er}>0,(H{er}+I{er})/F{er},"")' if tot is not None else None,
            f'=IF(AND(F{er}>0,O{er}>0,OR({criterios})),O{er}/F{er},"")' if tot is not None else None,
            f'=IF(AND(G{er}>0,O{er}>0,OR({criterios})),O{er}/G{er},"")' if ker is not None else None,
            f'=IF(ISNUMBER(K{er}),K{er}/Ambiente!$B$7,"")' if sms and tot is not None else None,
            c["status"], tempo_serial, c.get("alocacao"),
        ])
    ultima_resumo = escrever_tabela(
        ws_resumo, 6, cab_resumo, linhas_resumo,
        alinhamentos=["l", "c", "l", "r", "c", "r", "r", "r", "r", "r", "r", "r", "r", "c", "r", "r"],
        formatos={
            4: FORMATO_INT, 6: FORMATO_MS, 7: FORMATO_MS, 8: FORMATO_MS, 9: FORMATO_MS,
            10: FORMATO_PCT1, 11: FORMATO_SP, 12: FORMATO_SP, 13: FORMATO_PCT1,
            15: FORMATO_MS, 16: FORMATO_MS,
        },
    )
    pintar_status(ws_resumo, "N", 7, 6 + len(linhas_resumo))
    melhor_nt, melhor_nk, melhor_zt = preencher_kpis(ws_resumo, grupos, ultima_resumo)
    ajustar_larguras(ws_resumo, [20, 13, 12, 11, 13, 13, 13, 11, 12, 12, 13, 14, 14, 19, 13, 13])

    # 2. ABA VALIDAÇÃO
    inicializar_aba(
        ws_val,
        "Corretude e escrita em disco",
        "Comparação integral da matriz GPU com a referência sequencial (Seção 5.5). Disco registrado separadamente.",
        congelar="A7",
    )
    cab_val = [
        "ID", "Experimento", "Estratégia", "Bloco", "Lado (px)", "MAX_ITER",
        "Pixels testados", "Pixels diferentes", "% diferentes",
        "Maior diferença (iter.)", "Corretude", "Disco (ms)", "Arquivos gravados", "Observação",
    ]
    linhas_val = []
    validacoes_fonte = dados.get("validacoes") or todos_ordenados
    for idx, c in enumerate(validacoes_fonte):
        er = 7 + idx
        corretude = c.get("corretude") or [None, None, None]
        diferentes, maxima, pixels = corretude
        max_iter = c.get("max_iter") or (5000 if c.get("modo") == "desbalanceamento" else 1000)
        arqs = c.get("arquivos") or (f'{c["id"]}.bin + .ppm' if "disco" in c else None)
        linhas_val.append([
            c["id"], c.get("grupo", ""), c.get("estrategia", "2d"),
            formatar_bloco(c["bx"], c["by"]), c["n"], max_iter,
            pixels, diferentes, f'=IF(G{er}>0,H{er}/G{er},"")' if pixels else None,
            maxima, normalizar_status(c.get("status", "")), c.get("disco"), arqs, c.get("observacao", ""),
        ])
    escrever_tabela(
        ws_val, 6, cab_val, linhas_val,
        alinhamentos=["l", "c", "l", "c", "r", "r", "r", "r", "r", "r", "c", "r", "l", "l"],
        formatos={5: FORMATO_INT, 6: FORMATO_INT, 7: FORMATO_INT, 8: FORMATO_INT,
                  9: FORMATO_PCT6, 10: FORMATO_INT, 12: FORMATO_MS},
    )
    pintar_status(ws_val, "K", 7, 6 + len(linhas_val))
    ajustar_larguras(ws_val, [20, 18, 12, 10, 11, 11, 15, 16, 14, 18, 19, 13, 30, 44])

    # 3. ABA GRADE E CARGA
    inicializar_aba(
        ws_grade,
        "Grade, ocupação, balanceamento e divergência de warps",
        "Ciclos por bloco medidos via clock64() em passe diagnóstico separado. FBC próximo de 0 indica balanceamento ideal; Eficiência SIMT próxima de 100% indica baixa divergência.",
        congelar="A7",
    )
    cab_grade = [
        "ID", "Experimento", "Estratégia", "Grade / Tiles (X×Y)", "Tiles totais",
        "Blocos lançados", "Threads / bloco", "Blocos / SM (teór.)", "Reg. / thread",
        "Compart. / bloco (B)", "Ocupação teórica", "Mín. (ciclos)", "Méd. (ciclos)",
        "Máx. (ciclos)", "FBC (clock64)", "FBC Iter. (tile)", "Eficiência SIMT",
    ]
    linhas_grade = []
    for idx, c in enumerate(ordenados_resumo):
        er = 7 + idx
        gx, gy, total_tiles, blocos_lch, residentes, regs, shmem = extrair_grade(c)
        c_min, c_avg, c_max, ativ, fbc_iter = extrair_carga(c)
        tpb = c["bx"] * c["by"]
        occ = (residentes * tpb / max_threads_sm) if (residentes and max_threads_sm) else None
        fbc_cel = (f'=IF(N{er}>0,(N{er}-L{er})/N{er},"")'
                   if c_max is not None else c.get("fbc_cache"))
        linhas_grade.append([
            c["id"], c["grupo"], c.get("estrategia", "2d"),
            f"{gx}×{gy}" if gx is not None else None,
            total_tiles, blocos_lch, tpb, residentes, regs, shmem, occ,
            c_min, c_avg, c_max, fbc_cel, fbc_iter,
            ativ if (ativ is not None and ativ >= 0) else None,
        ])
    escrever_tabela(
        ws_grade, 6, cab_grade, linhas_grade,
        alinhamentos=["l", "c", "l", "c", "r", "r", "r", "r", "r", "r", "r", "r", "r", "r", "r", "r", "r"],
        formatos={
            5: FORMATO_INT, 6: FORMATO_INT, 7: FORMATO_INT, 8: FORMATO_INT, 9: FORMATO_INT,
            10: FORMATO_INT, 11: FORMATO_PCT1, 12: FORMATO_INT, 13: "#,##0.0",
            14: FORMATO_INT, 15: FORMATO_FBC, 16: FORMATO_FBC, 17: FORMATO_PCT2,
        },
    )
    ajustar_larguras(ws_grade, [20, 13, 12, 17, 13, 14, 14, 16, 13, 17, 15, 15, 16, 15, 14, 14, 15])

    # 4. ABA ESCALABILIDADE FORTE
    inicializar_aba(
        ws_forte,
        "Escalabilidade Forte em GPU (tamanho fixo)",
        "Variação do número de blocos persistentes lançados no grid (1 até 4×SMs), escalando SMs ativos e ocultação de latência.",
        congelar="A7",
    )
    cab_forte = [
        "ID", "Estratégia", "Bloco", "Blocos no Grid", "SMs Ativos", "Threads Totais",
        "Total (ms)", "Kernel (ms)", "H2D (ms)", "D2H (ms)", "PCIe / total",
        "Speedup Total", "Speedup Kernel", "Efic. / SM Ativo", "Efic. / SMs GPU",
        "Eficiência SIMT", "FBC (clock64)", "Serial (ms)",
    ]
    linhas_forte = []
    for idx, c in enumerate(casos_forte):
        er = 7 + idx
        tot, ker, h2d, d2h = medianas(c.get("medicoes", []))
        _gx, _gy, _tt, blocos_lch, _res, _reg, _sh = extrair_grade(c)
        nb = c.get("blocos_grid") or blocos_lch or 1
        sms_ativos = min(nb, sms) if sms else nb
        threads_tot = nb * c["bx"] * c["by"]
        c_min, _c_avg, c_max, ativ, _fbc_i = extrair_carga(c)
        fbc_val = ((c_max - c_min) / c_max) if (c_max and c_min is not None) else c.get("fbc_cache")
        ser_ms = seriais.get(c.get("serial_id"))
        linhas_forte.append([
            c["id"], c.get("estrategia", "dynamic"), formatar_bloco(c["bx"], c["by"]),
            nb, sms_ativos, threads_tot, tot, ker, h2d, d2h,
            f'=IF(G{er}>0,(I{er}+J{er})/G{er},"")' if tot is not None else None,
            f'=IF(AND(G{er}>0,R{er}>0),R{er}/G{er},"")' if tot is not None else None,
            f'=IF(AND(H{er}>0,R{er}>0),R{er}/H{er},"")' if ker is not None else None,
            f'=IF(AND(ISNUMBER(L{er}),E{er}>0),L{er}/E{er},"")' if tot is not None else None,
            f'=IF(ISNUMBER(L{er}),L{er}/Ambiente!$B$7,"")' if sms and tot is not None else None,
            ativ if (ativ is not None and ativ >= 0) else None,
            fbc_val, ser_ms,
        ])
    ultima_forte = escrever_tabela(
        ws_forte, 6, cab_forte, linhas_forte,
        alinhamentos=["l", "l", "c", "r", "r", "r", "r", "r", "r", "r", "r", "r", "r", "r", "r", "r", "r", "r"],
        formatos={
            4: FORMATO_INT, 5: FORMATO_INT, 6: FORMATO_INT,
            7: FORMATO_MS, 8: FORMATO_MS, 9: FORMATO_MS, 10: FORMATO_MS,
            11: FORMATO_PCT2, 12: FORMATO_SP, 13: FORMATO_SP, 14: FORMATO_PCT1, 15: FORMATO_PCT1,
            16: FORMATO_PCT2, 17: FORMATO_FBC, 18: FORMATO_MS,
        },
    )
    ajustar_larguras(ws_forte, [18, 12, 10, 14, 12, 14, 13, 13, 11, 12, 12, 13, 14, 15, 14, 14, 14, 13])

    # 5. ABA MEDIÇÕES (repetições individuais)
    inicializar_aba(
        ws_med,
        "Medições brutas por repetição",
        "Registros individuais (após 1 aquecimento descartado) das medições sequenciais e CUDA em ms.",
        congelar="A7",
    )
    cab_med = [
        "ID", "Experimento", "Estratégia", "Modo", "Lado (px)", "Repetição",
        "Total (ms)", "Kernel (ms)", "H2D (ms)", "D2H (ms)", "Validação",
    ]
    linhas_med = []
    for s in [*dados.get("seriais", []), *todos_ordenados]:
        for med in s.get("medicoes", []):
            tempos = med if len(med) == 5 else [*med, None, None, None]
            linhas_med.append([
                s["id"], s["grupo"], s.get("estrategia", "serial" if s["grupo"] == "Serial" else "2d"),
                s["modo"], s["n"], *tempos, normalizar_status(s.get("status", "Referência serial")),
            ])
    escrever_tabela(
        ws_med, 6, cab_med, linhas_med,
        alinhamentos=["l", "c", "l", "l", "r", "r", "r", "r", "r", "r", "c"],
        formatos={5: FORMATO_INT, 6: FORMATO_INT, 7: FORMATO_MS, 8: FORMATO_MS, 9: FORMATO_MS, 10: FORMATO_MS},
    )
    ajustar_larguras(ws_med, [20, 18, 12, 18, 11, 11, 13, 13, 11, 12, 20])

    # 6. ABA COMPARAÇÃO
    inicializar_aba(
        ws_cmp,
        "Comparação entre etapas e paradigmas",
        "Parte 1: medição direta na mesma máquina. Parte 2: referência histórica dos Relatórios das Etapas 1 e 2.",
        congelar="A7",
    )
    mapa_cmp = preencher_comparacao(ws_cmp, dados, melhor_nt, melhor_nk, melhor_zt, ultima_resumo, sms)

    # 7. ABA OPENMP E MPI (quando disponível)
    if ws_cpu is not None:
        preencher_aba_cpu(ws_cpu, cmp_cpu, amb.get("CPU", "Host"))

    # 8. ABA AMBIENTE (B7 = SMs fixo para todas as fórmulas)
    inicializar_aba(
        ws_amb,
        "Ambiente e metodologia",
        "Metadados da máquina, compiladores, flags e glossário das métricas e estratégias CUDA.",
        congelar=None,
    )
    erro_txt = (dados.get("erro") or "").splitlines()[0] if dados.get("erro") else None
    campos_amb = [
        ("SMs", sms or None),  # Linha 7 -> Ambiente!$B$7
        ("Perfil", dados.get("perfil")),
        ("Início", dados.get("inicio")),
        ("Situação", dados.get("situacao")),
        ("Erro", erro_txt),
        ("GPU", amb.get("GPU")),
        ("Compute capability", amb.get("Compute capability")),
        ("Warp", amb.get("Warp")),
        ("VRAM total (bytes)", amb.get("VRAM total (bytes)")),
        ("VRAM livre (bytes)", amb.get("VRAM livre (bytes)")),
        ("Max threads/bloco", amb.get("Max threads/bloco")),
        ("Max threads/SM", amb.get("Max threads/SM")),
        ("Max threads/bloco kernel", amb.get("Max threads/bloco kernel")),
        ("CPU", amb.get("CPU")),
        ("RAM host (bytes)", amb.get("RAM host (bytes)")),
        ("Threads lógicas do host", amb.get("Threads lógicas do host")),
        ("Sistema operacional", amb.get("Sistema operacional")),
        ("Python", amb.get("Python")),
        ("Driver NVIDIA (nvidia-smi)", amb.get("Driver NVIDIA (nvidia-smi)")),
        ("nvcc / CUDA Toolkit", amb.get("nvcc / CUDA Toolkit")),
        ("Compilador host", amb.get("Compilador host")),
        ("Flags de compilação", amb.get("Flags de compilação")),
        ("Commit de referência", amb.get("Commit de referência")),
        ("Limite de resolução (px)", amb.get("Limite de resolução (px)")),
        ("Repetições", f"{reps} (mediana) + 1 warm-up"),
    ]
    ultima_amb = escrever_tabela(
        ws_amb, 6, ["Campo", "Valor registrado"],
        [[k, v] for k, v in campos_amb],
        alinhamentos=["l", "w"], autofiltro=False, altura_linha=22,
    )
    for r_i in range(7, ultima_amb + 1):
        val = ws_amb.cell(r_i, 2).value
        if isinstance(val, int):
            ws_amb.cell(r_i, 2).number_format = FORMATO_INT
            ws_amb.cell(r_i, 2).alignment = AL_LEFT
        elif isinstance(val, float):
            ws_amb.cell(r_i, 2).number_format = "#,##0.0"
            ws_amb.cell(r_i, 2).alignment = AL_LEFT
        elif isinstance(val, str) and len(val) > 90:
            ws_amb.row_dimensions[r_i].height = 38

    glossario = [
        ["Protocolo", "1 lançamento de warm-up descartado + 5 repetições por configuração (mediana). Alocação e escrita em disco reportadas separadamente."],
        ["Caso padrão", "4.096 × 4.096, MAX_ITER = 1.000, Re [−2; 1], Im [−1,5; 1,5], escape |z|² > 4, precisão double."],
        ["Caso de desbalanceamento", "Vale dos cavalos-marinhos: 4.096 × 4.096, centro (−0,743643887; 0,131825904), largura 3,0×10⁻³, MAX_ITER = 5.000."],
        ["Estratégias estáticas", "2d (grade 2D, parâmetros por valor), 2d_const (parâmetros em __constant__ via cudaMemcpyToSymbol) e 1d (mapeamento linear 1D)."],
        ["Mitigação 1 (dynamic)", "Blocos persistentes distribuindo tiles 2D via atomicAdd e broadcast em memória compartilhada (__shared__ + __syncthreads())."],
        ["Mitigação 2 (warp_dyn)", "Blocos persistentes com fila dinâmica de pixels e refil no laço usando incremento atômico agregado por warp (__activemask + __shfl_sync)."],
        ["FBC em GPU (clock64)", "FBC = (ciclos_máx − ciclos_mín) / ciclos_máx medido em passe diagnóstico separado com clock64() por bloco (0 = balanceamento perfeito)."],
        ["Eficiência em GPU", "Razão Speedup / SMs (denominador explícito: número de SMs da GPU). Em Escalabilidade Forte também reporta Speedup / SMs Ativos."],
        ["Eficiência SIMT", "Razão entre iterações úteis e slots de warp ocupados (analítica nas estratégias estáticas/por tile e medida na GPU em warp_dyn)."],
    ]
    escrever_tabela(
        ws_amb, ultima_amb + 3, ["Métrica / procedimento", "Como interpretar"],
        glossario, alinhamentos=["l", "w"], autofiltro=False, altura_linha=32,
    )
    ajustar_larguras(ws_amb, [32, 92])

    # 9. ABA GRÁFICOS
    preencher_graficos(ws_graf, grupos, casos_forte, mapa_cmp, ultima_resumo, ultima_forte)

    destino.parent.mkdir(parents=True, exist_ok=True)
    temporario = destino.with_suffix(".tmp.xlsx")
    wb.save(temporario)
    temporario.replace(destino)


def carregar_dados_csv(pasta_csv, pasta_omp=None, pasta_mpi=None):
    """Constrói a estrutura `dados` a partir dos CSVs resumidos de Results/CUDA/CSV."""
    def ler(caminho):
        if not caminho or not caminho.is_file():
            return []
        with caminho.open("r", newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))

    env_map = {r["parametro"]: r["valor"] for r in ler(pasta_csv / "ambiente_cuda.csv")}
    sms = int(env_map.get("Numero de SMs", 20))
    max_th_sm = int(env_map.get("Max Threads/SM (GPU)", 1536))
    vram_tot = int(float(env_map.get("VRAM Total (MB)", 0)) * 1024 * 1024)
    vram_liv = int(float(env_map.get("VRAM Livre Inicial (MB)", 0)) * 1024 * 1024)

    ambiente = {
        "SMs": sms,
        "GPU": env_map.get("GPU", ""),
        "Compute capability": env_map.get("Compute Capability", ""),
        "Warp": int(env_map.get("Tamanho do Warp", 32)),
        "VRAM total (bytes)": vram_tot,
        "VRAM livre (bytes)": vram_liv,
        "Max threads/bloco": int(env_map.get("Max Threads/Bloco (GPU)", 1024)),
        "Max threads/SM": max_th_sm,
        "Max threads/bloco kernel": int(env_map.get("Max Threads/Bloco (Kernel 2D)", 1024)),
        "CPU": env_map.get("CPU Host", ""),
        "RAM host (bytes)": env_map.get("RAM Host", ""),
        "Threads lógicas do host": int(env_map.get("Threads Logicas Host", 12)),
        "Sistema operacional": env_map.get("Sistema Operacional", ""),
        "Python": env_map.get("Python", ""),
        "Driver NVIDIA (nvidia-smi)": env_map.get("Driver NVIDIA", ""),
        "nvcc / CUDA Toolkit": env_map.get("CUDA Toolkit (nvcc)", ""),
        "Compilador host": env_map.get("Compilador Host (gcc)", ""),
        "Flags de compilação": env_map.get("Flags NVCC", ""),
        "Commit de referência": env_map.get("Commit Git", ""),
    }

    seriais_map = {}
    casos = []

    def reg_serial(modo, lado, tempo_s):
        sid = f"S-{modo}-{lado}"
        if sid not in seriais_map:
            seriais_map[sid] = {
                "id": sid, "grupo": "Serial", "modo": modo, "n": lado,
                "medicoes": [[1, float(tempo_s) * 1000.0]],
            }
        return sid

    for arq, prefixo, grupo, modo in (
        ("resumo_estrategia_bloco.csv", "B", "Blocos", "normal"),
        ("resumo_desbalanceamento.csv", "Z", "Zoom", "desbalanceamento"),
    ):
        for r in ler(pasta_csv / arq):
            bx, by = int(r["block_x"]), int(r["block_y"])
            lado = 4096
            sid = reg_serial(modo, lado, r["tempo_serial"])
            gx = (lado + bx - 1) // bx if by > 1 else (lado * lado + bx - 1) // bx
            gy = (lado + by - 1) // by if by > 1 else 1
            casos.append({
                "id": f"{prefixo}-{r['strategy']}-{r['block']}",
                "grupo": grupo, "estrategia": r["strategy"], "n": lado, "modo": modo,
                "bx": bx, "by": by, "status": APROVADA, "observacao": "", "serial_id": sid,
                "alocacao": float(r["alloc_time"]) * 1000.0,
                "medicoes": [[1, float(r["tempo"]) * 1000.0, float(r["kernel_time"]) * 1000.0,
                              float(r["h2d_time"]) * 1000.0, float(r["d2h_time"]) * 1000.0]],
                "grade": [gx, gy, int(r["total_blocks"]), int(r["launched_blocks"]),
                          int(r["active_blocks_per_sm"]), int(r["num_regs"]), int(r["shared_mem_bytes"])],
                "carga": [int(float(r["cycles_min"])), float(r["cycles_avg"]), int(float(r["cycles_max"])),
                          float(r["warp_eff_pct"]) / 100.0, float(r["iter_fbc"])],
            })

    for r in ler(pasta_csv / "resumo_escalabilidade_fraca.csv"):
        lado = int(r["resolucao"])
        bx, by = map(int, r["block"].split("x"))
        sid = reg_serial("normal", lado, r["tempo_serial"])
        gx, gy = (lado + bx - 1) // bx, (lado + by - 1) // by
        casos.append({
            "id": f"R-{lado}", "grupo": "Resolução", "estrategia": r["strategy"],
            "n": lado, "modo": "normal", "bx": bx, "by": by,
            "status": APROVADA, "observacao": "", "serial_id": sid,
            "alocacao": float(r["alloc_time"]) * 1000.0,
            "medicoes": [[1, float(r["tempo"]) * 1000.0, float(r["kernel_time"]) * 1000.0,
                          float(r["h2d_time"]) * 1000.0, float(r["d2h_time"]) * 1000.0]],
            "grade": [gx, gy, gx * gy, gx * gy, 16, 29, 0],
            "carga": [None, None, None, float(r["warp_eff_pct"]) / 100.0, float(r["iter_fbc"])],
            "fbc_cache": float(r["cycles_fbc"]),
        })

    for r in ler(pasta_csv / "resumo_escalabilidade_forte.csv"):
        nb = int(r["grid_blocks"])
        partes = r["block"].split("x")
        bx, by = (int(partes[0]), int(partes[1])) if len(partes) == 2 else (int(partes[0]), 1)
        sid = reg_serial("normal", 4096, r["tempo_serial"])
        casos.append({
            "id": f"F-{r['strategy']}-{nb}", "grupo": "Escalabilidade Forte",
            "estrategia": r["strategy"], "n": 4096, "modo": "normal",
            "bx": bx, "by": by, "blocos_grid": nb,
            "status": APROVADA, "observacao": "", "serial_id": sid,
            "medicoes": [[1, float(r["tempo"]) * 1000.0, float(r["kernel_time"]) * 1000.0,
                          float(r["h2d_time"]) * 1000.0, float(r["d2h_time"]) * 1000.0]],
            "carga": [None, None, None, float(r["warp_eff_pct"]) / 100.0, None],
            "fbc_cache": float(r["cycles_fbc"]),
        })

    validacoes = []
    for idx, r in enumerate(ler(pasta_csv / "resumo_corretude.csv")):
        partes = r["block"].split("x")
        bx, by = (int(partes[0]), int(partes[1])) if len(partes) == 2 else (int(partes[0]), 1)
        prefix = "N" if r["modo"] == "normal" else "Z"
        validacoes.append({
            "id": f"V-{prefix}-{r['strategy']}",
            "grupo": "Padrão (normal)" if r["modo"] == "normal" else "Zoom (desbal.)",
            "estrategia": r["strategy"], "bx": bx, "by": by,
            "n": int(r["resolucao"]), "max_iter": int(r["max_iter"]),
            "corretude": [int(r["diff_pixels"]), int(r["max_diff"]), int(r["total_pixels"])],
            "status": normalizar_status(r["status"]),
            "disco": float(r["io_time"]) * 1000.0,
            "arquivos": "mandelbrot_cuda_matriz.bin + mandelbrot.ppm" if idx == 0 else "mandelbrot_cuda_matriz.bin",
            "observacao": "Igualdade exata com --fmad=false e -ffp-contract=off.",
        })

    raiz_results = pasta_csv.resolve().parents[1]
    omp_dir = pasta_omp or (raiz_results / "OpenMP" / "CSV")
    mpi_dir = pasta_mpi or (raiz_results / "MPI" / "CSV")
    comparacao_cpu = {
        "openmp_padrao": ler(omp_dir / "resumo_schedule_chunk.csv"),
        "openmp_zoom": ler(omp_dir / "resumo_desbalanceamento.csv"),
        "openmp_forte": ler(omp_dir / "resumo_escalabilidade_forte.csv"),
        "mpi_padrao": ler(mpi_dir / "resumo_estrategia_chunk.csv"),
        "mpi_zoom": ler(mpi_dir / "resumo_desbalanceamento.csv"),
        "mpi_forte": ler(mpi_dir / "resumo_escalabilidade_forte.csv"),
    }

    return {
        "perfil": "Oficial", "situacao": "Concluído", "inicio": "",
        "repeticoes": 5, "ambiente": ambiente,
        "seriais": list(seriais_map.values()),
        "casos": casos, "validacoes": validacoes,
        "comparacao_cpu": comparacao_cpu,
    }


def dados_modelo_vazio():
    return {
        "perfil": "Modelo", "situacao": "Aguardando coleta", "inicio": "",
        "repeticoes": 5, "ambiente": {}, "seriais": [], "casos": [],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dados", nargs="?", type=Path, help="arquivo dados_cuda.json")
    parser.add_argument("--saida", type=Path, help="caminho da planilha .xlsx de saída")
    parser.add_argument("--modelo", action="store_true", help="gera o modelo vazio em CUDA/Modelo_Resultados_CUDA.xlsx")
    parser.add_argument("--from-csv", type=Path, help="pasta com CSVs resumidos (ex.: Results/CUDA/CSV)")
    args = parser.parse_args()

    if args.modelo:
        destino = args.saida or MODELO
        preencher_planilha(dados_modelo_vazio(), destino)
        print(f"Modelo Excel atualizado em: {destino}")
        return

    if args.from_csv:
        dados = carregar_dados_csv(args.from_csv)
        destino = args.saida or args.from_csv.resolve().parent / "Resultados_Mandelbrot_CUDA.xlsx"
        preencher_planilha(dados, destino)
        print(f"Planilha gerada a partir de CSVs em: {destino}")
        return

    if not args.dados:
        parser.error("Informe o caminho de dados_cuda.json, --from-csv ou --modelo.")

    with args.dados.open(encoding="utf-8") as entrada:
        dados = json.load(entrada)
    destino = args.saida or args.dados.with_name("Resultados_Mandelbrot_CUDA.xlsx")
    preencher_planilha(dados, destino)
    print(f"Planilha gerada em: {destino}")


if __name__ == "__main__":
    main()
