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
#include <vector>

#include "../Common/mandelbrot.h"

using Relogio = std::chrono::steady_clock;

enum EstadoValidacao {
    APROVADA = 0,
    REPROVADA = 2,
    APROVADA_TOLERANCIA = 3,
};

static void conferir(cudaError_t erro, const char *operacao)
{
    if (erro != cudaSuccess) {
        std::fprintf(stderr, "%s: %s\n", operacao, cudaGetErrorString(erro));
        std::exit(EXIT_FAILURE);
    }
}

#define CUDA(operacao) conferir((operacao), #operacao)

static void falhar(const char *mensagem)
{
    std::fprintf(stderr, "%s\n", mensagem);
    std::exit(EXIT_FAILURE);
}

static int inteiro(const char *texto, int minimo, int maximo)
{
    char *fim = nullptr;
    errno = 0;
    const long valor = std::strtol(texto, &fim, 10);
    if (errno == ERANGE || fim == texto || *fim != '\0' || valor < minimo || valor > maximo)
        falhar("Argumento numerico fora do intervalo.");
    return static_cast<int>(valor);
}

static double tempo_ms(Relogio::time_point inicio)
{
    return std::chrono::duration<double, std::milli>(Relogio::now() - inicio).count();
}

// Mesma ordem de operações do serial. As flags de compilação desativam FMA.
__device__ int escape_time(int x, int y, const MandelbrotParams &p)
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

// Cada thread encontra um único pixel na grade 2D e escreve em ordem de linhas.
__device__ void calcular_pixel_da_thread(const MandelbrotParams &p, int *matriz)
{
    const int x = blockIdx.x * blockDim.x + threadIdx.x;
    const int y = blockIdx.y * blockDim.y + threadIdx.y;
    if (x < p.width && y < p.height)
        matriz[static_cast<size_t>(y) * p.width + x] = escape_time(x, y, p);
}

__global__ void gerar(MandelbrotParams p, int *matriz)
{
    calcular_pixel_da_thread(p, matriz);
}

// Lançamento separado. As duas barreiras incluem o trabalho de todo o bloco.
__global__ void medir_blocos(MandelbrotParams p, int *matriz, unsigned long long *ciclos)
{
    const bool primeira = threadIdx.x == 0 && threadIdx.y == 0;
    const unsigned long long inicio = primeira ? clock64() : 0;
    __syncthreads();
    calcular_pixel_da_thread(p, matriz);
    // As threads fora da imagem também chegam à barreira.
    __syncthreads();
    if (primeira) {
        const size_t indice = static_cast<size_t>(blockIdx.y) * gridDim.x + blockIdx.x;
        ciclos[indice] = clock64() - inicio;
    }
}

static int limite_dos_kernels(cudaFuncAttributes *atributos)
{
    cudaFuncAttributes diagnostico{};
    CUDA(cudaFuncGetAttributes(atributos, gerar));
    CUDA(cudaFuncGetAttributes(&diagnostico, medir_blocos));
    return std::min(atributos->maxThreadsPerBlock, diagnostico.maxThreadsPerBlock);
}

static void gravar_binario(const char *caminho, const std::vector<int> &matriz)
{
    FILE *arquivo = std::fopen(caminho, "wb");
    if (!arquivo)
        falhar("Nao foi possivel abrir o arquivo binario.");
    const size_t gravados = std::fwrite(matriz.data(), sizeof(int), matriz.size(), arquivo);
    if (std::fclose(arquivo) != 0 || gravados != matriz.size())
        falhar("Erro ao gravar a matriz binaria.");
}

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
            // Mesma paleta da versão serial, em PPM binário.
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

