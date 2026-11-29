#include "utils.h"

#include <cerrno>
#include <cstdio>
#include <cstdlib>

// Verifica o código de retorno de chamadas CUDA e encerra o programa em caso de erro.
void conferir(cudaError_t erro, const char *operacao)
{
    if (erro != cudaSuccess)
    {
        std::fprintf(stderr, "%s: %s\n", operacao, cudaGetErrorString(erro));
        std::exit(EXIT_FAILURE);
    }
}

// Exibe uma mensagem de erro em stderr e encerra o processo com falha.
void falhar(const char *mensagem)
{
    std::fprintf(stderr, "%s\n", mensagem);
    std::exit(EXIT_FAILURE);
}

// Converte uma string para inteiro validando formato e limites [minimo, maximo].
int inteiro(const char *texto, int minimo, int maximo)
{
    char *fim = nullptr;
    errno = 0;
    const long valor = std::strtol(texto, &fim, 10);

    if (errno == ERANGE || fim == texto || *fim != '\0' || valor < minimo || valor > maximo)
    {
        falhar("Argumento numerico fora do intervalo.");
    }

    return static_cast<int>(valor);
}

// Retorna o tempo decorrido em milissegundos desde o instante `inicio` (relógio monotônico da CPU).
double tempo_ms(Relogio::time_point inicio)
{
    return std::chrono::duration<double, std::milli>(Relogio::now() - inicio).count();
}
