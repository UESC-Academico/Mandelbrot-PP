# Mandelbrot com CUDA — Etapa 3

**Disciplina:** DEC107 — Processamento Paralelo  
**Instituição:** Universidade Estadual de Santa Cruz (UESC)  
**Semestre:** 2026.2

## 1. Sobre o projeto

Este projeto implementa a geração do Conjunto de Mandelbrot utilizando CUDA, como parte da terceira etapa do trabalho desenvolvido na disciplina de Processamento Paralelo.

O objetivo é explorar o processamento paralelo em GPUs, avaliando o desempenho do algoritmo, a hierarquia de memória CUDA, a influência das configurações de blocos e grades, a escalabilidade forte e por resolução, o balanceamento de carga e estratégias de mitigação da divergência de warps.

A implementação utiliza o método *escape-time* em precisão `double`, no qual cada pixel é associado a um ponto do plano complexo e recebe o número de iterações até atingir a condição de escape (`|z|² > 4`) ou `MAX_ITER`.

### Estratégias CUDA implementadas

O executável `CUDA/mandelbrot_cuda.cu` implementa cinco estratégias de mapeamento e mitigação:

| Estratégia | Hierarquia / Mecanismo | Descrição |
|---|---|---|
| `2d` | Registradores + memória global | Grade 2D estática, uma thread por pixel, parâmetros passados por valor ao kernel. |
| `2d_const` | Memória constante (`__constant__`) | Grade 2D estática com parâmetros `MandelbrotParams` transferidos via `cudaMemcpyToSymbol`. |
| `1d` | Grade 1D linear | Mapeamento linear `idx = blockIdx.x * blockDim.x + threadIdx.x` sobre todos os pixels. |
| `dynamic` | `atomicAdd` + `__shared__` | **Mitigação 1:** blocos persistentes distribuindo ladrilhos 2D dinamicamente, com broadcast do índice via memória compartilhada e `__syncthreads()`. |
| `warp_dyn` | `__activemask` + `__shfl_sync` | **Mitigação 2:** blocos persistentes com fila dinâmica de pixels e refil no laço usando incremento atômico agregado por warp, eliminando ociosidade intra-warp. |

## 2. Requisitos

Para executar a implementação CUDA, são necessários:

- GPU NVIDIA compatível com CUDA;
- CUDA Toolkit com compilador `nvcc`;
- Compilador C/C++ compatível com o CUDA Toolkit;
- Python 3;
- Bibliotecas Python especificadas em `CUDA/requirements.txt`.

Para verificar o ambiente:

```bash
nvidia-smi
nvcc --version
```

Instale as dependências Python a partir da raiz do repositório:

```bash
python -m pip install -r CUDA/requirements.txt
```

No Windows, use o **x64 Native Tools Command Prompt** de uma versão do Visual Studio compatível com o CUDA Toolkit.

## 3. Compilação e execução

O script de testes realiza automaticamente a compilação do programa CUDA e a coleta dos dados.

Todos os comandos desta seção devem ser executados na **raiz do repositório**.

### Teste rápido

Antes dos experimentos oficiais, recomenda-se executar:

```bash
python Scripts/run_benchmarks_cuda.py --rapido
```

O teste usa 259×259 pixels (e 518×518 na varredura de resolução) para validar rapidamente todas as estratégias, limites de grade e geração da planilha.

### Experimentos disponíveis

```bash
# Caso padrão (25 configurações nas 5 estratégias)
python Scripts/run_benchmarks_cuda.py --caso padrao

# Caso de desbalanceamento / zoom (25 configurações com e sem mitigação)
python Scripts/run_benchmarks_cuda.py --caso zoom

# Escalabilidade forte (varredura de blocos persistentes em 4096×4096 fixo)
python Scripts/run_benchmarks_cuda.py --caso forte

# Varredura de resolução / escalabilidade fraca (1024² até 16384²)
python Scripts/run_benchmarks_cuda.py --caso resolucao

# Bateria completa
python Scripts/run_benchmarks_cuda.py
```

Também é possível limitar a maior resolução utilizada:

```bash
python Scripts/run_benchmarks_cuda.py --max-lado 8192
```

O parâmetro `--arch` permite informar a arquitetura da GPU, por exemplo `--arch sm_86`.

<details>
<summary>Compilar e executar manualmente</summary>

No Windows, execute no terminal x64 do Visual Studio.