// Estimativa pelo escape-time de cada pixel, sem contadores de utilização da GPU.
static double estimar_atividade_warps(const std::vector<int> &matriz, const MandelbrotParams &p,
                                     int bx, int by, int warp)
{
    unsigned long long uteis = 0, possiveis = 0;
    for (int y0 = 0; y0 < p.height; y0 += by) {
        for (int x0 = 0; x0 < p.width; x0 += bx) {
            for (int inicio = 0; inicio < bx * by; inicio += warp) {
                int maximo = 0, pixels = 0;
                for (int i = inicio; i < std::min(inicio + warp, bx * by); ++i) {
                    const int x = x0 + i % bx, y = y0 + i / bx;
                    if (x < p.width && y < p.height) {
                        const int n = matriz[static_cast<size_t>(y) * p.width + x];
                        uteis += n;
                        maximo = std::max(maximo, n);
                        ++pixels;
                    }
                }
                possiveis += static_cast<unsigned long long>(maximo) * pixels;
            }
        }
    }
    return static_cast<double>(uteis) / possiveis;
}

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

static void diagnosticar_carga(const MandelbrotParams &p, dim3 grade, dim3 bloco, int *matriz_gpu,
                               const std::vector<int> &matriz, int warp)
{
    std::vector<unsigned long long> ciclos(static_cast<size_t>(grade.x) * grade.y);
    unsigned long long *ciclos_gpu = nullptr;
    const size_t bytes = ciclos.size() * sizeof(ciclos[0]);
    CUDA(cudaMalloc(&ciclos_gpu, bytes));
    medir_blocos<<<grade, bloco>>>(p, matriz_gpu, ciclos_gpu);
    CUDA(cudaGetLastError());
    CUDA(cudaMemcpy(ciclos.data(), ciclos_gpu, bytes, cudaMemcpyDeviceToHost));
    CUDA(cudaFree(ciclos_gpu));
    const auto extremos = std::minmax_element(ciclos.begin(), ciclos.end());
    const double atividade = estimar_atividade_warps(matriz, p, bloco.x, bloco.y, warp);
    std::printf("carga,%llu,%llu,%.9f\n", *extremos.first, *extremos.second, atividade);
}

static int executar_cuda(const MandelbrotParams &p, int bx, int by, int repeticoes,
                         const char *referencia, const char *binario, const char *ppm)
{
    cudaDeviceProp gpu{};
    CUDA(cudaGetDeviceProperties(&gpu, 0));
    const dim3 bloco(bx, by);
    const dim3 grade((p.width + bx - 1) / bx, (p.height + by - 1) / by);
    cudaFuncAttributes atributos{};
    const int limite = limite_dos_kernels(&atributos);
    if (bx > gpu.maxThreadsDim[0] || by > gpu.maxThreadsDim[1] ||
        bx * by > limite || grade.x > static_cast<unsigned>(gpu.maxGridSize[0]) ||
        grade.y > static_cast<unsigned>(gpu.maxGridSize[1]))
        falhar("Bloco ou grade acima do limite da GPU para este kernel.");

    int residentes = 0;
    CUDA(cudaOccupancyMaxActiveBlocksPerMultiprocessor(&residentes, gerar, bx * by, 0));
    std::printf("grade,%u,%u,%u,%d,%d,%zu\n", grade.x, grade.y, grade.x * grade.y, residentes,
                atributos.numRegs, atributos.sharedSizeBytes);

    std::vector<int> matriz(static_cast<size_t>(p.width) * p.height);
    const size_t bytes = matriz.size() * sizeof(int);
    int *matriz_gpu = nullptr;
    CUDA(cudaMalloc(&matriz_gpu, bytes));
    cudaEvent_t inicio_kernel{}, fim_kernel{};
    CUDA(cudaEventCreate(&inicio_kernel));
    CUDA(cudaEventCreate(&fim_kernel));

    for (int rep = 0; rep <= repeticoes; ++rep) {
        const auto inicio_total = Relogio::now();
        CUDA(cudaEventRecord(inicio_kernel));
        gerar<<<grade, bloco>>>(p, matriz_gpu);
        CUDA(cudaGetLastError());
        CUDA(cudaEventRecord(fim_kernel));
        CUDA(cudaEventSynchronize(fim_kernel));
        const auto inicio_copia = Relogio::now();
        CUDA(cudaMemcpy(matriz.data(), matriz_gpu, bytes, cudaMemcpyDeviceToHost));
        const auto fim_total = Relogio::now();
        float kernel_ms = 0;
        CUDA(cudaEventElapsedTime(&kernel_ms, inicio_kernel, fim_kernel));
        const double copia_ms = std::chrono::duration<double, std::milli>(fim_total - inicio_copia).count();
        const double total_ms = std::chrono::duration<double, std::milli>(fim_total - inicio_total).count();
        // H2D fica vazio. Os parâmetros são passados diretamente no lançamento.
        if (rep > 0)
            std::printf("medicao,%d,%.9f,%.9f,,%.9f\n", rep, total_ms, kernel_ms, copia_ms);
    }

    const EstadoValidacao estado = validar(referencia, matriz, p.max_iter);
    if (estado != REPROVADA) {
        if (binario && ppm) {
            const auto inicio_io = Relogio::now();
            gravar_binario(binario, matriz);
            gravar_ppm(ppm, matriz, p);
            std::printf("disco,%.9f\n", tempo_ms(inicio_io));
        }
        diagnosticar_carga(p, grade, bloco, matriz_gpu, matriz, gpu.warpSize);
    }

    CUDA(cudaFree(matriz_gpu));
    CUDA(cudaEventDestroy(fim_kernel));
    CUDA(cudaEventDestroy(inicio_kernel));
    return estado == REPROVADA ? REPROVADA : EXIT_SUCCESS;
}

