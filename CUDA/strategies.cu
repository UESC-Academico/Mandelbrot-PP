#include "strategies.h"
#include "utils.h"

#include <algorithm>
#include <cstdio>
#include <cstring>
#include <utility>

// Memória constante na GPU para a estratégia 2d_const (cache dedicada read-only).
__constant__ MandelbrotParams c_params;

// Converte o nome textual da estratégia CLI para o valor correspondente do enum Estrategia.
Estrategia ler_estrategia(const char *nome)
{
    if (std::strcmp(nome, "2d") == 0)
    {
        return ESTRAT_2D;
    }

    if (std::strcmp(nome, "2d_const") == 0)
    {
        return ESTRAT_2D_CONST;
    }

    if (std::strcmp(nome, "1d") == 0)
    {
        return ESTRAT_1D;
    }

    if (std::strcmp(nome, "dynamic") == 0)
    {
        return ESTRAT_DYNAMIC;
    }

    if (std::strcmp(nome, "warp_dyn") == 0)
    {
        return ESTRAT_WARP_DYN;
    }

    falhar("Estrategia invalida. Use: 2d, 2d_const, 1d, dynamic ou warp_dyn.");
    return ESTRAT_2D;
}

// Indica se a estratégia utiliza organização linear 1D de blocos e grade.
bool estrategia_1d(Estrategia e)
{
    return e == ESTRAT_1D || e == ESTRAT_WARP_DYN;
}

// Indica se a estratégia usa blocos persistentes com distribuição dinâmica via contador atômico.
bool estrategia_dinamica(Estrategia e)
{
    return e == ESTRAT_DYNAMIC || e == ESTRAT_WARP_DYN;
}

// Copia os parâmetros do conjunto para a memória constante da GPU (estratégia 2d_const).
void carregar_parametros_constantes(const MandelbrotParams &p)
{
    CUDA(cudaMemcpyToSymbol(c_params, &p, sizeof(MandelbrotParams), 0, cudaMemcpyHostToDevice));
}

// Calcula o número de iterações (escape-time) do pixel (x, y) na mesma ordem do serial (sem FMA).
__device__ __forceinline__ static int escape_time(int x, int y, const MandelbrotParams &p)
{
    const double c_real = p.re_min + ((p.re_max - p.re_min) * x) / (p.width - 1.0);
    const double c_imag = p.im_min + ((p.im_max - p.im_min) * y) / (p.height - 1.0);
    double real = 0.0;
    double imag = 0.0;
    double real2 = 0.0;
    double imag2 = 0.0;
    int n = 0;

    while (real2 + imag2 <= 4.0 && n < p.max_iter)
    {
        imag = 2.0 * real * imag + c_imag;
        real = real2 - imag2 + c_real;
        real2 = real * real;
        imag2 = imag * imag;
        ++n;
    }

    return n;
}

// Incremento atômico agregado por warp: uma única thread líder atualiza `contador` e distribui via __shfl_sync.
__device__ __forceinline__ static unsigned int warp_atomic_inc(unsigned int *contador)
{
    const unsigned int mask = __activemask();
    const int lider = __ffs(mask) - 1;
    const int lane = static_cast<int>(threadIdx.x) & 31;
    const int pos = __popc(mask & ((1U << lane) - 1U));
    unsigned int base = 0U;

    if (lane == lider)
    {
        base = atomicAdd(contador, static_cast<unsigned int>(__popc(mask)));
    }

    base = __shfl_sync(mask, base, lider);
    return base + static_cast<unsigned int>(pos);
}

// Mapeamento estático 2D: calcula um pixel (x, y) por thread usando parâmetros passados por valor.
__device__ static void trabalho_2d(const MandelbrotParams &p, int *matriz)
{
    const int x = blockIdx.x * blockDim.x + threadIdx.x;
    const int y = blockIdx.y * blockDim.y + threadIdx.y;

    if (x < p.width && y < p.height)
    {
        matriz[static_cast<size_t>(y) * p.width + x] = escape_time(x, y, p);
    }
}