```console
nvcc -O3 -std=c++17 -arch=native --fmad=false -Xcompiler=/fp:strict CUDA/mandelbrot_cuda.cu CUDA/strategies.cu CUDA/io.cu CUDA/utils.cu Common/mandelbrot.c -o mandelbrot_cuda.exe
.\mandelbrot_cuda.exe serial 4096 normal 5 serial_normal.bin
.\mandelbrot_cuda.exe gpu 4096 normal 8 8 5 serial_normal.bin --estrategia 2d cuda_normal.bin cuda_normal.ppm
.\mandelbrot_cuda.exe serial 4096 desbalanceamento 5 serial_zoom.bin
.\mandelbrot_cuda.exe gpu 4096 desbalanceamento 64 1 5 serial_zoom.bin --estrategia warp_dyn
.\mandelbrot_cuda.exe gpu 4096 normal 8 8 5 serial_normal.bin --estrategia dynamic --blocos-grid 20
```

No Linux, use `-Xcompiler=-ffp-contract=off -o mandelbrot_cuda` na compilação, no lugar da opção do MSVC e da saída `.exe`. Execute com `./mandelbrot_cuda` e os mesmos argumentos. As opções `--estrategia` (`2d`, `2d_const`, `1d`, `dynamic`, `warp_dyn`) e `--blocos-grid K` são opcionais (padrão: `2d` com grade automática).

</details>

## 4. Configurações experimentais

### Caso padrão

| Parâmetro | Valor |
|---|---|
| Resolução | 4096×4096 |
| Intervalo real | [-2, 1] |
| Intervalo imaginário | [-1,5; 1,5] |
| MAX_ITER | 1000 |
| Precisão | `double` |
| Condição de escape | \|z\|² > 4 |

São avaliadas 25 configurações nas cinco estratégias (conforme a compatibilidade da GPU):

- `2d`: `8×8`, `16×8`, `16×16`, `32×8`, `8×32`, `32×16`, `32×32`;
- `2d_const`: `8×8`, `16×16`, `32×8`, `32×32`;
- `1d`: `64`, `128`, `256`, `512`, `1024`;
- `dynamic`: `8×8`, `16×16`, `32×8`, `32×32`;
- `warp_dyn`: `64`, `128`, `256`, `512`, `1024`.

### Caso de desbalanceamento

O experimento utiliza uma região ampliada do Conjunto de Mandelbrot conhecida como *vale dos cavalos-marinhos*, avaliando as mesmas 25 configurações com e sem mitigação de divergência:

| Parâmetro | Valor |
|---|---|
| Resolução | 4096×4096 |
| Centro real | -0,743643887 |
| Centro imaginário | 0,131825904 |
| Largura | 0,003 |
| MAX_ITER | 5000 |

### Escalabilidade forte

Mantém a entrada padrão fixa em `4096×4096` (`MAX_ITER = 1000`) e varia o número de blocos persistentes lançados no grid (`1, 2, 4, ..., SMs, 2×SMs, 4×SMs`) para `dynamic (8×8)` e `warp_dyn (256)`, permitindo observar o escalonamento de SMs ativos e o ganho por ocultação de latência acima de 1 bloco/SM.

### Variação da resolução (escalabilidade fraca)

Avalia `1024×1024`, `2048×2048`, `4096×4096`, `8192×8192` e `16384×16384` em uma única GPU com `2d (8×8)`, respeitando a VRAM livre disponível (com reserva de segurança de 64 MiB).

## 5. Validação de corretude

O programa compara integralmente a matriz de contagens da GPU com a referência sequencial (com FMA desabilitado em host e device para garantir reprodutibilidade numérica). A planilha registra três estados conforme a Seção 5.5:

- **Aprovada (exata)**: matrizes 100% idênticas.
- **Aprovada (tolerância)**: diferença de até 1 iteração em até 0,01% dos pixels.
- **Reprovada**: divergência acima do limite permitido.

## 6. Métricas de desempenho

| Métrica | Descrição |
|---|---|
| Tempo de alocação | Alocação na GPU (`cudaMalloc`), reportada separadamente |
| Transferência H2D | `cudaMemcpyToSymbol` (`2d_const`) e `cudaMemset` (`dynamic`/`warp_dyn`), medida com `cudaEvent` |
| Tempo do kernel | Execução do kernel na GPU com `cudaEvent` + `cudaDeviceSynchronize` |
| Transferência D2H | Cópia da matriz da GPU para a RAM (`cudaMemcpy`), medida com `cudaEvent` |
| Tempo total medido | `H2D + Kernel + D2H`, sem incluir alocação inicial nem gravação em disco |
| Tempo de gravação | Escrita dos arquivos `.bin` e `.ppm`, reportada separadamente |
| Speedup Total / Kernel | Relação entre o tempo sequencial e o tempo CUDA total ou apenas do kernel |
| Eficiência / SM | `Speedup / SMs` (denominador explícito: número de SMs da GPU; na escalabilidade forte também reporta `Speedup / SMs Ativos`) |
| FBC (`clock64()`) | `(ciclos_máx − ciclos_mín) / ciclos_máx` em passe diagnóstico separado, limitado aos blocos residentes do kernel diagnóstico para evitar blocos ociosos de 2ª onda |
| FBC Iter. (tile) | FBC analítico de iterações por bloco/tile |
| Eficiência SIMT | Aproveitamento médio de lanes por warp (analítico nas estratégias estáticas/por tile e medido diretamente na GPU em `warp_dyn`) |

