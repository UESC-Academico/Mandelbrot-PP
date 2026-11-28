#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <cuda_runtime.h>

#include <algorithm>
#include <array>
#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <numeric>
#include <vector>

#include "../Common/mandelbrot.h"

using Relogio = std::chrono::steady_clock;

enum EstadoValidacao {
    APROVADA = 0,
    REPROVADA = 2,
    APROVADA_TOLERANCIA = 3,
};

enum Estrategia {
    ESTRAT_2D = 0,
    ESTRAT_2D_CONST = 1,
    ESTRAT_1D = 2,
    ESTRAT_DYNAMIC = 3,
    ESTRAT_WARP_DYN = 4,
};

// Memória constante na GPU para a estratégia 2d_const (cache dedicada read-only).
__constant__ MandelbrotParams c_params;

// Verifica o código de retorno de chamadas CUDA e encerra o programa em caso de erro.
static void conferir(cudaError_t erro, const char *operacao)
{
    if (erro != cudaSuccess) {
        std::fprintf(stderr, "%s: %s\n", operacao, cudaGetErrorString(erro));
        std::exit(EXIT_FAILURE);
    }
}

#define CUDA(operacao) conferir((operacao), #operacao)

// Exibe uma mensagem de erro em stderr e encerra o processo com falha.
static void falhar(const char *mensagem)
{
    std::fprintf(stderr, "%s\n", mensagem);
    std::exit(EXIT_FAILURE);
}

// Converte uma string para inteiro validando formato e limites [minimo, maximo].
static int inteiro(const char *texto, int minimo, int maximo)
{
    char *fim = nullptr;
    errno = 0;
    const long valor = std::strtol(texto, &fim, 10);
    if (errno == ERANGE || fim == texto || *fim != '\0' || valor < minimo || valor > maximo)
        falhar("Argumento numerico fora do intervalo.");
    return static_cast<int>(valor);
}

// Converte o nome textual da estratégia CLI para o valor correspondente do enum Estrategia.
static Estrategia ler_estrategia(const char *nome)
{
    if (std::strcmp(nome, "2d") == 0) return ESTRAT_2D;
    if (std::strcmp(nome, "2d_const") == 0) return ESTRAT_2D_CONST;
    if (std::strcmp(nome, "1d") == 0) return ESTRAT_1D;
    if (std::strcmp(nome, "dynamic") == 0) return ESTRAT_DYNAMIC;
    if (std::strcmp(nome, "warp_dyn") == 0) return ESTRAT_WARP_DYN;
    falhar("Estrategia invalida. Use: 2d, 2d_const, 1d, dynamic ou warp_dyn.");
    return ESTRAT_2D;
}

// Indica se a estratégia utiliza organização linear 1D de blocos e grade.
static bool estrategia_1d(Estrategia e)
{
    return e == ESTRAT_1D || e == ESTRAT_WARP_DYN;
}

// Indica se a estratégia usa blocos persistentes com distribuição dinâmica via contador atômico.
static bool estrategia_dinamica(Estrategia e)
{
    return e == ESTRAT_DYNAMIC || e == ESTRAT_WARP_DYN;
}

// Retorna o tempo decorrido em milissegundos desde o instante `inicio` (relógio monotônico da CPU).
static double tempo_ms(Relogio::time_point inicio)
{
    return std::chrono::duration<double, std::milli>(Relogio::now() - inicio).count();
}

