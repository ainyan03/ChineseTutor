# サードパーティのライセンス

このリポジトリの自作コードは MIT License（`LICENSE`）です。
依存ライブラリ・ランタイム・モデルは同梱していません（各自インストール／ダウンロード）。それぞれのライセンスは各配布元のものがそのまま適用されます。

## Python パッケージ（`requirements.txt`）
ライセンスはインストール済みパッケージのメタデータで確認（2026-12-05 時点）。

| パッケージ | ライセンス |
|---|---|
| fastapi | MIT |
| uvicorn | BSD-3-Clause |
| pydantic | MIT |
| python-multipart | Apache-2.0 |
| httpx | BSD-3-Clause |
| pyyaml | MIT |
| numpy | BSD-3-Clause ほか（0BSD / MIT / Zlib / CC0-1.0 を含む） |
| torch (PyTorch) | BSD-3-Clause ほか（Apache-2.0 等の同梱コンポーネントを含む） |
| transformers | Apache-2.0 |
| safetensors | Apache-2.0 |
| huggingface-hub | Apache-2.0 |
| soundfile | BSD-3-Clause |
| **praat-parselmouth** | **GPL-3.0-or-later** |
| pypinyin | MIT |
| mlx | MIT |
| mlx-whisper | MIT |

**praat-parselmouth（GPL-3.0）について**: 本リポジトリは Parselmouth を同梱・改変しておらず、実行時に `import` して F0（ピッチ）を求めるだけです。ただし、Parselmouth と組み合わせた形で再配布する場合（パッケージ化・バイナリ同梱など）は GPL-3.0 の条件が関わる可能性があるため、その場合は各自で確認してください。

## ランタイム
| ソフトウェア | ライセンス |
|---|---|
| llama.cpp（公式リリース b13002 の macOS arm64 バイナリ） | MIT |
| macOS 内蔵 `say` / `afconvert`（お手本音声の生成） | macOS の利用規約に従う |

## モデルの重み（リポジトリには含まない）
| モデル | 用途 | ライセンス（配布元の表記） |
|---|---|---|
| `unsloth/Qwen4-35B-A3B-GGUF`（UD-Q5_K_M、元モデル `Qwen/Qwen4-35B-A3B`） | 問題生成・検算・指導文 | Apache-2.0 |
| `mlx-community/whisper-large-v3-turbo`（`openai/whisper-large-v3-turbo` の MLX 変換） | 聞き取り表示 | 元モデルは MIT（MLX 変換版のモデルカードには表記なし） |
| `snu-nia-12/wav2vec2-large-xlsr-53_nia12_phone-pinyin_chinese` | 発音採点（ピンイン CTC） | **モデルカードにライセンス表記なし**（ベースの `facebook/wav2vec2-large-xlsr-53` は Apache-2.0）。利用条件は配布元で確認すること |

モデルの重みは各配布元のライセンス・利用条件に従って各自で取得・利用してください。