// Mapeamento estático 1D: converte o índice linear da thread para (x, y) e calcula o pixel correspondente.
__device__ static void trabalho_1d(const MandelbrotParams &p, int *matriz)
{
    const size_t idx = static_cast<size_t>(blockIdx.x) * blockDim.x + threadIdx.x;
    const size_t total = static_cast<size_t>(p.width) * p.height;

    if (idx < total)
    {
        const int x = static_cast<int>(idx % static_cast<size_t>(p.width));
        const int y = static_cast<int>(idx / static_cast<size_t>(p.width));
        matriz[idx] = escape_time(x, y, p);
    }
}

// Mapeamento estático 2D lendo os parâmetros diretamente da memória constante (`c_params`).
__device__ static void trabalho_2d_const(int *matriz)
{
    const int x = blockIdx.x * blockDim.x + threadIdx.x;
    const int y = blockIdx.y * blockDim.y + threadIdx.y;

    if (x < c_params.width && y < c_params.height)
    {
        matriz[static_cast<size_t>(y) * c_params.width + x] = escape_time(x, y, c_params);
    }
}

// Mitigação 1: blocos persistentes distribuindo tiles 2D via atomicAdd + __shared__.
__device__ static void trabalho_dynamic(const MandelbrotParams &p, int *matriz,
                                        unsigned int *proximo_tile, int tiles_x,
                                        unsigned int total_tiles)
{
    __shared__ unsigned int tile_compartilhado;
    const bool primeira = threadIdx.x == 0 && threadIdx.y == 0;

    for (;;)
    {
        if (primeira)
        {
            tile_compartilhado = atomicAdd(proximo_tile, 1U);
        }

        __syncthreads();
        const unsigned int tile_id = tile_compartilhado;

        if (tile_id >= total_tiles)
        {
            break;
        }

        const int tx = static_cast<int>(tile_id % static_cast<unsigned int>(tiles_x));
        const int ty = static_cast<int>(tile_id / static_cast<unsigned int>(tiles_x));
        const int x = tx * blockDim.x + threadIdx.x;
        const int y = ty * blockDim.y + threadIdx.y;

        if (x < p.width && y < p.height)
        {
            matriz[static_cast<size_t>(y) * p.width + x] = escape_time(x, y, p);
        }

        __syncthreads();
    }
}

// Mitigação 2: blocos persistentes com fila dinâmica de pixels e refil no laço.
template <bool MedirWarp>
__device__ __forceinline__ static void trabalho_warp_dyn(const MandelbrotParams &p, int *matriz,
                                                         unsigned int *proximo_pixel,
                                                         unsigned long long *contadores_warp)
{
    const size_t total = static_cast<size_t>(p.width) * p.height;
    unsigned long long uteis_locais = 0ULL;
    unsigned long long slots_locais = 0ULL;

    unsigned int idx = warp_atomic_inc(proximo_pixel);
    if (static_cast<size_t>(idx) < total)
    {
        int x = static_cast<int>(idx % static_cast<unsigned int>(p.width));
        int y = static_cast<int>(idx / static_cast<unsigned int>(p.width));
        double c_real = p.re_min + ((p.re_max - p.re_min) * x) / (p.width - 1.0);
        double c_imag = p.im_min + ((p.im_max - p.im_min) * y) / (p.height - 1.0);
        double real = 0.0;
        double imag = 0.0;
        double real2 = 0.0;
        double imag2 = 0.0;
        int n = 0;

        for (;;)
        {
            if constexpr (MedirWarp)
            {
                const unsigned int ativos = __activemask();
                const int lane = static_cast<int>(threadIdx.x) & 31;
                if (lane == (__ffs(ativos) - 1))
                {
                    uteis_locais += static_cast<unsigned long long>(__popc(ativos));
                    slots_locais += 32ULL;
                }
            }

            if (real2 + imag2 <= 4.0 && n < p.max_iter)
            {
                imag = 2.0 * real * imag + c_imag;
                real = real2 - imag2 + c_real;
                real2 = real * real;
                imag2 = imag * imag;
                ++n;
            }

            if (!(real2 + imag2 <= 4.0) || n >= p.max_iter)
            {
                matriz[idx] = n;
                idx = warp_atomic_inc(proximo_pixel);

                if (static_cast<size_t>(idx) >= total)
                {
                    break;
                }

                x = static_cast<int>(idx % static_cast<unsigned int>(p.width));
                y = static_cast<int>(idx / static_cast<unsigned int>(p.width));
                c_real = p.re_min + ((p.re_max - p.re_min) * x) / (p.width - 1.0);
                c_imag = p.im_min + ((p.im_max - p.im_min) * y) / (p.height - 1.0);
                real = 0.0;
                imag = 0.0;
                real2 = 0.0;
                imag2 = 0.0;
                n = 0;
            }
        }
    }

    if constexpr (MedirWarp)
    {
        if (slots_locais > 0ULL)
        {
            atomicAdd(&contadores_warp[0], uteis_locais);
            atomicAdd(&contadores_warp[1], slots_locais);
        }
    }
}

