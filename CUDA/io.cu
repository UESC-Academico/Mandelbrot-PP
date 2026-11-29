#include "io.h"
#include "utils.h"

#include <algorithm>
#include <array>
#include <cstdio>
#include <cstdlib>

// Grava a matriz bruta de contagens de iterações (int32) em arquivo binário.
void gravar_binario(const char *caminho, const std::vector<int> &matriz)
{
    FILE *arquivo = std::fopen(caminho, "wb");
    if (!arquivo)
    {
        falhar("Nao foi possivel abrir o arquivo binario.");
    }

    const size_t gravados = std::fwrite(matriz.data(), sizeof(int), matriz.size(), arquivo);
    if (std::fclose(arquivo) != 0 || gravados != matriz.size())
    {
        falhar("Erro ao gravar a matriz binaria.");
    }
}

// Exporta a matriz de iterações como imagem colorida no formato PPM binário (P6).
void gravar_ppm(const char *caminho, const std::vector<int> &matriz, const MandelbrotParams &p)
{
    FILE *arquivo = std::fopen(caminho, "wb");
    if (!arquivo)
    {
        falhar("Nao foi possivel abrir a imagem PPM.");
    }

    const bool cabecalho_ok = std::fprintf(arquivo, "P6\n%d %d\n255\n", p.width, p.height) > 0;
    std::vector<unsigned char> linha(static_cast<size_t>(p.width) * 3);

    for (int y = 0; y < p.height; ++y)
    {
        for (int x = 0; x < p.width; ++x)
        {
            const int n = matriz[static_cast<size_t>(y) * p.width + x];
            linha[3 * x]     = n == p.max_iter ? 0 : (n * 2) % 256;
            linha[3 * x + 1] = n == p.max_iter ? 0 : (n * 4) % 256;
            linha[3 * x + 2] = n == p.max_iter ? 0 : (n * 13) % 256;
        }

        if (std::fwrite(linha.data(), 1, linha.size(), arquivo) != linha.size())
        {
            falhar("Erro ao gravar os pixels da imagem PPM.");
        }
    }

    if (std::fclose(arquivo) != 0 || !cabecalho_ok)
    {
        falhar("Erro ao finalizar a imagem PPM.");
    }
}

// Compara integralmente a matriz GPU com a referência serial e classifica conforme a Seção 5.5.
EstadoValidacao validar(const char *referencia, const std::vector<int> &matriz, int limite)
{
    FILE *arquivo = std::fopen(referencia, "rb");
    if (!arquivo)
    {
        falhar("Nao foi possivel abrir a matriz serial.");
    }

    std::array<int, 8192> buffer;
    size_t diferentes = 0;
    long long diferenca_maxima = 0;
    bool pixel_invalido = false;

    for (size_t inicio = 0; inicio < matriz.size(); inicio += buffer.size())
    {
        const size_t quantidade = std::min(buffer.size(), matriz.size() - inicio);
        if (std::fread(buffer.data(), sizeof(int), quantidade, arquivo) != quantidade)
        {
            falhar("A matriz serial tem tamanho incorreto ou falhou na leitura.");
        }

        for (size_t j = 0; j < quantidade; ++j)
        {
            const int pixel = matriz[inicio + j];
            if (buffer[j] < 1 || buffer[j] > limite)
            {
                falhar("A matriz serial tem contagens fora do intervalo.");
            }

            pixel_invalido |= pixel < 1 || pixel > limite;
            const long long diff = std::abs(static_cast<long long>(pixel) - buffer[j]);
            diferentes += diff != 0;
            diferenca_maxima = std::max(diferenca_maxima, diff);
        }
    }

    const bool fim_ok = std::fgetc(arquivo) == EOF && !std::ferror(arquivo);
    if (std::fclose(arquivo) != 0 || !fim_ok)
    {
        falhar("A matriz serial tem dados excedentes ou falhou na leitura.");
    }

    EstadoValidacao estado = REPROVADA;
    const char *mensagem = "REPROVADA: fora da tolerancia do enunciado.";

    if (diferentes == 0)
    {
        estado = APROVADA;
        mensagem = "APROVADA: matriz identica a referencia serial.";
    }
    else if (!pixel_invalido && diferentes <= matriz.size() / 10000 && diferenca_maxima == 1)
    {
        estado = APROVADA_TOLERANCIA;
        mensagem = "APROVADA DENTRO DA TOLERANCIA";
    }

    std::printf("corretude,%zu,%lld,%zu,%d\n", diferentes, diferenca_maxima, matriz.size(), estado);
    std::printf("Validacao: %s\n", mensagem);
    return estado;
}
