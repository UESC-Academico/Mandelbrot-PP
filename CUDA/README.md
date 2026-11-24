# Mandelbrot com CUDA — Etapa 3

**Disciplina:** DEC107 — Processamento Paralelo  
**Instituição:** Universidade Estadual de Santa Cruz (UESC)  
**Semestre:** 2026.2

## 1. Sobre o projeto

Este projeto implementa a geração do Conjunto de Mandelbrot utilizando CUDA, como parte da terceira etapa do trabalho desenvolvido na disciplina de Processamento Paralelo.

O objetivo é explorar o processamento paralelo em GPUs, avaliando o desempenho do algoritmo, a influência das configurações de blocos e grades, o balanceamento de carga e o impacto da divergência de warps.

A implementação utiliza o método *escape-time*, no qual cada pixel é associado a um ponto do plano complexo e recebe um valor correspondente à quantidade de iterações necessárias para atingir a condição de escape.

### Implementação CUDA

O algoritmo utiliza **uma thread por pixel**, organizada em blocos e grades bidimensionais.

Cada thread:

1. Calcula suas coordenadas utilizando `blockIdx`, `blockDim` e `threadIdx`.
2. Verifica se as coordenadas pertencem à imagem.
3. Executa o cálculo do escape-time utilizando precisão `double`.
4. Armazena o resultado na matriz de contagens.

Os pixels são calculados independentemente, permitindo a distribuição do trabalho entre as threads da GPU.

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

O script de testes realiza automaticamente a compilação do programa CUDA.

Todos os comandos desta seção devem ser executados na **raiz do repositório**.

### Teste rápido

Antes dos experimentos oficiais, recomenda-se executar:

```bash
python Scripts/run_benchmarks_cuda.py --rapido
```

O teste usa 259×259 pixels para verificar os limites da grade. A varredura de resolução também testa 518×518 pixels.

### Experimentos disponíveis

```bash
# Caso padrão
python Scripts/run_benchmarks_cuda.py --caso padrao

# Caso de desbalanceamento
python Scripts/run_benchmarks_cuda.py --caso zoom

# Varredura de resolução
python Scripts/run_benchmarks_cuda.py --caso resolucao

# Bateria completa
python Scripts/run_benchmarks_cuda.py
```

Também é possível limitar a maior resolução utilizada:

```bash
python Scripts/run_benchmarks_cuda.py --max-lado 8192
```

O parâmetro `--arch` permite informar a arquitetura da GPU, por exemplo `--arch sm_75`.

<details>
<summary>Compilar e executar manualmente</summary>

No Windows, execute no terminal x64 do Visual Studio.

```console
nvcc -O3 -std=c++17 -arch=native --fmad=false -Xcompiler=/fp:strict CUDA/mandelbrot_cuda.cu Common/mandelbrot.c -o mandelbrot_cuda.exe
.\mandelbrot_cuda.exe serial 4096 normal 5 serial_normal.bin
.\mandelbrot_cuda.exe gpu 4096 normal 16 16 5 serial_normal.bin cuda_normal.bin cuda_normal.ppm
.\mandelbrot_cuda.exe serial 4096 desbalanceamento 5 serial_zoom.bin
.\mandelbrot_cuda.exe gpu 4096 desbalanceamento 32 8 5 serial_zoom.bin cuda_zoom.bin cuda_zoom.ppm
```

No Linux, use `-Xcompiler=-ffp-contract=off -o mandelbrot_cuda` na compilação, no lugar da opção do MSVC e da saída `.exe`. Execute com `./mandelbrot_cuda` e os mesmos argumentos. Os números depois da região indicam as dimensões do bloco (`BX BY`), seguidas do número de repetições. No modo serial, informe apenas o número de repetições e o caminho da referência.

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

São avaliadas quatro configurações de blocos CUDA, conforme a compatibilidade da GPU:

- 8×8 — 64 threads;
- 16×16 — 256 threads;
- 32×8 — 256 threads;
- 32×32 — 1024 threads.

A grade é calculada automaticamente para cobrir todos os pixels da imagem.

### Caso de desbalanceamento

O experimento utiliza uma região ampliada do Conjunto de Mandelbrot, conhecida como *vale dos cavalos-marinhos*.

| Parâmetro | Valor |
|---|---|
| Resolução | 4096×4096 |
| Centro real | -0,743643887 |
| Centro imaginário | 0,131825904 |
| Largura | 0,003 |
| MAX_ITER | 5000 |

Compare os blocos 16×16 e 32×8 nesse cenário. Ambos têm 256 threads. Em warps de 32 threads, o primeiro formato agrupa pixels de duas linhas e o segundo agrupa pixels de uma linha. Isso permite observar se o agrupamento muda o tempo do kernel e a atividade SIMT estimada.

### Variação da resolução

São utilizadas as seguintes resoluções:

- 4096×4096;
- 8192×8192;
- 16384×16384.

Os testes utilizam uma única GPU e avaliam o comportamento do programa conforme o tamanho do problema aumenta.

A varredura mede o efeito de aumentar a resolução com uma GPU fixa, usando bloco 32×8. Para medir escalabilidade forte convencional, seria preciso variar o número de GPUs comparáveis mantendo o tamanho total. Na escalabilidade fraca convencional, o tamanho por GPU ficaria aproximadamente constante.

## 5. Validação de corretude

O programa compara a matriz de contagens da GPU com a referência sequencial. A planilha registra três estados.

- **Aprovada (exata)** indica matrizes idênticas.
- **Aprovada (tolerância)** indica diferença de até uma iteração em até 0,01% dos pixels. 
- **Reprovada** indica divergência acima do limite do enunciado.