// Calcula o número de iterações (escape-time) do pixel (x, y) na mesma ordem do serial (sem FMA).
__device__ __forceinline__ static int escape_time(int x, int y, const MandelbrotParams &p)
{
    const double c_real = p.re_min + ((p.re_max - p.re_min) * x) / (p.width - 1.0);
    const double c_imag = p.im_min + ((p.im_max - p.im_min) * y) / (p.height - 1.0);
    double real = 0.0, imag = 0.0, real2 = 0.0, imag2 = 0.0;
    int n = 0;
    while (real2 + imag2 <= 4.0 && n < p.max_iter) {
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
        base = atomicAdd(contador, static_cast<unsigned int>(__popc(mask)));
    base = __shfl_sync(mask, base, lider);
    return base + static_cast<unsigned int>(pos);
}

// Mapeamento estático 2D: calcula um pixel (x, y) por thread usando parâmetros passados por valor.
__device__ static void trabalho_2d(const MandelbrotParams &p, int *matriz)
{
    const int x = blockIdx.x * blockDim.x + threadIdx.x;
    const int y = blockIdx.y * blockDim.y + threadIdx.y;
    if (x < p.width && y < p.height)
        matriz[static_cast<size_t>(y) * p.width + x] = escape_time(x, y, p);
}

// Mapeamento estático 1D: converte o índice linear da thread para (x, y) e calcula o pixel correspondente.
__device__ static void trabalho_1d(const MandelbrotParams &p, int *matriz)
{
    const size_t idx = static_cast<size_t>(blockIdx.x) * blockDim.x + threadIdx.x;
    const size_t total = static_cast<size_t>(p.width) * p.height;
    if (idx < total) {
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
        matriz[static_cast<size_t>(y) * c_params.width + x] = escape_time(x, y, c_params);
}

// Mitigação 1: blocos persistentes distribuindo tiles 2D via atomicAdd + __shared__.
__device__ static void trabalho_dynamic(const MandelbrotParams &p, int *matriz,
                                        unsigned int *proximo_tile, int tiles_x,
                                        unsigned int total_tiles)
{
    __shared__ unsigned int tile_compartilhado;
    const bool primeira = threadIdx.x == 0 && threadIdx.y == 0;
    for (;;) {
        if (primeira)
            tile_compartilhado = atomicAdd(proximo_tile, 1U);
        __syncthreads();
        const unsigned int tile_id = tile_compartilhado;
        if (tile_id >= total_tiles)
            break;
        const int tx = static_cast<int>(tile_id % static_cast<unsigned int>(tiles_x));
        const int ty = static_cast<int>(tile_id / static_cast<unsigned int>(tiles_x));
        const int x = tx * blockDim.x + threadIdx.x;
        const int y = ty * blockDim.y + threadIdx.y;
        if (x < p.width && y < p.height)
            matriz[static_cast<size_t>(y) * p.width + x] = escape_time(x, y, p);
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
    if (static_cast<size_t>(idx) < total) {
        int x = static_cast<int>(idx % static_cast<unsigned int>(p.width));
        int y = static_cast<int>(idx / static_cast<unsigned int>(p.width));
        double c_real = p.re_min + ((p.re_max - p.re_min) * x) / (p.width - 1.0);
        double c_imag = p.im_min + ((p.im_max - p.im_min) * y) / (p.height - 1.0);
        double real = 0.0, imag = 0.0, real2 = 0.0, imag2 = 0.0;
        int n = 0;

        for (;;) {
            if constexpr (MedirWarp) {
                const unsigned int ativos = __activemask();
                const int lane = static_cast<int>(threadIdx.x) & 31;
                if (lane == (__ffs(ativos) - 1)) {
                    uteis_locais += static_cast<unsigned long long>(__popc(ativos));
                    slots_locais += 32ULL;
                }
            }

            if (real2 + imag2 <= 4.0 && n < p.max_iter) {
                imag = 2.0 * real * imag + c_imag;
                real = real2 - imag2 + c_real;
                real2 = real * real;
                imag2 = imag * imag;
                ++n;
            }

            if (!(real2 + imag2 <= 4.0) || n >= p.max_iter) {
                matriz[idx] = n;
                idx = warp_atomic_inc(proximo_pixel);
                if (static_cast<size_t>(idx) >= total)
                    break;
                x = static_cast<int>(idx % static_cast<unsigned int>(p.width));
                y = static_cast<int>(idx / static_cast<unsigned int>(p.width));
                c_real = p.re_min + ((p.re_max - p.re_min) * x) / (p.width - 1.0);
                c_imag = p.im_min + ((p.im_max - p.im_min) * y) / (p.height - 1.0);
                real = imag = real2 = imag2 = 0.0;
                n = 0;
            }
        }
    }

    if constexpr (MedirWarp) {
        if (slots_locais > 0ULL) {
            atomicAdd(&contadores_warp[0], uteis_locais);
            atomicAdd(&contadores_warp[1], slots_locais);
        }
    }
}

// Kernel de produção da estratégia 2D estática.
__global__ void gerar(MandelbrotParams p, int *matriz) { trabalho_2d(p, matriz); }

// Kernel de produção da estratégia 1D linear estática.
__global__ void gerar_1d(MandelbrotParams p, int *matriz) { trabalho_1d(p, matriz); }

// Kernel de produção da estratégia 2D com parâmetros em memória constante.
__global__ void gerar_const(int *matriz) { trabalho_2d_const(matriz); }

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
        ciclos[static_cast<size_t>(blockIdx.y) * gridDim.x + blockIdx.x] = clock64() - inicio;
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
        ciclos[blockIdx.x] = clock64() - inicio;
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
        ciclos[static_cast<size_t>(blockIdx.y) * gridDim.x + blockIdx.x] = clock64() - inicio;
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
        ciclos[blockIdx.x] = clock64() - inicio;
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
        ciclos[blockIdx.x] = clock64() - inicio;
}

struct InfoKernel {
    cudaFuncAttributes atributos{};
    int limite_threads = 0;
    int residentes = 0;
    int diag_residentes = 0;
};

// Consulta atributos de compilação e ocupação máxima por SM para um par (produção, diagnóstico).
template <typename ProdFn, typename DiagFn>
static InfoKernel consultar_par(ProdFn prod, DiagFn diag, int threads_por_bloco)
{
    InfoKernel info{};
    cudaFuncAttributes diag_attr{};
    CUDA(cudaFuncGetAttributes(&info.atributos, prod));
    CUDA(cudaFuncGetAttributes(&diag_attr, diag));
    info.limite_threads = std::min(info.atributos.maxThreadsPerBlock, diag_attr.maxThreadsPerBlock);
    if (threads_por_bloco > 0 && threads_por_bloco <= info.limite_threads) {
        CUDA(cudaOccupancyMaxActiveBlocksPerMultiprocessor(&info.residentes, prod, threads_por_bloco, 0));
        CUDA(cudaOccupancyMaxActiveBlocksPerMultiprocessor(&info.diag_residentes, diag, threads_por_bloco, 0));
    }
    return info;
}

// Seleciona o par de kernels correspondente à estratégia e retorna seus atributos e ocupação.
static InfoKernel consultar_info_estrategia(Estrategia estrategia, int threads_por_bloco)
{
    switch (estrategia) {
        case ESTRAT_1D:       return consultar_par(gerar_1d, medir_blocos_1d, threads_por_bloco);
        case ESTRAT_2D_CONST: return consultar_par(gerar_const, medir_blocos_const, threads_por_bloco);
        case ESTRAT_DYNAMIC:  return consultar_par(gerar_dynamic, medir_blocos_dynamic, threads_por_bloco);
        case ESTRAT_WARP_DYN: return consultar_par(gerar_warp_dyn, medir_blocos_warp_dyn, threads_por_bloco);
        case ESTRAT_2D:
        default:              return consultar_par(gerar, medir_blocos, threads_por_bloco);
    }
}

// Despacha o lançamento do kernel de produção adequado à estratégia escolhida.
static void lancar_producao(Estrategia estrategia, const MandelbrotParams &p,
                            dim3 grade, dim3 bloco, unsigned int blocos_lancados,
                            int *matriz_gpu, unsigned int *contador_gpu)
{
    switch (estrategia) {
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

// Grava a matriz bruta de contagens de iterações (int32) em arquivo binário.
static void gravar_binario(const char *caminho, const std::vector<int> &matriz)
{
    FILE *arquivo = std::fopen(caminho, "wb");
    if (!arquivo)
        falhar("Nao foi possivel abrir o arquivo binario.");
    const size_t gravados = std::fwrite(matriz.data(), sizeof(int), matriz.size(), arquivo);
    if (std::fclose(arquivo) != 0 || gravados != matriz.size())
        falhar("Erro ao gravar a matriz binaria.");
}

// Exporta a matriz de iterações como imagem colorida no formato PPM binário (P6).
static void gravar_ppm(const char *caminho, const std::vector<int> &matriz,
                       const MandelbrotParams &p)
{
    FILE *arquivo = std::fopen(caminho, "wb");
    if (!arquivo)
        falhar("Nao foi possivel abrir a imagem PPM.");
    const bool cabecalho_ok = std::fprintf(arquivo, "P6\n%d %d\n255\n", p.width, p.height) > 0;
    std::vector<unsigned char> linha(static_cast<size_t>(p.width) * 3);
    for (int y = 0; y < p.height; ++y) {
        for (int x = 0; x < p.width; ++x) {
            const int n = matriz[static_cast<size_t>(y) * p.width + x];
            linha[3 * x] = n == p.max_iter ? 0 : (n * 2) % 256;
            linha[3 * x + 1] = n == p.max_iter ? 0 : (n * 4) % 256;
            linha[3 * x + 2] = n == p.max_iter ? 0 : (n * 13) % 256;
        }
        if (std::fwrite(linha.data(), 1, linha.size(), arquivo) != linha.size())
            falhar("Erro ao gravar os pixels da imagem PPM.");
    }
    if (std::fclose(arquivo) != 0 || !cabecalho_ok)
        falhar("Erro ao finalizar a imagem PPM.");
}

// Compara integralmente a matriz GPU com a referência serial e classifica conforme a Seção 5.5.
static EstadoValidacao validar(const char *referencia, const std::vector<int> &matriz, int limite)
{
    FILE *arquivo = std::fopen(referencia, "rb");
    if (!arquivo)
        falhar("Nao foi possivel abrir a matriz serial.");
    std::array<int, 8192> buffer;
    size_t diferentes = 0;
    long long diferenca_maxima = 0;
    bool pixel_invalido = false;
    for (size_t inicio = 0; inicio < matriz.size(); inicio += buffer.size()) {
        const size_t quantidade = std::min(buffer.size(), matriz.size() - inicio);
        if (std::fread(buffer.data(), sizeof(int), quantidade, arquivo) != quantidade)
            falhar("A matriz serial tem tamanho incorreto ou falhou na leitura.");
        for (size_t j = 0; j < quantidade; ++j) {
            const int pixel = matriz[inicio + j];
            if (buffer[j] < 1 || buffer[j] > limite)
                falhar("A matriz serial tem contagens fora do intervalo.");
            pixel_invalido |= pixel < 1 || pixel > limite;
            const long long diff = std::abs(static_cast<long long>(pixel) - buffer[j]);
            diferentes += diff != 0;
            diferenca_maxima = std::max(diferenca_maxima, diff);
        }
    }
    const bool fim_ok = std::fgetc(arquivo) == EOF && !std::ferror(arquivo);
    if (std::fclose(arquivo) != 0 || !fim_ok)
        falhar("A matriz serial tem dados excedentes ou falhou na leitura.");
    EstadoValidacao estado = REPROVADA;
    const char *mensagem = "REPROVADA: fora da tolerancia do enunciado.";
    if (diferentes == 0) {
        estado = APROVADA;
        mensagem = "APROVADA: matriz identica a referencia serial.";
    } else if (!pixel_invalido && diferentes <= matriz.size() / 10000 && diferenca_maxima == 1) {
        estado = APROVADA_TOLERANCIA;
        mensagem = "APROVADA DENTRO DA TOLERANCIA";
    }
    std::printf("corretude,%zu,%lld,%zu,%d\n", diferentes, diferenca_maxima, matriz.size(), estado);
    std::printf("Validacao: %s\n", mensagem);
    return estado;
}

// Estima atividade SIMT de warp e FBC analítico de iterações por bloco/tile.
static std::pair<double, double> estimar_metricas_blocos(const std::vector<int> &matriz,
                                                         const MandelbrotParams &p,
                                                         Estrategia estrategia,
                                                         int bx, int by, int warp)
{
    unsigned long long uteis = 0, possiveis = 0;
    unsigned long long iter_min = ~0ULL, iter_max = 0ULL;

    if (estrategia_1d(estrategia)) {
        const size_t total = matriz.size();
        for (size_t base = 0; base < total; base += static_cast<size_t>(bx)) {
            unsigned long long soma_bloco = 0ULL;
            for (int inicio = 0; inicio < bx; inicio += warp) {
                int maximo = 0, pixels = 0;
                for (int i = inicio; i < std::min(inicio + warp, bx); ++i) {
                    const size_t idx = base + static_cast<size_t>(i);
                    if (idx < total) {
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
    } else {
        for (int y0 = 0; y0 < p.height; y0 += by) {
            for (int x0 = 0; x0 < p.width; x0 += bx) {
                unsigned long long soma_bloco = 0ULL;
                for (int inicio = 0; inicio < bx * by; inicio += warp) {
                    int maximo = 0, pixels = 0;
                    for (int i = inicio; i < std::min(inicio + warp, bx * by); ++i) {
                        const int x = x0 + i % bx, y = y0 + i / bx;
                        if (x < p.width && y < p.height) {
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

// Executa a referência sequencial na CPU (1 aquecimento + N repetições) e salva a matriz binária.
static void executar_serial(const MandelbrotParams &p, int repeticoes, const char *arquivo)
{
    std::vector<int> matriz(static_cast<size_t>(p.width) * p.height);
    for (int rep = 0; rep <= repeticoes; ++rep) {
        const auto inicio = Relogio::now();
        for (int y = 0; y < p.height; ++y)
            for (int x = 0; x < p.width; ++x)
                matriz[static_cast<size_t>(y) * p.width + x] = mandelbrot(x, y, &p);
        if (rep > 0)
            std::printf("medicao,%d,%.9f\n", rep, tempo_ms(inicio));
    }
    gravar_binario(arquivo, matriz);
}

// Executa o passe diagnóstico separado para medir ciclos por bloco (clock64), eficiência SIMT e FBC de iterações.
static void diagnosticar_carga(Estrategia estrategia, const MandelbrotParams &p,
                               dim3 grade, dim3 bloco, unsigned int blocos_lancados,
                               int diag_residentes, int num_sms, int *matriz_gpu,
                               unsigned int *contador_gpu, const std::vector<int> &matriz, int warp)
{
    // Em kernels persistentes, limita o diagnóstico aos blocos residentes do próprio kernel
    // diagnóstico (que pode usar mais registradores), evitando blocos ociosos de 2ª onda.
    unsigned int diag_blocos = blocos_lancados;
    if (estrategia_dinamica(estrategia)) {
        const unsigned int max_res = static_cast<unsigned int>(num_sms * std::max(diag_residentes, 1));
        diag_blocos = std::min(diag_blocos, max_res);
    }

    std::vector<unsigned long long> ciclos(diag_blocos);
    unsigned long long *ciclos_gpu = nullptr;
    unsigned long long *warp_gpu = nullptr;
    const size_t bytes = ciclos.size() * sizeof(ciclos[0]);
    CUDA(cudaMalloc(&ciclos_gpu, bytes));

    if (estrategia_dinamica(estrategia))
        CUDA(cudaMemset(contador_gpu, 0, sizeof(unsigned int)));

    switch (estrategia) {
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
    if (warp_gpu) {
        unsigned long long h_warp[2] = {0ULL, 0ULL};
        CUDA(cudaMemcpy(h_warp, warp_gpu, sizeof(h_warp), cudaMemcpyDeviceToHost));
        atividade_gpu = h_warp[1] > 0ULL ? static_cast<double>(h_warp[0]) / h_warp[1] : 1.0;
        CUDA(cudaFree(warp_gpu));
    }
    CUDA(cudaFree(ciclos_gpu));

    const auto extremos = std::minmax_element(ciclos.begin(), ciclos.end());
    double soma = 0.0;
    for (unsigned long long c : ciclos) soma += static_cast<double>(c);
    const double media = soma / static_cast<double>(ciclos.size());

    const auto metricas_est = estimar_metricas_blocos(matriz, p, estrategia, bloco.x, bloco.y, warp);
    const double atividade = atividade_gpu >= 0.0 ? atividade_gpu : metricas_est.first;
    const double fbc_iter = metricas_est.second;
    std::printf("carga,%llu,%.2f,%llu,%.9f,%.9f\n",
                *extremos.first, media, *extremos.second, atividade, fbc_iter);
}

// Orquestra alocação, warm-up + repetições cronometradas com cudaEvent, validação, I/O e diagnóstico na GPU.
static int executar_cuda(const MandelbrotParams &p, int bx, int by, int repeticoes,
                         Estrategia estrategia, int blocos_grid_req,
                         const char *referencia, const char *binario, const char *ppm)
{
    cudaDeviceProp gpu{};
    CUDA(cudaGetDeviceProperties(&gpu, 0));

    if (estrategia_1d(estrategia)) by = 1;
    const dim3 bloco(bx, by);
    dim3 grade(1, 1);
    if (estrategia_1d(estrategia)) {
        const size_t total_px = static_cast<size_t>(p.width) * p.height;
        grade.x = static_cast<unsigned int>((total_px + bx - 1) / bx);
        grade.y = 1;
    } else {
        grade.x = static_cast<unsigned int>((p.width + bx - 1) / bx);
        grade.y = static_cast<unsigned int>((p.height + by - 1) / by);
    }
    const unsigned int total_tiles = grade.x * grade.y;

    const InfoKernel info = consultar_info_estrategia(estrategia, bx * by);
    unsigned int blocos_lancados = total_tiles;
    if (estrategia_dinamica(estrategia)) {
        const unsigned int padrao = static_cast<unsigned int>(gpu.multiProcessorCount * std::max(info.residentes, 1));
        blocos_lancados = blocos_grid_req > 0 ? static_cast<unsigned int>(blocos_grid_req) : padrao;
        blocos_lancados = std::max(1U, std::min(blocos_lancados, total_tiles));
    }

    if (bx > gpu.maxThreadsDim[0] || by > gpu.maxThreadsDim[1] ||
        bx * by > info.limite_threads ||
        (!estrategia_dinamica(estrategia) &&
         (grade.x > static_cast<unsigned>(gpu.maxGridSize[0]) ||
          grade.y > static_cast<unsigned>(gpu.maxGridSize[1]))) ||
        (estrategia_dinamica(estrategia) && blocos_lancados > static_cast<unsigned>(gpu.maxGridSize[0])))
        falhar("Bloco ou grade acima do limite da GPU para este kernel.");

    std::printf("grade,%u,%u,%u,%u,%d,%d,%zu\n",
                grade.x, grade.y, total_tiles, blocos_lancados, info.residentes,
                info.atributos.numRegs, info.atributos.sharedSizeBytes);

    std::vector<int> matriz(static_cast<size_t>(p.width) * p.height);
    const size_t bytes = matriz.size() * sizeof(int);
    int *matriz_gpu = nullptr;
    unsigned int *contador_gpu = nullptr;

    const auto inicio_alloc = Relogio::now();
    CUDA(cudaMalloc(&matriz_gpu, bytes));
    if (estrategia_dinamica(estrategia))
        CUDA(cudaMalloc(&contador_gpu, sizeof(unsigned int)));
    std::printf("alocacao,%.9f\n", tempo_ms(inicio_alloc));

    cudaEvent_t ev_h2d_ini{}, ev_h2d_fim{}, ev_ker_ini{}, ev_ker_fim{}, ev_d2h_ini{}, ev_d2h_fim{};
    CUDA(cudaEventCreate(&ev_h2d_ini));
    CUDA(cudaEventCreate(&ev_h2d_fim));
    CUDA(cudaEventCreate(&ev_ker_ini));
    CUDA(cudaEventCreate(&ev_ker_fim));
    CUDA(cudaEventCreate(&ev_d2h_ini));
    CUDA(cudaEventCreate(&ev_d2h_fim));

    for (int rep = 0; rep <= repeticoes; ++rep) {
        CUDA(cudaEventRecord(ev_h2d_ini));
        if (estrategia == ESTRAT_2D_CONST)
            CUDA(cudaMemcpyToSymbol(c_params, &p, sizeof(MandelbrotParams), 0, cudaMemcpyHostToDevice));
        if (estrategia_dinamica(estrategia))
            CUDA(cudaMemset(contador_gpu, 0, sizeof(unsigned int)));
        CUDA(cudaEventRecord(ev_h2d_fim));
        CUDA(cudaEventSynchronize(ev_h2d_fim));

        CUDA(cudaEventRecord(ev_ker_ini));
        lancar_producao(estrategia, p, grade, bloco, blocos_lancados, matriz_gpu, contador_gpu);
        CUDA(cudaGetLastError());
        CUDA(cudaEventRecord(ev_ker_fim));
        CUDA(cudaEventSynchronize(ev_ker_fim));
        CUDA(cudaDeviceSynchronize());

        CUDA(cudaEventRecord(ev_d2h_ini));
        CUDA(cudaMemcpy(matriz.data(), matriz_gpu, bytes, cudaMemcpyDeviceToHost));
        CUDA(cudaEventRecord(ev_d2h_fim));
        CUDA(cudaEventSynchronize(ev_d2h_fim));

        float h2d_ms = 0.0f, kernel_ms = 0.0f, d2h_ms = 0.0f;
        CUDA(cudaEventElapsedTime(&h2d_ms, ev_h2d_ini, ev_h2d_fim));
        CUDA(cudaEventElapsedTime(&kernel_ms, ev_ker_ini, ev_ker_fim));
        CUDA(cudaEventElapsedTime(&d2h_ms, ev_d2h_ini, ev_d2h_fim));
        const double total_ms = static_cast<double>(h2d_ms) + kernel_ms + d2h_ms;

        if (rep > 0)
            std::printf("medicao,%d,%.9f,%.9f,%.9f,%.9f\n", rep, total_ms, kernel_ms, h2d_ms, d2h_ms);
    }

    const EstadoValidacao estado = validar(referencia, matriz, p.max_iter);
    if (estado != REPROVADA) {
        if (binario && ppm) {
            const auto inicio_io = Relogio::now();
            gravar_binario(binario, matriz);
            gravar_ppm(ppm, matriz, p);
            std::printf("disco,%.9f\n", tempo_ms(inicio_io));
        }
        diagnosticar_carga(estrategia, p, grade, bloco, blocos_lancados,
                           info.diag_residentes, gpu.multiProcessorCount,
                           matriz_gpu, contador_gpu, matriz, gpu.warpSize);
    }

    if (contador_gpu) CUDA(cudaFree(contador_gpu));
    CUDA(cudaFree(matriz_gpu));
    CUDA(cudaEventDestroy(ev_d2h_fim));
    CUDA(cudaEventDestroy(ev_d2h_ini));
    CUDA(cudaEventDestroy(ev_ker_fim));
    CUDA(cudaEventDestroy(ev_ker_ini));
    CUDA(cudaEventDestroy(ev_h2d_fim));
    CUDA(cudaEventDestroy(ev_h2d_ini));
    return estado == REPROVADA ? REPROVADA : EXIT_SUCCESS;
}

// Consulta e imprime propriedades da GPU, VRAM, compilador host e limites de bloco por estratégia.
static void mostrar_gpu()
{
    cudaDeviceProp gpu{};
    CUDA(cudaGetDeviceProperties(&gpu, 0));
    CUDA(cudaSetDevice(0));
    const InfoKernel info_2d = consultar_info_estrategia(ESTRAT_2D, 256);
    const InfoKernel info_2d_const = consultar_info_estrategia(ESTRAT_2D_CONST, 256);
    const InfoKernel info_1d = consultar_info_estrategia(ESTRAT_1D, 256);
    const InfoKernel info_dyn = consultar_info_estrategia(ESTRAT_DYNAMIC, 256);
    const InfoKernel info_wd = consultar_info_estrategia(ESTRAT_WARP_DYN, 256);
    size_t livre = 0, total = 0;
    CUDA(cudaMemGetInfo(&livre, &total));
    std::printf("GPU\t%s\nCompute capability\t%d.%d\nSMs\t%d\nWarp\t%d\n"
                "VRAM total (bytes)\t%zu\nVRAM livre (bytes)\t%zu\nMax threads/bloco\t%d\n"
                "Max threads/SM\t%d\nMax threads/bloco kernel\t%d\n"
                "Max threads/bloco (2d)\t%d\nMax threads/bloco (2d_const)\t%d\n"
                "Max threads/bloco (1d)\t%d\nMax threads/bloco (dynamic)\t%d\n"
                "Max threads/bloco (warp_dyn)\t%d\n",
                gpu.name, gpu.major, gpu.minor, gpu.multiProcessorCount, gpu.warpSize,
                total, livre, gpu.maxThreadsPerBlock, gpu.maxThreadsPerMultiProcessor,
                info_2d.limite_threads,
                info_2d.limite_threads, info_2d_const.limite_threads,
                info_1d.limite_threads, info_dyn.limite_threads, info_wd.limite_threads);
#if defined(_MSC_FULL_VER)
    std::printf("Compilador host\tMSVC %d\n", _MSC_FULL_VER);
#elif defined(__VERSION__)
    std::printf("Compilador host\t%s\n", __VERSION__);
#endif
}

// Ponto de entrada CLI: interpreta os modos `info`, `serial` e `gpu` com opções de estratégia e grade.
int main(int argc, char *argv[])
{
    static_assert(sizeof(int) == 4, "A matriz exige inteiros de 32 bits.");
    if (argc == 2 && std::strcmp(argv[1], "info") == 0) {
        mostrar_gpu();
        return 0;
    }

    const bool serial = argc == 6 && std::strcmp(argv[1], "serial") == 0;
    const bool paralelo = argc >= 8 && std::strcmp(argv[1], "gpu") == 0;
    if (!serial && !paralelo) {
        std::fprintf(stderr,
                     "Uso:\n  %s info\n  %s serial N modo repeticoes referencia.bin\n"
                     "  %s gpu N modo BX BY repeticoes referencia.bin [--estrategia NOME] [--blocos-grid K] [saida.bin saida.ppm]\n"
                     "Modo: normal ou desbalanceamento.\n"
                     "Estrategia: 2d, 2d_const, 1d, dynamic ou warp_dyn.\n",
                     argv[0], argv[0], argv[0]);
        return EXIT_FAILURE;
    }

    inteiro(argv[2], 2, 16384);
    if (std::strcmp(argv[3], "normal") != 0 && std::strcmp(argv[3], "desbalanceamento") != 0)
        falhar("Modo invalido.");
    MandelbrotParams p{};
    init_params(3, argv + 1, &p);
    if (serial) {
        executar_serial(p, inteiro(argv[4], 1, 100), argv[5]);
        return EXIT_SUCCESS;
    }

    Estrategia estrategia = ESTRAT_2D;
    int blocos_grid_req = 0;
    const char *binario = nullptr;
    const char *ppm = nullptr;

    for (int i = 8; i < argc; ++i) {
        if (std::strcmp(argv[i], "--estrategia") == 0 && i + 1 < argc) {
            estrategia = ler_estrategia(argv[++i]);
        } else if (std::strcmp(argv[i], "--blocos-grid") == 0 && i + 1 < argc) {
            blocos_grid_req = inteiro(argv[++i], 1, 1000000);
        } else if (!binario && i + 1 < argc) {
            binario = argv[i];
            ppm = argv[++i];
        } else {
            falhar("Argumento opcional invalido.");
        }
    }

    return executar_cuda(p, inteiro(argv[4], 1, 1024), inteiro(argv[5], 1, 1024),
                         inteiro(argv[6], 1, 100), estrategia, blocos_grid_req,
                         argv[7], binario, ppm);
}
