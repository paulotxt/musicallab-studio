<div align="center">

<img src="docs/images/logo.png" width="96" alt="Ícone do MusicalLab Studio" />

# MusicalLab Studio

**Estúdio de estudo musical com IA que roda inteiro no seu computador.**
Separe os instrumentos de uma música, mude velocidade e tom, veja batidas e acordes em tempo real, sem enviar áudio para nenhum servidor.

![Windows 11](https://img.shields.io/badge/Windows%2011-x64-0078D4?logo=windows11&logoColor=white)
![Versão](https://img.shields.io/badge/vers%C3%A3o-0.2.0-7C5CFF)
![100% local](https://img.shields.io/badge/IA-100%25%20local-22C55E)
![Tauri 2](https://img.shields.io/badge/Tauri-2-FFC131?logo=tauri&logoColor=black)
![PyTorch](https://img.shields.io/badge/PyTorch-2.14-EE4C2C?logo=pytorch&logoColor=white)

[**Baixar para Windows**](https://github.com/paulotxt/musicallab-studio/releases/latest) · [Como instalar](#-instalação) · [Documentação](#-documentação)

<br />

<img src="docs/images/studio.png" alt="Music Studio: forma de onda, acordes, stems separados, mixer e painéis de tempo e harmonia" width="900" />

</div>

---

## ✨ O que ele faz

| | Recurso | Detalhes |
|---|---|---|
| 🎚️ | **Separação de stems** | Bateria, baixo, voz e outros (HT Demucs), 6 stems com guitarra e piano, versão *fine-tuned* e **Voz refinada** (Mel-Band RoFormer) |
| 🎛️ | **Mixer** | Volume, mute, solo, pan e medidores por instrumento, durante a reprodução |
| ⏱️ | **Velocidade e tom** | Independentes e em tempo real: estude devagar sem mudar a afinação, ou transponha sem mudar o andamento |
| 🥁 | **Tempo** | BPM, batidas e tempos fortes (Beat This!), metrônomo, contagem antes de tocar, *tap tempo* |
| 🎼 | **Harmonia** | Acordes com tempo e confiança, tonalidade e modulações, partes da música (A, B, C…), transposição dos nomes e cifra por compasso em `.txt` |
| 🔁 | **Prática** | Loop de trechos, marcadores, "repetir esta parte", navegação de acorde em acorde |
| 💾 | **Exportação** | Mixagem ou stems separados, com a velocidade e o tom que você ouve, em WAV, FLAC, MP3 ou AAC/M4A; mostra pico e aviso de clipping |
| ⚡ | **GPU opcional** | Funciona só com o processador; com placa NVIDIA, o app oferece baixar a aceleração CUDA |

Formatos aceitos: MP3, WAV, FLAC, M4A, AAC e OGG. O arquivo original nunca é alterado.

<div align="center">
<img src="docs/images/separation.png" alt="Tela de separação: escolha da música e do modelo, modelos disponíveis com tamanho e licença" width="820" />
</div>

## 🔒 Privacidade

- Todo o processamento acontece no seu computador. Nenhuma música sai da máquina.
- A internet só é usada quando **você** pede para baixar um modelo de IA, sempre do servidor oficial do projeto que o publicou, conferido por SHA-256.
- Sem conta, sem telemetria, sem anúncios.

## 💻 Instalação

### Requisitos

| | Mínimo | Recomendado |
|---|---|---|
| Sistema | Windows 11 64 bits (testado)¹ | Windows 11 64 bits |
| Memória | 8 GB | 16 GB |
| Disco | ~1,2 GB para o app + 80 MB a 1 GB por modelo | SSD |
| Placa de vídeo | Não é necessária | NVIDIA com driver recente (CUDA 13), para separar muito mais rápido |

¹ Windows 10 64 bits com o WebView2 deve funcionar, mas ainda não foi testado.

### Passo a passo

1. Baixe **`MusicalLab.Studio_0.2.0_x64-setup.exe`** (~247 MB) na página de [**Releases**](https://github.com/paulotxt/musicallab-studio/releases/latest).
2. Execute o instalador. Ele instala só para o seu usuário e **não pede administrador**.
3. O instalador ainda não tem assinatura digital, então o Windows pode mostrar *"O Windows protegeu o computador"*. Clique em **Mais informações → Executar assim mesmo**.
4. Abra o **MusicalLab Studio** pelo atalho na área de trabalho ou no menu Iniciar.

### Primeiro uso

1. Vá em **Separação** e clique em **Baixar** no modelo recomendado (HT Demucs, 80 MB). Para batidas e acordes, baixe também **Beat This!** e **lv-chordia**.
2. No **Dashboard**, clique em **Importar música** e escolha um arquivo.
3. Separe a música e abra no **Music Studio**.

> **Tem placa NVIDIA?** Na tela Separação aparece o item **Aceleração GPU (NVIDIA CUDA)**. Ele baixa cerca de 2 GB, uma vez só. Depois, clique em **Reiniciar motor** e a separação passa a usar a placa de vídeo.

### Desinstalar

Configurações do Windows → **Aplicativos** → **MusicalLab Studio** → Desinstalar. Seus projetos e modelos ficam em `%LOCALAPPDATA%\com.musicallab.studio`; apague essa pasta se quiser remover tudo.

## 🧱 Como é feito

```
┌──────────── App desktop (Tauri 2 + Rust) ────────────┐
│  Interface React + TypeScript · Web Audio · worklets │
│  Proxy local autenticado · supervisor do motor       │
└───────────────────────┬──────────────────────────────┘
                        │ 127.0.0.1 + token de sessão
┌───────────────────────▼──────────────────────────────┐
│  Motor de IA (Python embutido · FastAPI · PyTorch)   │
│  Demucs · RoFormer · Beat This! · lv-chordia         │
│  FFmpeg (LGPL) · SQLite · fila de jobs               │
└──────────────────────────────────────────────────────┘
```

O instalador leva o Python oficial embutido, o PyTorch para processador e o FFmpeg em versão LGPL: não é preciso instalar nada antes. Detalhes em [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## 🛠️ Para desenvolvedores

| Pasta | Conteúdo |
|---|---|
| `apps/desktop` | Interface React + TypeScript e shell Tauri 2 (`src-tauri`) |
| `engines/ai-engine` | Motor Python local (FastAPI, SQLite, jobs, IA) |
| `packages/shared-types` | Tipos TypeScript dos contratos da API |
| `infrastructure` | Scripts de FFmpeg, runtime do motor e teste no Windows Sandbox |
| `tests/integration` | Testes de aceitação no app real |
| `docs` | Plano, arquitetura, contratos, licenças e testes |

```powershell
npm run dev        # app em modo desenvolvimento
npm test           # pytest + vitest + cargo test
npm run typecheck
```

Preparar o ambiente e gerar o instalador: [`docs/development/SETUP.md`](docs/development/SETUP.md).

## 📚 Documentação

- [Plano e fases](docs/MASTER_PLAN.md) · [Roadmap e resultados](docs/DEVELOPMENT_ROADMAP.md)
- [Arquitetura e decisões (ADRs)](docs/ARCHITECTURE.md) · [Motor de áudio](docs/AUDIO_ENGINE.md)
- [Modelos de IA](docs/AI_MODELS.md) · [Contratos da API](docs/API_CONTRACTS.md) · [Banco de dados](docs/DATABASE_SCHEMA.md)
- [Estratégia de testes](docs/TESTING_STRATEGY.md) · [Auditoria de licenças](docs/LICENSE_AUDIT.md)

## 🗺️ Estado

Versão **0.2.0**. As sete fases do plano estão concluídas, cada uma com critério de aceitação executado no app real, e a exportação de áudio entrou nesta versão:

`✅ Fundação` `✅ Importação e player` `✅ Separação` `✅ Mixer` `✅ Ferramentas musicais` `✅ Inteligência musical` `✅ Distribuição` `✅ Exportação`

Próximos passos: **letra sincronizada** e **gravação de prática**.

## ⚖️ Licenças

O MusicalLab Studio usa componentes de código aberto, cada um com sua licença (lista completa em [`docs/LICENSE_AUDIT.md`](docs/LICENSE_AUDIT.md) e no arquivo `THIRD_PARTY_NOTICES.txt` que vai junto com o app). Os modelos de IA não acompanham o instalador: cada um é baixado do seu autor, e o app mostra a licença ao lado do botão de download.

O código deste repositório é proprietário: todos os direitos reservados (veja [`LICENSE`](LICENSE)). Ele está visível, mas não pode ser usado, copiado nem redistribuído sem autorização do autor.
