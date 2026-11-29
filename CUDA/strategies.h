// Guarda de inclusão para evitar redefinições deste cabeçalho.
#ifndef CUDA_STRATEGIES_H
#define CUDA_STRATEGIES_H

// Evita que cabeçalhos do Windows definam macros min/max em conflito com std::min/std::max.
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <cuda_runtime.h>

#include <vector>

#include "../Common/mandelbrot.h"

enum Estrategia
{
    ESTRAT_2D = 0,
    ESTRAT_2D_CONST = 1,
    ESTRAT_1D = 2,
    ESTRAT_DYNAMIC = 3,
    ESTRAT_WARP_DYN = 4,
};

struct InfoKernel
{
    cudaFuncAttributes atributos{};
    int limite_threads = 0;
    int residentes = 0;
    int diag_residentes = 0;
};

// Converte o nome textual da estratégia CLI para o valor correspondente do enum Estrategia.
Estrategia ler_estrategia(const char *nome);

// Indica se a estratégia utiliza organização linear 1D de blocos e grade.
bool estrategia_1d(Estrategia e);

// Indica se a estratégia usa blocos persistentes com distribuição dinâmica via contador atômico.
bool estrategia_dinamica(Estrategia e);

// Copia os parâmetros do conjunto para a memória constante da GPU (estratégia 2d_const).
void carregar_parametros_constantes(const MandelbrotParams &p);

// Seleciona o par de kernels correspondente à estratégia e retorna seus atributos e ocupação.
InfoKernel consultar_info_estrategia(Estrategia estrategia, int threads_por_bloco);

// Despacha o lançamento do kernel de produção adequado à estratégia escolhida.
void lancar_producao(Estrategia estrategia, const MandelbrotParams &p,
                     dim3 grade, dim3 bloco, unsigned int blocos_lancados,
                     int *matriz_gpu, unsigned int *contador_gpu);

// Executa o passe diagnóstico separado para medir ciclos por bloco (clock64), eficiência SIMT e FBC de iterações.
void diagnosticar_carga(Estrategia estrategia, const MandelbrotParams &p,
                        dim3 grade, dim3 bloco, unsigned int blocos_lancados,
                        int diag_residentes, int num_sms, int *matriz_gpu,
                        unsigned int *contador_gpu, const std::vector<int> &matriz, int warp);

#endif