// Kernel de produção da estratégia 2D estática.
__global__ void gerar(MandelbrotParams p, int *matriz)
{
    trabalho_2d(p, matriz);
}

// Kernel de produção da estratégia 1D linear estática.
__global__ void gerar_1d(MandelbrotParams p, int *matriz)
{
    trabalho_1d(p, matriz);
}

// Kernel de produção da estratégia 2D com parâmetros em memória constante.
__global__ void gerar_const(int *matriz)
{
    trabalho_2d_const(matriz);
}

// Kernel de produção da estratégia dinâmica por ladrilhos (blocos persistentes + __shared__).
__global__ void gerar_dynamic(MandelbrotParams p, int *matriz, unsigned int *proximo_tile,
                              int tiles_x, unsigned int total_tiles)
{
    trabalho_dynamic(p, matriz, proximo_tile, tiles_x, total_tiles);
}

// Kernel de produção da estratégia dinâmica por pixel com refil intra-warp (sem instrumentação).
__global__ void gerar_warp_dyn(MandelbrotParams p, int *matriz, unsigned int *proximo_pixel)
{
    trabalho_warp_dyn<false>(p, matriz, proximo_pixel, nullptr);
}

// Kernel diagnóstico da estratégia 2D: registra os ciclos de clock64() gastos por cada bloco.
__global__ void medir_blocos(MandelbrotParams p, int *matriz, unsigned long long *ciclos)
{
    const bool primeira = threadIdx.x == 0 && threadIdx.y == 0;
    const unsigned long long inicio = primeira ? clock64() : 0ULL;
    __syncthreads();
    trabalho_2d(p, matriz);
    __syncthreads();

    if (primeira)
    {
        ciclos[static_cast<size_t>(blockIdx.y) * gridDim.x + blockIdx.x] = clock64() - inicio;
    }
}

// Kernel diagnóstico da estratégia 1D: registra os ciclos de clock64() gastos por cada bloco.
__global__ void medir_blocos_1d(MandelbrotParams p, int *matriz, unsigned long long *ciclos)
{
    const bool primeira = threadIdx.x == 0;
    const unsigned long long inicio = primeira ? clock64() : 0ULL;
    __syncthreads();
    trabalho_1d(p, matriz);
    __syncthreads();

    if (primeira)
    {
        ciclos[blockIdx.x] = clock64() - inicio;
    }
}