Cada configuração executa **1 aquecimento descartado + 5 repetições**, resumidas pela **mediana**.

## 7. Resultados, planilha e gráficos

Cada execução grava os resultados em uma subpasta própria de `Results/CUDA/`:

| Arquivo | Conteúdo |
|---|---|
| `Resultados_Mandelbrot_CUDA.xlsx` | Planilha completa (abas `Resumo`, `Validação`, `Grade e carga`, `Escalabilidade Forte`, `Medições`, `Comparação`, `OpenMP e MPI`, `Ambiente`, `Gráficos`) |
| `medicoes_cuda.csv` | Medições individuais das 5 repetições |
| `dados_cuda.json` | Dados estruturados dos experimentos e metadados do ambiente |
| Arquivos `.bin` / `.ppm` | Matrizes de contagens e imagens geradas |

Quando existem resultados em `Results/OpenMP/CSV/` e `Results/MPI/CSV/`, eles são importados automaticamente na bateria oficial para popular as abas `Comparação` e `OpenMP e MPI`.

O [modelo Excel](Modelo_Resultados_CUDA.xlsx) mostra o layout das abas antes da coleta e pode ser regenerado com `python Scripts/planilha_cuda.py --modelo`.

Para recriar a planilha a partir de um arquivo JSON (ou de CSVs resumidos):

```bash
python Scripts/planilha_cuda.py "Results/CUDA/DATA-HORA/dados_cuda.json"
python Scripts/planilha_cuda.py --from-csv "Results/CUDA/CSV"
```

### Exportar gráficos e tabelas

Após gerar a planilha, execute:

```bash
python Scripts/plot_cuda.py "Results/CUDA/DATA-HORA/Resultados_Mandelbrot_CUDA.xlsx"
```

O script cria `Relatorio_CUDA/` ao lado da planilha com `Graphs/` (PNG 300 dpi + PGFPlots `.tex`) e `Tables/` (PNG + LaTeX `booktabs`), cobrindo `Blocos`, `Zoom`, `Resolução`, `Escalabilidade Forte`, comparação entre estratégias e `Comparação` entre paradigmas.

Para definir uma pasta de saída personalizada:

```bash
python Scripts/plot_cuda.py "CAMINHO/Resultados_Mandelbrot_CUDA.xlsx" --saida "CAMINHO/Relatorio_CUDA"
```

### Usar no Overleaf

Adicione ao preâmbulo:

```latex
\usepackage{pgfplots}
\pgfplotsset{compat=1.18}
\usepackage{booktabs}
```

## 8. Organização dos arquivos

```text
Mandelbrot-PP/
├── Common/
│   └── Código compartilhado e referência sequencial
├── CUDA/
│   ├── mandelbrot_cuda.cu
│   ├── strategies.cu
│   ├── strategies.h
│   ├── io.cu
│   ├── io.h
│   ├── utils.cu
│   ├── utils.h
│   ├── Modelo_Resultados_CUDA.xlsx
│   ├── requirements.txt
│   └── README.md
├── Scripts/
│   ├── run_benchmarks_cuda.py
│   ├── planilha_cuda.py
│   └── plot_cuda.py
└── Results/
    └── CUDA/
        └── Resultados dos experimentos
```

## 9. Referências

- NVIDIA. [CUDA C++ Programming Guide](https://docs.nvidia.com/cuda/cuda-c-programming-guide/).
- NVIDIA. [CUDA C++ Best Practices Guide](https://docs.nvidia.com/cuda/cuda-c-best-practices-guide/).
- NVIDIA. [CUDA Compiler Driver — NVCC](https://docs.nvidia.com/cuda/cuda-compiler-driver-nvcc/).
- VALERO ORELLANA, Esbel Tomás. *Programação para GPGPUs com CUDA — Partes I e II*. Material didático da disciplina DEC107, UESC, 2026.

---

## Transparência sobre o uso de inteligência artificial

Ferramentas de inteligência artificial auxiliaram na elaboração e revisão do código, na organização dos experimentos e na documentação.

Os integrantes são responsáveis pela compreensão, verificação, execução e validação dos resultados apresentados, conforme as orientações da disciplina.
