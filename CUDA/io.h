// Guarda de inclusão para evitar redefinições deste cabeçalho.
#ifndef CUDA_IO_H
#define CUDA_IO_H

#include <vector>

#include "../Common/mandelbrot.h"

enum EstadoValidacao {
    APROVADA = 0,
    REPROVADA = 2,
    APROVADA_TOLERANCIA = 3,
};

// Grava a matriz bruta de contagens de iterações (int32) em arquivo binário.
void gravar_binario(const char *caminho, const std::vector<int> &matriz);

// Exporta a matriz de iterações como imagem colorida no formato PPM binário (P6).
void gravar_ppm(const char *caminho, const std::vector<int> &matriz,
                const MandelbrotParams &p);

// Compara integralmente a matriz GPU com a referência serial e classifica conforme a Seção 5.5.
EstadoValidacao validar(const char *referencia, const std::vector<int> &matriz, int limite);

#endif
