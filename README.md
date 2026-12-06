# ChineseTutor（個人用 中国語学習アプリ）

Apple Silicon Mac を推論サーバー、iPhone を学習端末にする個人用の中国語（普通话）学習 PWA です。
問題の生成・検算、発音の採点、聞き取り、指導文の生成まで **すべて Mac 上のローカルで動きます**（クラウド API は使いません）。

- ライセンス: 自作コードは [MIT](LICENSE)。依存ライブラリ・モデルのライセンスは [NOTICES.md](NOTICES.md) を参照
- 状態: 個人用の試作です。発音採点は学習者音声での較正をしていません（下記「限界」参照）

## 構成と仕組み

| 部品 | 内容 |
|---|---|
| LLM | `unsloth/Qwen4-35B-A3B-GGUF` の **UD-Q5_K_M**（2 分割 GGUF、合計 約 39.5 GiB）を **llama.cpp**（`llama-server`、127.0.0.1:8081 のみで待受）で実行 |
| 問題生成 | LLM でテーマ・場面に沿った短文を生成 → 別プロンプト（温度 0）で自然さ・訳・読みを検算し、修正／除外してから保存。ピンインは `pypinyin` で決定的に付与 |
| 発音評価 | wav2vec2（`snu-nia-12/wav2vec2-large-xlsr-53_nia12_phone-pinyin_chinese`、ピンイン CTC）で **全文・全音節・全音素** を強制アライメントし、GOP 近似でスコア化。声調は同一韻母の 1〜5 声の事後確率で判定。Parselmouth で F0 を取り、お手本（macOS 内蔵 TTS「Tingting」）とピッチ曲線を重ねて表示 |
| 聞き取り | `mlx-community/whisper-large-v3-turbo`（mlx-whisper）で何と聞こえたかを表示（採点には使わない） |
| 指導文 | 採点結果のうちスコアの低い箇所だけを LLM に渡し、**弱点上位 2 点** を短い日本語で返す（＋ミニマルペア 1 組） |
| 学習管理 | SQLite（`data/tutor.sqlite3`）＋簡易 SRS（SM-2 変形） |
| API / UI | FastAPI（HTTP :8000 / 自己署名 HTTPS :8843）と、素の JS の PWA（`web/`） |

## 前提環境

- **Apple Silicon Mac**（M1 Max 64GB で開発・実測）。モデルが約 39.5 GiB あるため **メモリ 64GB 推奨**
  - 実測: llama-server の RSS 約 27〜29 GiB、API プロセス（wav2vec2 + Whisper）約 3.4 GiB
