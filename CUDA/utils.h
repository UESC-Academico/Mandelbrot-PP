#ifndef CUDA_UTILS_H
#define CUDA_UTILS_H

#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <cuda_runtime.h>

#include <chrono>

using Relogio = std::chrono::steady_clock;

// Verifica o código de retorno de chamadas CUDA e encerra o programa em caso de erro.
void conferir(cudaError_t erro, const char *operacao);

#define CUDA(operacao) conferir((operacao), #operacao)

// Exibe uma mensagem de erro em stderr e encerra o processo com falha.
void falhar(const char *mensagem);

// Converte uma string para inteiro validando formato e limites [minimo, maximo].
int inteiro(const char *texto, int minimo, int maximo);

// Retorna o tempo decorrido em milissegundos desde o instante `inicio` (relógio monotônico da CPU).
double tempo_ms(Relogio::time_point inicio);

#endif
