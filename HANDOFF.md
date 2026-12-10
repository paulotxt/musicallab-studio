# Passagem de contexto — MusicalLab Studio (2026-12-10)

## Estado
- Fases F01–F07 concluídas, mais três etapas extras: Voz refinada, Decodificação sob demanda e Exportação. Detalhes em `docs/DEVELOPMENT_ROADMAP.md`; decisões em `docs/ARCHITECTURE.md` (ADR-001…022).
- Último commit: `281016a` (versão 0.2.0), na `main`, já enviado ao GitHub.
- Release **v0.2.0** publicada como a mais recente, com `MusicalLab.Studio_0.2.0_x64-setup.exe` (247,39 MiB, SHA-256 `8c2a1f6f…e157`). Já tem a exportação. A v0.1.0 continua publicada; o motor dela não sobe num banco já migrado para `0005_export_m4a`.
- O instalador 0.2.0 está em `apps/desktop/src-tauri/target/release/bundle/nsis/` (cópia com o nome da release em `build/release/`). Está instalado nesta máquina e passou:
  - `phase07_acceptance.py`: 14/14;
  - `export_installed_check.py`: 5/5.

## Pendências
1. ~~Ouvir o app~~: feito pelo usuário em 2026-12-10 (separação, mixer, velocidade/tom/metrônomo, música longa e exportação).
2. Licença do código: **proprietária** (decisão do usuário, 2026-12-10), em `LICENSE`. Em aberto: termos de uso no instalador (`bundle.licenseFile` do Tauri; texto deve passar por advogado) e se o repositório fica público.
3. Licenças marcadas VERIFICAR (`docs/LICENSE_AUDIT.md`, revisadas em 2026-12-10): Intel OpenMP no torch (DLL da Intel, sem lista de redistribuíveis achada); AAC (patente cobre também a decodificação usada na importação); pesos HTDemucs e Mel-Band RoFormer. O lv-chordia passou a OK com ressalva.
4. Opcional: assinatura de código; atualização automática; mensagem clara quando o banco é mais novo que o motor; parâmetros da separação; guardar mais de uma exportação.
5. Limpeza (só se o usuário pedir): 6 projetos "Teste Exportacao HHMMSS", 1 "Teste F07 135016" e 1 "Teste F07 160253" na biblioteca; `build/export-test/` (715 MB); `build/release/` (247 MB).

## Como rodar e testar
- Build da DLL do stretch: `engines\ai-engine\.venv\Scripts\python.exe infrastructure\scripts\build_stretch.py` (precisa do VS 2022 com C++).
- Runtime do motor: `setup-ffmpeg-lgpl.ps1`, depois `build_engine_runtime.py`, depois `npm run tauri:build` em `apps/desktop` (~10 min).
- App de dev com CDP na 9334: lançar **pelo Explorer**, com `explorer.exe build\export-test\dev_run.cmd`, ou `dev_run_packaged.cmd` para usar o motor empacotado. Lançado direto do shell do Claude, o Studio falha com HTTP 403 nos picos (virtualização MSIX).
- Aceitação da exportação: `engines\ai-engine\.venv\Scripts\python.exe tests\integration\export_acceptance.py OUT [--port 9334] [--long]`.
- App instalado: abrir com `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9333` e rodar os testes com o Python embutido (`%LOCALAPPDATA%\MusicalLab Studio\engine\python\python.exe -I`):
  - `phase07_acceptance.py --install-dir ... OUT`;
  - depois `export_installed_check.py OUT`.
- Suítes:
  - motor: `pytest` em `engines/ai-engine` (213 testes, 2 pulados);
  - front: `npx vitest run` (133) e `npx tsc --noEmit`;
  - Rust: `cargo test` (13).

## Armadilhas
- A música de teste repete a cada 8 s. Ao alinhar a gravação com o arquivo por correlação, limite a busca em volta da posição esperada.
- Com velocidade ou tom, exportação e reprodução não coincidem amostra a amostra (a grade de 128 quadros depende de onde o Play começou). Compare pelo espectro.
- Processos abertos pelo Claude enxergam uma cópia virtualizada de `%LOCALAPPDATA%`. Para ler os dados reais, use um `.cmd` lançado pelo Explorer.
- Regras do usuário: responder em português, curto; commit só quando ele pedir; não apagar projetos de teste; nada de upload de músicas; decisões de licença, custo ou ações irreversíveis vão para o usuário antes.