- ストレージ: モデル類で約 45 GB 以上の空き
- macOS 内蔵コマンド: `say`（中国語音声 Tingting）、`afconvert`、`openssl`
- **Python 3.11**（開発環境は [uv](https://github.com/astral-sh/uv) で作成した venv）
- **llama.cpp**: 公式リリース **b13002** の macOS arm64 バイナリで動作確認（Qwen4 対応が入ったビルドが必要）
- iPhone（Safari）。Mac と同じ LAN、または同じ Tailscale テイルネットに接続できること

## セットアップ

以下はリポジトリを clone したディレクトリ（例 `~/ChineseTutor`）で実行します。

### 1. Python 環境

```bash
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -r requirements.txt
```

（uv を使わない場合は `python3.11 -m venv .venv && .venv/bin/pip install -r requirements.txt`）

### 2. llama.cpp

[llama.cpp のリリースページ](https://github.com/ggml-org/llama.cpp/releases) から macOS arm64 版（b13002 で確認）を取得し、`runtime/` に展開します。`scripts/start_llm.sh` は `runtime/llama-b13002/llama-b13002/llama-server` を起動します。

```bash
mkdir -p runtime/llama-b13002
tar xzf llama-b13002-bin-macos-arm64.tar.gz -C runtime/llama-b13002
```

別のビルドやパスを使う場合は `scripts/start_llm.sh` の `BIN` を書き換えてください。

### 3. モデルのダウンロードと配置

```bash
# LLM（約 39.5 GiB）→ models/Qwen4-35B-A3B-GGUF/UD-Q5_K_M/
.venv/bin/hf download unsloth/Qwen4-35B-A3B-GGUF --include "UD-Q5_K_M/*" --local-dir models/Qwen4-35B-A3B-GGUF

# 発音採点用 wav2vec2（fairseq 形式を安全に読み込み、HF 形式の safetensors に変換）→ models/ctc-pinyin/
.venv/bin/python scripts/convert_ctc_model.py snu-nia-12/wav2vec2-large-xlsr-53_nia12_phone-pinyin_chinese models/ctc-pinyin
```

- Whisper（`mlx-community/whisper-large-v3-turbo`）は初回起動時に Hugging Face のキャッシュへ自動ダウンロードされます。
- モデルのファイル名・エイリアスを変える場合は `scripts/start_llm.sh` の `MODEL` / `ALIAS`（環境変数で上書き可）と `config.yaml` の `llm.model` を合わせます。

### 4. 設定ファイル

```bash
cp config.example.yaml config.yaml
```

`config.yaml` は git 管理外です。LLM のエンドポイント、Whisper のモデル、お手本音声の声、ポートを設定します（`scripts/start_all.sh` は `config.yaml` が無ければサンプルから自動でコピーします）。IP アドレスは設定ファイルには書かず、次の証明書にだけ入ります。

### 5. HTTPS 用の証明書

iPhone の Safari でマイクを使うには HTTPS が必要なため、自己署名のローカル CA とサーバー証明書を作ります。

```bash
scripts/make_certs.sh                 # Wi-Fi(en0) の IP で発行
scripts/make_certs.sh <YOUR_MAC_IP>   # IP を明示する場合
```

- 証明書の SAN には指定した IP、`127.0.0.1`、`localhost`、`<Macのローカルホスト名>.local` が入ります。`tailscale` コマンドがあれば、その Mac の **Tailscale IP も自動で追加**されます。
- Mac の IP が変わったら再実行してサーバーを再起動してください（CA はそのままなので iPhone 側の再設定は不要）。
- `certs/` の鍵・証明書は git 管理外です。公開しないでください。

### 6. 起動・停止

```bash
scripts/start_all.sh   # llama-server(127.0.0.1:8081) の読み込み完了を待ってから API(0.0.0.0:8000 / 8843) を起動
scripts/stop_all.sh    # 両方停止
```

ログは `logs/` に出ます。起動完了まで約 10 秒（モデルがディスクキャッシュに載っている場合）。wav2vec2 と Whisper は API 起動時に裏で先読みします。

- **LLM の自動休止**: アプリが 30 分使われないと（`app/llm_proc.py` の `LLM_IDLE_UNLOAD_SEC`）、API サーバーは動かしたまま llama-server だけを停止してメモリを解放します。次に問題生成や音読の指導文が必要になると自動で起動し、読み込み完了を待ってから処理します（ホームの表示は「休止中」→「LLMを読み込んでいます…」）。ドリル開始・録音開始の時点で先読みを始めます。生成・指導文の処理中は止めません。状態確認用の定期ポーリング（`/api/version`, `/api/llm/status`）は「利用」に数えません。
- **古い画面の自動更新**: サーバーを再起動すると起動 ID が変わり、開いたままの画面は前面に戻ったとき／約 45 秒ごとの確認で検知して 1 回だけ再読み込みします（録音中・解析待ち・発音結果の表示中は、それが終わって画面を移ったときに再読み込み）。Service Worker の新しい版も同様に反映されます。

## iPhone からのアクセス

| 用途 | URL |
|---|---|
| 録音・音読採点あり（HTTPS） | `https://<YOUR_MAC_IP>:8843/` |
| 閲覧・ドリルのみ（HTTP、録音不可） | `http://<YOUR_MAC_IP>:8000/` |

- `<YOUR_MAC_IP>` は同じ LAN なら Mac の LAN IP、外出先なら Mac の **Tailscale IP**（iPhone も同じテイルネットに参加）を使います。
- **初回のみ、自己署名 CA を iPhone に信頼させる必要があります**:
  1. Safari で `http://<YOUR_MAC_IP>:8000/ca.crt` を開き、プロファイルをダウンロード
  2. 設定 › 一般 › VPNとデバイス管理 でプロファイルをインストール
  3. 設定 › 一般 › 情報 › 証明書信頼設定 で「ChineseTutor Local CA」をオン
  4. `https://<YOUR_MAC_IP>:8843/` を開き、共有メニューから「ホーム画面に追加」
- ルーターのポート開放などでインターネットに公開しないでください（認証機能はありません）。

## 使い方

### ホーム（今日の進捗）
- **今日の進捗**: 今日自己評価したカード数 / 1 日のゴール（既定 5 枚。`app/main.py` の `DAILY_GOAL` で変更）と進捗バー。達成すると「今日は完了 ✓」
- **連続学習日数**・**復習待ち**・**今日の音読回数**、今月の **学習カレンダー**（● 学習した日、✓ ゴール達成日）。学習日は自己評価か音読の記録がある日（「次へ」で飛ばしただけの日は数えない）
- **つづきからはじめる**: ドリルの途中で閉じても、同じ日なら続きの問題から再開できます（出題の並びと位置を端末の localStorage に保存。日付が変わった・今の問題が評価済みなら破棄して通常の一覧から）

### 今日のドリル
ホームの「今日のドリルを始める」で、復習期限が来た問題 → 新規問題（最大 10 件）の順に出題されます（途中データがあれば続きから）。

1. 日本語文を見て中国語を思い出す
2. 「答えを見る」で漢字・ピンイン・メモを表示（お手本を自動再生、「🔊 お手本」で再生）。お手本は採点の基準と同じサーバー側の音声（macOS TTS）で、取得できないときは端末内蔵の読み上げ。iOS 17 以降は `navigator.audioSession` で再生用セッションにするため、消音スイッチがオンでも鳴る想定（実機で要確認）
3. 自己評価ボタンで次へ進む:
   - **もう一度** … 10 分後に再出題（ページを開き直したときの「今日」の一覧に入る）
   - **難しい / OK / 簡単** … 1 日後 → 3 日後 → 以降は間隔を伸ばして再出題（簡単は間隔 1.3 倍）
4. **「次へ ›」** … 自己評価をせずに次のカードへ（答えを見る前でも可）。SRS は更新されず、問題は未回答のまま残ります

### 音読と発音フィードバック
ドリル画面左下の「🎙 押して話す」を **押している間だけ** 録音し、指を離すと送信します（HTTPS 接続時のみ。音声ファイルの選択でも可。0.5 秒未満は送らず、最長 60 秒で自動停止）。数秒〜10 秒程度で結果画面になります。

- マイクの入力が無音（全サンプル 0 など、ピーク -60 dBFS 未満）のときは採点せず「音声が録れていませんでした」と表示します（録音中も 1.5 秒たって無音なら警告。iOS で録音用の音声セッションが無音になる場合は、その端末では自動でブラウザ任せの設定に切り替えて録り直します）
- 総合スコア、音節ごとのスコアと指摘（声母・韻母・声調。確信度が低いものは「要確認」）。各音節のスコア = 音素スコア ×（0.7 + 0.3 × 声調スコア/100）で、声調が外れると最大 30% 減。総合はその全音節の平均（軽声など声調を判定しない音節は音素スコアのまま平均に含める）。結果には内訳（音素・声調）も表示
- お手本と自分のピッチ曲線の重ね表示
- Whisper の聞き取り結果
- 指導文: 良くない箇所のうち **影響の大きい上位 2 点だけ**。全体が崩れている場合はその旨を一言添える
- ミニマルペア・ドリル（🔊 で再生）
- 「同じ問題に戻る」「もう一度音読」「**次の問題へ ›**」で続ける

### 発音レッスン
下部ナビの「レッスン」で、音そのもの（声母・韻母・声調の対立）を短い語で集中練習します。固定カリキュラム（`app/lessons.py`、7 レッスン・各 6 語）で、LLM 生成ではありません。

- そり舌音 zh・ch・sh と z・c・s ／ n と l ／ ü の音（u との対比）／ 韻尾 -n と -ng ／ j・q・x ／ 声調 1（同じ音節を声調だけ変えて）／ 声調 2（2 音節の声調ペア）
- 語を 1 つずつ表示し、🔊 でお手本（採点の基準と同じサーバー側の音声）、左下の 🎙 を押している間だけ録音 → その場で総合点・内訳（音素・声調）・音節ごとの指摘を表示。「もう一度」「次へ」で進み、最後にまとめ（平均点と一番低かった語）
- 採点は `/api/pronounce` に `lesson_item` を渡す現行方式（全文・声調込み）。指導文の LLM は使いません
- 語は 2 音節が中心です。1 音節だけ（妈・麻・马・骂 など）でも採点はできますが、声調の判定が不安定（お手本の TTS 自身でも 1 声が 3 声と判定される）ため、対象の音節を 1 音節目に置いた 2 音節語にしています
- 各語のピンインは起動時に pypinyin（採点側の期待値）と照合します（`.venv/bin/python scripts/check_lessons.py`、`--score` でお手本 TTS 自身の点も一覧）
- レッスンの語はドリルの問題（items）や SRS に入らず、今日の一覧・復習に混ざりません。録音は発音履歴に `lesson_item` 付きで残り、ドリルの音読数・平均には含めません（学習した日・カレンダーには「レッスン N」として数えます）。一覧の実施状況（未実施／途中／実施済み、各語のベストの平均・最新の平均）はこの履歴から集計します

### 問題の追加生成
ホームの「問題を追加生成」でテーマ・場面（カンマ区切り）・件数を指定すると、ローカル LLM が生成 → 検算して追加します（5 件で十数秒）。初期データとして「深圳出張」テーマの例文 24 件が入っています（`app/seed.py`）。

## プライバシー

- 学習履歴（SQLite）、録音した音声、お手本音声のキャッシュは **Mac の `data/` 配下にのみ保存** され、外部に送信しません。LLM・音声認識・発音採点もすべてローカル推論です。
- `data/`、`logs/`、`certs/`、`config.yaml`、モデル類は `.gitignore` で除外しており、**このリポジトリには含まれません**。fork や push の際も、これらをコミットしないよう注意してください。
- モデルの初回ダウンロード時のみ Hugging Face への通信が発生します。

## ディレクトリ構成

```
app/            FastAPI サーバー（main.py: API、pronounce.py: 発音採点、llm.py: LLM 呼び出しとプロンプト、db.py: SQLite と SRS、seed.py: 初期問題、lessons.py: 発音レッスンの固定カリキュラム）
web/            iPhone 向け PWA（index.html / app.js / style.css / sw.js）
scripts/        起動・停止、llama-server 起動、証明書発行、wav2vec2 モデル変換、LLM ベンチ
config.example.yaml   設定サンプル（config.yaml にコピーして使う）
requirements.txt      Python 依存
NOTICES.md            依存ライブラリとモデルのライセンス
# 以下は git 管理外（各自作成）
models/   runtime/   data/   logs/   certs/   .venv/   config.yaml
```

## API（概要）
- `GET /api/today` 復習期限・新規・今日の回答数・テーマ一覧
- `POST /api/generate` `{theme, scenes[], count}` 問題の生成と検算
- `POST /api/answer` `{item_id, quality(0-5), mode}` SRS 更新
- `POST /api/pronounce` multipart `audio`(WAV) + `item_id`・`text`・`lesson_item`（発音レッスンの語 id）のいずれか → 採点・ピッチ比較・聞き取り・指導文（`elapsed.stages` に段階別の所要時間）
- `GET /api/version` 起動 ID とコードの版（古い画面の検知用）
- `GET /api/llm/status` / `POST /api/llm/warm` LLM の状態（ready / loading / unloaded / stopping / error）と先読み
- `GET /api/stats` 今日の進捗・ゴール・連続学習日数・復習待ち・今月の学習日（ホームのダッシュボード用）
- `GET /api/drill/state?ids=&since=` 再開用（保存した問題が存在するか・評価済みか）
- `GET /api/lessons` 発音レッスンの一覧と実施状況、`GET /api/lessons/{id}` レッスンの語と各語の成績
- `GET /api/items`, `GET /api/health`, `GET /api/ref_audio?text=`, `GET /api/pronounce/history`, `GET /ca.crt`

## 実測（M1 Max 64GB）
- LLM 生成速度: 約 43〜47 tokens/s
- 音読 1 回の解析: 音響分析 約 0.2〜0.6 秒、Whisper 0.4〜3 秒（並列）、指導文 1〜6 秒。合計で概ね 1〜8 秒

## 発音評価の限界
- CTC モデルはネイティブ音声で学習されたもので、学習者音声での較正はしていません。macOS TTS の自己比較でも数か所「要確認／指摘」が出る程度の誤検出があります。
- 第 3 声の連続・「一」「不」の変調は簡易規則です（変調前の本来声調で読んだ場合は許容）。
- LLM の指導文は測定結果に基づくよう制約していますが、調音の説明に誤りが混じることがあります。

## ライセンス
自作コードは [MIT License](LICENSE)（© necobit）。依存ライブラリ・llama.cpp・モデルの重みはリポジトリに含めておらず、それぞれ配布元のライセンスに従います。詳細と注意点（praat-parselmouth は GPL-3.0、wav2vec2 ピンインモデルはモデルカードにライセンス表記なし 等）は [NOTICES.md](NOTICES.md) を参照してください。
