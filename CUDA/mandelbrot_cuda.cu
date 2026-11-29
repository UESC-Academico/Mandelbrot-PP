#include "io.h"
#include "strategies.h"
#include "utils.h"

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

// Executa a referência sequencial na CPU (1 aquecimento + N repetições) e salva a matriz binária.
static void executar_serial(const MandelbrotParams &p, int repeticoes, const char *arquivo)
{
    std::vector<int> matriz(static_cast<size_t>(p.width) * p.height);

    for (int rep = 0; rep <= repeticoes; ++rep)
    {
        const auto inicio = Relogio::now();
        for (int y = 0; y < p.height; ++y)
        {
            for (int x = 0; x < p.width; ++x)
            {
                matriz[static_cast<size_t>(y) * p.width + x] = mandelbrot(x, y, &p);
            }
        }

        if (rep > 0)
        {
            std::printf("medicao,%d,%.9f\n", rep, tempo_ms(inicio));
        }
    }

    gravar_binario(arquivo, matriz);
}

// Orquestra alocação, warm-up + repetições cronometradas com cudaEvent, validação, I/O e diagnóstico na GPU.
static int executar_cuda(const MandelbrotParams &p, int bx, int by, int repeticoes,
                         Estrategia estrategia, int blocos_grid_req,
                         const char *referencia, const char *binario, const char *ppm)
{
    cudaDeviceProp gpu{};
    CUDA(cudaGetDeviceProperties(&gpu, 0));

    if (estrategia_1d(estrategia))
    {
        by = 1;
    }

    const dim3 bloco(bx, by);
    dim3 grade(1, 1);

    if (estrategia_1d(estrategia))
    {
        const size_t total_px = static_cast<size_t>(p.width) * p.height;
        grade.x = static_cast<unsigned int>((total_px + bx - 1) / bx);
        grade.y = 1;
    }
    else
    {
        grade.x = static_cast<unsigned int>((p.width + bx - 1) / bx);
        grade.y = static_cast<unsigned int>((p.height + by - 1) / by);
    }

    const unsigned int total_tiles = grade.x * grade.y;
    const InfoKernel info = consultar_info_estrategia(estrategia, bx * by);
    unsigned int blocos_lancados = total_tiles;

    if (estrategia_dinamica(estrategia))
    {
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
    {
        falhar("Bloco ou grade acima do limite da GPU para este kernel.");
    }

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
    {
        CUDA(cudaMalloc(&contador_gpu, sizeof(unsigned int)));
    }
    std::printf("alocacao,%.9f\n", tempo_ms(inicio_alloc));

    cudaEvent_t ev_h2d_ini{}, ev_h2d_fim{};
    cudaEvent_t ev_ker_ini{}, ev_ker_fim{};
    cudaEvent_t ev_d2h_ini{}, ev_d2h_fim{};
    CUDA(cudaEventCreate(&ev_h2d_ini));
    CUDA(cudaEventCreate(&ev_h2d_fim));
    CUDA(cudaEventCreate(&ev_ker_ini));
    CUDA(cudaEventCreate(&ev_ker_fim));
    CUDA(cudaEventCreate(&ev_d2h_ini));
    CUDA(cudaEventCreate(&ev_d2h_fim));

    for (int rep = 0; rep <= repeticoes; ++rep)
    {
        CUDA(cudaEventRecord(ev_h2d_ini));
        if (estrategia == ESTRAT_2D_CONST)
        {
            carregar_parametros_constantes(p);
        }
        if (estrategia_dinamica(estrategia))
        {
            CUDA(cudaMemset(contador_gpu, 0, sizeof(unsigned int)));
        }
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

        float h2d_ms = 0.0f;
        float kernel_ms = 0.0f;
        float d2h_ms = 0.0f;
        CUDA(cudaEventElapsedTime(&h2d_ms, ev_h2d_ini, ev_h2d_fim));
        CUDA(cudaEventElapsedTime(&kernel_ms, ev_ker_ini, ev_ker_fim));
        CUDA(cudaEventElapsedTime(&d2h_ms, ev_d2h_ini, ev_d2h_fim));
        const double total_ms = static_cast<double>(h2d_ms) + kernel_ms + d2h_ms;

        if (rep > 0)
        {
            std::printf("medicao,%d,%.9f,%.9f,%.9f,%.9f\n", rep, total_ms, kernel_ms, h2d_ms, d2h_ms);
        }
    }

    const EstadoValidacao estado = validar(referencia, matriz, p.max_iter);
    if (estado != REPROVADA)
    {
        if (binario && ppm)
        {
            const auto inicio_io = Relogio::now();
            gravar_binario(binario, matriz);
            gravar_ppm(ppm, matriz, p);
            std::printf("disco,%.9f\n", tempo_ms(inicio_io));
        }

        diagnosticar_carga(estrategia, p, grade, bloco, blocos_lancados,
                           info.diag_residentes, gpu.multiProcessorCount,
                           matriz_gpu, contador_gpu, matriz, gpu.warpSize);
    }

    if (contador_gpu)
    {
        CUDA(cudaFree(contador_gpu));
    }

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

    size_t livre = 0;
    size_t total = 0;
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

    if (argc == 2 && std::strcmp(argv[1], "info") == 0)
    {
        mostrar_gpu();
        return 0;
    }

    const bool serial = argc == 6 && std::strcmp(argv[1], "serial") == 0;
    const bool paralelo = argc >= 8 && std::strcmp(argv[1], "gpu") == 0;

    if (!serial && !paralelo)
    {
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
    {
        falhar("Modo invalido.");
    }

    MandelbrotParams p{};
    init_params(3, argv + 1, &p);

    if (serial)
    {
        executar_serial(p, inteiro(argv[4], 1, 100), argv[5]);
        return EXIT_SUCCESS;
    }

    Estrategia estrategia = ESTRAT_2D;
    int blocos_grid_req = 0;
    const char *binario = nullptr;
    const char *ppm = nullptr;

    for (int i = 8; i < argc; ++i)
    {
        if (std::strcmp(argv[i], "--estrategia") == 0 && i + 1 < argc)
        {
            estrategia = ler_estrategia(argv[++i]);
        }
        else if (std::strcmp(argv[i], "--blocos-grid") == 0 && i + 1 < argc)
        {
            blocos_grid_req = inteiro(argv[++i], 1, 1000000);
        }
        else if (!binario && i + 1 < argc)
        {
            binario = argv[i];
            ppm = argv[++i];
        }
        else
        {
            falhar("Argumento opcional invalido.");
        }
    }

    return executar_cuda(p, inteiro(argv[4], 1, 1024), inteiro(argv[5], 1, 1024),
                         inteiro(argv[6], 1, 100), estrategia, blocos_grid_req,
                         argv[7], binario, ppm);
}