static void mostrar_gpu()
{
    cudaDeviceProp gpu{};
    CUDA(cudaGetDeviceProperties(&gpu, 0));
    CUDA(cudaSetDevice(0));
    cudaFuncAttributes atributos{};
    const int limite = limite_dos_kernels(&atributos);
    size_t livre = 0, total = 0;
    CUDA(cudaMemGetInfo(&livre, &total));
    std::printf("GPU\t%s\nCompute capability\t%d.%d\nSMs\t%d\nWarp\t%d\n"
                "VRAM total (bytes)\t%zu\nVRAM livre (bytes)\t%zu\nMax threads/bloco\t%d\n"
                "Max threads/SM\t%d\nMax threads/bloco kernel\t%d\n",
                gpu.name, gpu.major, gpu.minor, gpu.multiProcessorCount, gpu.warpSize,
                total, livre, gpu.maxThreadsPerBlock, gpu.maxThreadsPerMultiProcessor,
                limite);
#if defined(_MSC_FULL_VER)
    std::printf("Compilador host\tMSVC %d\n", _MSC_FULL_VER);
#elif defined(__VERSION__)
    std::printf("Compilador host\t%s\n", __VERSION__);
#endif
}

int main(int argc, char *argv[])
{
    static_assert(sizeof(int) == 4, "A matriz exige inteiros de 32 bits.");
    if (argc == 2 && std::strcmp(argv[1], "info") == 0) {
        mostrar_gpu();
        return 0;
    }

    const bool serial = argc == 6 && std::strcmp(argv[1], "serial") == 0;
    const bool paralelo = (argc == 8 || argc == 10) && std::strcmp(argv[1], "gpu") == 0;
    if (!serial && !paralelo) {
        std::fprintf(stderr, "Uso:\n  %s info\n  %s serial N modo repeticoes referencia.bin\n"
                    "  %s gpu N modo BX BY repeticoes referencia.bin [saida.bin saida.ppm]\n"
                    "Modo: normal ou desbalanceamento.\n",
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
    return executar_cuda(p, inteiro(argv[4], 1, 1024), inteiro(argv[5], 1, 1024),
                         inteiro(argv[6], 1, 100), argv[7],
                         argc == 10 ? argv[8] : nullptr, argc == 10 ? argv[9] : nullptr);
}