// Kernel diagnóstico da estratégia 2d_const: registra os ciclos de clock64() gastos por cada bloco.
__global__ void medir_blocos_const(int *matriz, unsigned long long *ciclos)
{
    const bool primeira = threadIdx.x == 0 && threadIdx.y == 0;
    const unsigned long long inicio = primeira ? clock64() : 0ULL;
    __syncthreads();
    trabalho_2d_const(matriz);
    __syncthreads();

    if (primeira)
    {
        ciclos[static_cast<size_t>(blockIdx.y) * gridDim.x + blockIdx.x] = clock64() - inicio;
    }
}

// Kernel diagnóstico da estratégia dynamic: registra os ciclos de clock64() de cada bloco persistente.
__global__ void medir_blocos_dynamic(MandelbrotParams p, int *matriz, unsigned int *proximo_tile,
                                     int tiles_x, unsigned int total_tiles,
                                     unsigned long long *ciclos)
{
    const bool primeira = threadIdx.x == 0 && threadIdx.y == 0;
    const unsigned long long inicio = primeira ? clock64() : 0ULL;
    __syncthreads();
    trabalho_dynamic(p, matriz, proximo_tile, tiles_x, total_tiles);
    __syncthreads();

    if (primeira)
    {
        ciclos[blockIdx.x] = clock64() - inicio;
    }
}

// Kernel diagnóstico da estratégia warp_dyn: mede ciclos por bloco via clock64() e eficiência SIMT real na GPU.
__global__ void medir_blocos_warp_dyn(MandelbrotParams p, int *matriz, unsigned int *proximo_pixel,
                                      unsigned long long *ciclos,
                                      unsigned long long *contadores_warp)
{
    const bool primeira = threadIdx.x == 0;
    const unsigned long long inicio = primeira ? clock64() : 0ULL;
    __syncthreads();
    trabalho_warp_dyn<true>(p, matriz, proximo_pixel, contadores_warp);
    __syncthreads();

    if (primeira)
    {
        ciclos[blockIdx.x] = clock64() - inicio;
    }
}

// Consulta atributos de compilação e ocupação máxima por SM para um par (produção, diagnóstico).
template <typename ProdFn, typename DiagFn>
static InfoKernel consultar_par(ProdFn prod, DiagFn diag, int threads_por_bloco)
{
    InfoKernel info{};
    cudaFuncAttributes diag_attr{};
    CUDA(cudaFuncGetAttributes(&info.atributos, prod));
    CUDA(cudaFuncGetAttributes(&diag_attr, diag));
    info.limite_threads = std::min(info.atributos.maxThreadsPerBlock, diag_attr.maxThreadsPerBlock);

    if (threads_por_bloco > 0 && threads_por_bloco <= info.limite_threads)
    {
        CUDA(cudaOccupancyMaxActiveBlocksPerMultiprocessor(&info.residentes, prod, threads_por_bloco, 0));
        CUDA(cudaOccupancyMaxActiveBlocksPerMultiprocessor(&info.diag_residentes, diag, threads_por_bloco, 0));
    }

    return info;
}

// Seleciona o par de kernels correspondente à estratégia e retorna seus atributos e ocupação.
InfoKernel consultar_info_estrategia(Estrategia estrategia, int threads_por_bloco)
{
    switch (estrategia)
    {
        case ESTRAT_1D:
            return consultar_par(gerar_1d, medir_blocos_1d, threads_por_bloco);
        case ESTRAT_2D_CONST:
            return consultar_par(gerar_const, medir_blocos_const, threads_por_bloco);
        case ESTRAT_DYNAMIC:
            return consultar_par(gerar_dynamic, medir_blocos_dynamic, threads_por_bloco);
        case ESTRAT_WARP_DYN:
            return consultar_par(gerar_warp_dyn, medir_blocos_warp_dyn, threads_por_bloco);
        case ESTRAT_2D:
        default:
            return consultar_par(gerar, medir_blocos, threads_por_bloco);
    }
}