Os dois estados de aprovação entram nas métricas, nas tabelas e nos gráficos. O benchmark retorna erro se houver uma configuração reprovada.

## 6. Métricas de desempenho

Os experimentos registram:

| Métrica | Descrição |
|---|---|
| Tempo do kernel | Tempo de execução do cálculo na GPU |
| Transferência D2H | Tempo de cópia da matriz da GPU para a RAM do computador |
| Tempo total medido | Tempo de lançamento, sincronização e cópia, sem incluir a alocação inicial |
| Tempo de gravação | Tempo necessário para salvar os arquivos |
| Speedup | Relação entre o tempo sequencial e o tempo CUDA |
| FBC | Indicador de desbalanceamento entre os blocos |
| Atividade SIMT estimada | Estimativa de aproveitamento das iterações nos warps |

O tempo do kernel é medido com eventos CUDA. Cada configuração tem um aquecimento descartado e cinco repetições. A planilha resume cada tempo pela mediana.

H2D é o sentido da RAM para a GPU. A coluna fica em branco porque a matriz é criada na GPU e os parâmetros seguem no lançamento do kernel.

Um lançamento separado mede os ciclos por bloco com `clock64()`. O FBC é `(ciclos máximos − ciclos mínimos) / ciclos máximos`. A atividade SIMT é uma estimativa baseada nas contagens de iterações dos pixels.

A coluna **Speedup / SM** divide o speedup pelo número de multiprocessadores da GPU. É uma razão descritiva. Nas etapas OpenMP e MPI, os denominadores são threads e processos, respectivamente.

## 7. Resultados, planilha e gráficos

Cada execução grava os resultados em uma subpasta própria de `Results/CUDA/`.

Os principais arquivos produzidos são:

| Arquivo | Conteúdo |
|---|---|
| `Resultados_Mandelbrot_CUDA.xlsx` | Planilha com resultados e métricas |
| `medicoes_cuda.csv` | Medições experimentais |
| `dados_cuda.json` | Dados estruturados dos experimentos |
| Arquivos `.bin` | Matrizes de contagens |
| Arquivos `.ppm` | Imagens do Mandelbrot |

A planilha tem abas de resumo, validação, medições, ambiente, carga, comparação e gráficos. O [modelo Excel](Modelo_Resultados_CUDA.xlsx) mostra as abas antes da coleta.

Na bateria padrão, os arquivos `.bin` e `.ppm` são gerados para o caso padrão e o zoom com bloco 16×16, quando aprovados.

Para recriar a planilha a partir de um arquivo JSON:

```bash
python Scripts/planilha_cuda.py "Results/CUDA/DATA-HORA/dados_cuda.json"
```

Substitua `DATA-HORA` pelo nome da pasta gerada na execução. O mesmo comando aplica a classificação atual aos resultados já coletados.

### Exportar gráficos e tabelas

O projeto possui um script para gerar automaticamente os gráficos e as tabelas utilizados no relatório.

Após gerar a planilha, execute:

```bash
python Scripts/plot_cuda.py "Results/CUDA/DATA-HORA/Resultados_Mandelbrot_CUDA.xlsx"
```

O script cria `Relatorio_CUDA/` ao lado da planilha e organiza os arquivos em duas pastas.

```text
Relatorio_CUDA/
├── Graphs/
│   ├── arquivos .png
│   └── arquivos .tex
└── Tables/
    ├── arquivos .png
    └── arquivos .tex
```

Os gráficos saem em PNG a 300 dpi e em LaTeX (PGFPlots). As tabelas saem em PNG e em LaTeX com `booktabs`.

Para definir uma pasta de saída personalizada:

```bash
python Scripts/plot_cuda.py "CAMINHO/Resultados_Mandelbrot_CUDA.xlsx" --saida "CAMINHO/Relatorio_CUDA"
```

### Usar no Overleaf

Para inserir os gráficos e tabelas em LaTeX, adicione ao preâmbulo:

```latex
\usepackage{pgfplots}
\pgfplotsset{compat=1.18}
\usepackage{booktabs}
```

Exemplo de gráfico:

```latex
\begin{figure}[ht]
    \centering
    \input{Graphs/fig_blocos_tempo.tex}
    \caption{Tempo de execução por configuração de bloco.}
\end{figure}
```

Exemplo de tabela:

```latex
\begin{table}[ht]
    \centering
    \caption{Resultados dos experimentos CUDA.}
    \input{Tables/tabela_blocos.tex}
\end{table}
```

## 8. Organização dos arquivos

Os principais componentes utilizados nesta etapa são:

```text
Mandelbrot-PP/
├── Common/
│   └── Código compartilhado e referência sequencial
├── CUDA/
│   ├── mandelbrot_cuda.cu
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

A pasta `Results/CUDA/` é criada durante a execução dos testes.

## 9. Referências

- NVIDIA. [CUDA C++ Programming Guide](https://docs.nvidia.com/cuda/cuda-c-programming-guide/).
- NVIDIA. [CUDA C++ Best Practices Guide](https://docs.nvidia.com/cuda/cuda-c-best-practices-guide/).
- NVIDIA. [CUDA Compiler Driver — NVCC](https://docs.nvidia.com/cuda/cuda-compiler-driver-nvcc/).
- VALERO ORELLANA, Esbel Tomás. *Programação para GPGPUs com CUDA — Partes I e II*. Material didático da disciplina DEC107, UESC, 2026.

---

## Transparência sobre o uso de inteligência artificial

O ChatGPT auxiliou na elaboração e revisão do código, na organização dos experimentos e na documentação.

Os integrantes são responsáveis pela compreensão, verificação, execução e validação dos resultados apresentados, conforme as orientações da disciplina.
