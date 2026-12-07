# Impressão de "A Caminho de Encontrar a Mamãe" (Volume 1)

Anotações para continuar o projeto em outro computador.

## O que tem neste repositório

- **Meu Mangá** (o app original) com dois acréscimos:
  - Conector da **LaranjaToons** em `app/backend/internal/adapter/laranja/`. Ele usa a API com login; o token fica em `~/.meumanga/laranjatoons.txt` (fora do repositório).
  - **Cookies manuais do Cloudflare** para o Sakura, em `~/.meumanga/cloudflare.txt`, para quando o app não consegue ler o navegador.
  - A busca da página inicial procura nos dois sites ao mesmo tempo.
- **`impressao/`**: os scripts que transformam o webtoon em páginas para imprimir.

## Requisitos (scripts de impressão)

```
pip install pillow numpy img2pdf opencv-python-headless
```

## Passo 1: baixar o volume

- Abra o Meu Mangá e busque pelo link `https://laranjatoons.com/obra/490`.
- Baixe o Volume 1 (Cap 1 a 31.5). Ele cai em `Downloads/A Caminho de Encontrar a Mamãe/...001`.
- **Login da LaranjaToons:** entre no site com "Manter conectado". Depois copie os cookies `token` e `refresh_token` (F12 > Application > Cookies) para `~/.meumanga/laranjatoons.txt`:
  ```
  token=...
  refresh_token=...
  ```

## Passo 2: tirar os créditos da scan

```
python impressao/remover_scan.py "<pasta do volume 001>" "Cap 3" --remover "Cap 31.5/001.jpg" "Cap 31.5/032.jpg" "Cap 31.5/033.jpg" "Cap 31.5/034.jpg" "Cap 31.5/035.jpg"
```

- O resultado sai numa cópia `<pasta> - limpo`.
- O script remove:
  - o banner da Cerise Scan no início de cada capítulo;
  - o bloco "Recrut Staff" no fim de cada capítulo;
  - os selos "Leia primeiro em SCTOON.NET" (no Cap 31);
  - os créditos e as páginas de "Projetos" da outra scan (no Cap 31.5).
- Mantém a capa oficial, o crédito do autor e o posfácio do autor (Cap 31.5).
- `selo_sctoon.png` e `selo_mascara.npy` precisam ficar ao lado do script.

## Passo 3: gerar as páginas A5 e o PDF

Versão em andamento (meta: no máximo 400 páginas, 2 colunas, colunas mais separadas, menos branco no topo e no rodapé):

```
python impressao/webtoon_para_paginas.py "<pasta> - limpo" --saida "Volume 1 - A5 2col 40mm" --colunas 2 --coluna-mm 40 --margem-mm 6 --vao-mm 8 --encher 0.9 --apertar 0.92 --dpi 500 --titulos --pdf
```

- Pela simulação, dá cerca de **386 páginas**, com colunas em média 90% cheias. Essa versão foi interrompida no meio e **ainda não foi gerada nem conferida**.

Versões já geradas antes (para comparar):

| Comando (diferenças) | Páginas |
|---|---|
| `--colunas 2 --coluna-mm 45` (margem 8, vão 4) | 488 |
| `--colunas 2 --coluna-mm 37 --margem-mm 6 --vao-mm 3 --titulos` | 392 (colunas coladas demais, muito branco) |
| `--colunas 3 --coluna-mm 0 --margem-mm 6 --vao-mm 3 --titulos` | 314 |

### Opções do conversor

- `--colunas` / `--coluna-mm`: número e largura das colunas (`0` = a maior que cabe).
- `--margem-mm`: margem da página. A gráfica não imprime cerca de 5 mm, então use no mínimo 6.
- `--vao-mm`: espaço entre as colunas.
- `--encher`: quão cheia a coluna precisa estar antes de procurar um ponto de quebra.
- `--apertar`: redução máxima aceita para caber mais um quadro.
- `--titulos`: escreve "Capítulo N" no topo da 1ª página de cada capítulo. Cada capítulo sempre começa numa página nova.
- `--dpi`: resolução de saída. 450–500 já aproveita todo o detalhe da imagem original, que tem 750 px de largura.
- `--cinza`: tons de cinza com contraste reforçado, para impressora laser preto e branco.
- **Regras do layout:**
  - só corta em faixas vazias entre os quadros;
  - trechos sem faixa vazia são reduzidos, ou, se a redução passar de 40%, cortados na linha mais lisa (fundo entre quadros).

## Gráfica / encadernação

- **Ideia atual:** livro colorido, A5, ~400 páginas, encadernação **colada ou costurada** (sem wire-o).
- **Mensagem enviada às gráficas:** "1 livro colorido tipo HQ, ~400 páginas A5 frente e verso, encadernação colada ou costurada, capa com laminação fosca, PDF pronto".
- **Anúncio no Mercado Livre:** A5+ com capa dura e wire-o, offset 90 g, limite de 220 folhas.
- **Arquivos grandes** (400–550 MB) vão por link do Google Drive.

## Pendências

1. Gerar e conferir a versão de 2 colunas de 40 mm (comando acima).
2. Capa e contracapa no formato que a gráfica pedir.
3. Decidir o nome da seção do Cap 31.5 (hoje sai como "Capítulo 31.5"; é o posfácio do autor).