// Despacha o lançamento do kernel de produção adequado à estratégia escolhida.
void lancar_producao(Estrategia estrategia, const MandelbrotParams &p,
                     dim3 grade, dim3 bloco, unsigned int blocos_lancados,
                     int *matriz_gpu, unsigned int *contador_gpu)
{
    switch (estrategia)
    {
        case ESTRAT_1D:
            gerar_1d<<<grade.x, bloco.x>>>(p, matriz_gpu);
            break;
        case ESTRAT_2D_CONST:
            gerar_const<<<grade, bloco>>>(matriz_gpu);
            break;
        case ESTRAT_DYNAMIC:
            gerar_dynamic<<<blocos_lancados, bloco>>>(
                p, matriz_gpu, contador_gpu, static_cast<int>(grade.x), grade.x * grade.y);
            break;
        case ESTRAT_WARP_DYN:
            gerar_warp_dyn<<<blocos_lancados, bloco.x>>>(p, matriz_gpu, contador_gpu);
            break;
        case ESTRAT_2D:
        default:
            gerar<<<grade, bloco>>>(p, matriz_gpu);
            break;
    }
}

// Estima atividade SIMT de warp e FBC analítico de iterações por bloco/tile.
static std::pair<double, double> estimar_metricas_blocos(const std::vector<int> &matriz,
                                                         const MandelbrotParams &p,
                                                         Estrategia estrategia,
                                                         int bx, int by, int warp)
{
    unsigned long long uteis = 0;
    unsigned long long possiveis = 0;
    unsigned long long iter_min = ~0ULL;
    unsigned long long iter_max = 0ULL;

    if (estrategia_1d(estrategia))
    {
        const size_t total = matriz.size();
        for (size_t base = 0; base < total; base += static_cast<size_t>(bx))
        {
            unsigned long long soma_bloco = 0ULL;
            for (int inicio = 0; inicio < bx; inicio += warp)
            {
                int maximo = 0;
                int pixels = 0;
                for (int i = inicio; i < std::min(inicio + warp, bx); ++i)
                {
                    const size_t idx = base + static_cast<size_t>(i);
                    if (idx < total)
                    {
                        const int n = matriz[idx];
                        uteis += n;
                        soma_bloco += n;
                        maximo = std::max(maximo, n);
                        ++pixels;
                    }
                }
                possiveis += static_cast<unsigned long long>(maximo) * pixels;
            }
            iter_min = std::min(iter_min, soma_bloco);
            iter_max = std::max(iter_max, soma_bloco);
        }
    }
    else
    {
        for (int y0 = 0; y0 < p.height; y0 += by)
        {
            for (int x0 = 0; x0 < p.width; x0 += bx)
            {
                unsigned long long soma_bloco = 0ULL;
                for (int inicio = 0; inicio < bx * by; inicio += warp)
                {
                    int maximo = 0;
                    int pixels = 0;
                    for (int i = inicio; i < std::min(inicio + warp, bx * by); ++i)
                    {
                        const int x = x0 + i % bx;
                        const int y = y0 + i / bx;
                        if (x < p.width && y < p.height)
                        {
                            const int n = matriz[static_cast<size_t>(y) * p.width + x];
                            uteis += n;
                            soma_bloco += n;
                            maximo = std::max(maximo, n);
                            ++pixels;
                        }
                    }
                    possiveis += static_cast<unsigned long long>(maximo) * pixels;
                }
                iter_min = std::min(iter_min, soma_bloco);
                iter_max = std::max(iter_max, soma_bloco);
            }
        }
    }

    const double atividade = possiveis > 0 ? static_cast<double>(uteis) / possiveis : 1.0;
    const double fbc_iter = iter_max > 0 ? static_cast<double>(iter_max - iter_min) / iter_max : 0.0;
    return {atividade, fbc_iter};
}

// Executa o passe diagnóstico separado para medir ciclos por bloco (clock64), eficiência SIMT e FBC de iterações.
void diagnosticar_carga(Estrategia estrategia, const MandelbrotParams &p,
                        dim3 grade, dim3 bloco, unsigned int blocos_lancados,
                        int diag_residentes, int num_sms, int *matriz_gpu,
                        unsigned int *contador_gpu, const std::vector<int> &matriz, int warp)
{
    // Em kernels persistentes, limita o diagnóstico aos blocos residentes do próprio kernel
    // diagnóstico (que pode usar mais registradores), evitando blocos ociosos de 2ª onda.
    unsigned int diag_blocos = blocos_lancados;
    if (estrategia_dinamica(estrategia))
    {
        const unsigned int max_res = static_cast<unsigned int>(num_sms * std::max(diag_residentes, 1));
        diag_blocos = std::min(diag_blocos, max_res);
    }

    std::vector<unsigned long long> ciclos(diag_blocos);
    unsigned long long *ciclos_gpu = nullptr;
    unsigned long long *warp_gpu = nullptr;
    const size_t bytes = ciclos.size() * sizeof(ciclos[0]);
    CUDA(cudaMalloc(&ciclos_gpu, bytes));

    if (estrategia_dinamica(estrategia))
    {
        CUDA(cudaMemset(contador_gpu, 0, sizeof(unsigned int)));
    }

    switch (estrategia)
    {
        case ESTRAT_1D:
            medir_blocos_1d<<<grade.x, bloco.x>>>(p, matriz_gpu, ciclos_gpu);
            break;
        case ESTRAT_2D_CONST:
            medir_blocos_const<<<grade, bloco>>>(matriz_gpu, ciclos_gpu);
            break;
        case ESTRAT_DYNAMIC:
            medir_blocos_dynamic<<<diag_blocos, bloco>>>(
                p, matriz_gpu, contador_gpu, static_cast<int>(grade.x), grade.x * grade.y, ciclos_gpu);
            break;
        case ESTRAT_WARP_DYN:
            CUDA(cudaMalloc(&warp_gpu, 2 * sizeof(unsigned long long)));
            CUDA(cudaMemset(warp_gpu, 0, 2 * sizeof(unsigned long long)));
            medir_blocos_warp_dyn<<<diag_blocos, bloco.x>>>(p, matriz_gpu, contador_gpu, ciclos_gpu, warp_gpu);
            break;
        case ESTRAT_2D:
        default:
            medir_blocos<<<grade, bloco>>>(p, matriz_gpu, ciclos_gpu);
            break;
    }

    CUDA(cudaGetLastError());
    CUDA(cudaDeviceSynchronize());
    CUDA(cudaMemcpy(ciclos.data(), ciclos_gpu, bytes, cudaMemcpyDeviceToHost));

    double atividade_gpu = -1.0;
    if (warp_gpu)
    {
        unsigned long long h_warp[2] = {0ULL, 0ULL};
        CUDA(cudaMemcpy(h_warp, warp_gpu, sizeof(h_warp), cudaMemcpyDeviceToHost));
        atividade_gpu = h_warp[1] > 0ULL ? static_cast<double>(h_warp[0]) / h_warp[1] : 1.0;
        CUDA(cudaFree(warp_gpu));
    }

    CUDA(cudaFree(ciclos_gpu));

    const auto extremos = std::minmax_element(ciclos.begin(), ciclos.end());
    double soma = 0.0;
    for (unsigned long long c : ciclos)
    {
        soma += static_cast<double>(c);
    }

    const double media = soma / static_cast<double>(ciclos.size());
    const auto metricas_est = estimar_metricas_blocos(matriz, p, estrategia, bloco.x, bloco.y, warp);
    const double atividade = atividade_gpu >= 0.0 ? atividade_gpu : metricas_est.first;
    const double fbc_iter = metricas_est.second;

    std::printf("carga,%llu,%.2f,%llu,%.9f,%.9f\n",
                *extremos.first, media, *extremos.second, atividade, fbc_iter);
}
