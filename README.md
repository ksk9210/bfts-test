# ハワイ準備タスク → Google Chat 共有タスク一括登録

`data/hawaii_google_chat_tasks_final.csv`（221 行）を、Google Chat スペース「ハワイ準備」の
**共有タスク**として 1 行 1 件で登録するためのローカル実行スクリプトです。

ログイン済みの Chrome プロファイルを Playwright で操作します。

## なぜローカル実行なのか

Claude Code のリモート実行環境からは Google Chat に到達できないため、この方式にしています（実測値）。

| ホスト | curl | Chromium 実機 |
|---|---|---|
| `chat.google.com` | `CONNECT tunnel failed, 403` | `ERR_TUNNEL_CONNECTION_FAILED` |
| `accounts.google.com` | 302 | `ERR_CONNECTION_RESET` |
| `chat.googleapis.com` | 404（ホストは到達可・要認証） | — |

加えてリモート環境にはブラウザプロファイルが存在せず Google 未ログインです。
ログイン済みブラウザのあるご自身の PC で実行するのが最も確実です。

## セットアップ

```bash
git clone https://github.com/ksk9210/bfts-test.git
cd bfts-test
git checkout claude/hawaii-prep-tasks-bulk-egk0do

npm install
npx playwright install chrome     # Chrome 未導入の場合のみ

cp config.example.json config.json
```

`config.json` を環境に合わせて編集します。

| キー | 説明 |
|---|---|
| `spaceName` | スペース名。既定は `ハワイ準備` |
| `chromeUserDataDir` | Chrome のユーザーデータディレクトリ。空なら OS 既定値を自動使用 |
| `chromeProfileDirectory` | `Default` / `Profile 1` など。対象 Google アカウントでログイン済みのもの |
| `assigneeMap` | `父` / `母` に対応するスペースメンバーの**表示名**。空なら未割り当てで作成 |
| `setDueDates` | `false` にすると期限を設定しない |
| `delayMsBetweenTasks` | 1 件ごとの待機。既定 1200ms。0 にしないこと |

`chromeUserDataDir` の OS 既定値:

- macOS: `~/Library/Application Support/Google/Chrome`
- Windows: `%LOCALAPPDATA%\Google\Chrome\User Data`
- Linux: `~/.config/google-chrome`

## 実行手順

**Chrome を完全に終了してから**実行してください（プロファイルがロックされているため）。

```bash
npm run plan       # 1. 登録計画を確認（ブラウザ起動なし・安全）
npm run inspect    # 2. スペースを開き UI 要素とメンバー表示名を調査
npm run pilot      # 3. 先頭 3 件だけ実際に登録して動作確認
npm run run        # 4. 全件登録
```

**必ず 1 → 2 → 3 → 4 の順で進めてください。** 特に手順 3 で 3 件が正しく登録されることを
目視確認してから全件実行に移ってください。

## 動作仕様

CSV の指示をそのまま実装しています。

- **1 行 = 1 タスク。** まとめも細分化もしません。
- **`title` は CSV の値をそのまま使用。** 「を入れる」等の付け足しをしません。
- `details` を詳細、`due_date` を期限に設定します。
- `assignee_hint` が `父` / `母` の行は、`config.json` の `assigneeMap` に表示名が
  **明示的に設定されている場合のみ**担当者を設定します。空欄・`どちらでも`・
  候補を特定できない場合は未割り当てで作成します（推測はしません）。
- `status_hint` が `完了` の行は、作成後にチェックを入れて完了状態にします（対象 1 件）。
- 「必要なら」「持参するなら」「使用者のみ」等の行も**すべて登録します**。
- 重複防止を 2 段構えで行います。
  1. 実行開始時にスペースの既存タスクを読み取り、タイトル一致分をスキップ
  2. `.state/created.json` に成功分を記録し、再実行時にスキップ
  比較は NFKC 正規化 + 空白除去 + 小文字化で行い、表記ゆれを吸収します。
- **Google Chat スペース以外のデータには一切触れません。** 共有タスクとして作成できない
  場合はその場で停止し、個人 Google Tasks 等への代替登録は行いません。

## 中断・再開

途中で失敗しても `.state/created.json` に成功分が記録されているため、
同じコマンドを再実行すれば続きから再開されます。二重登録されません。

失敗時は `.debug/` にスクリーンショットとアクセシビリティツリーが保存されます。

## セレクタが合わない場合

**この点はご承知おきください。** Google Chat の DOM はクラス名が難読化されており、UI 変更も
頻繁です。かつ当方の実行環境から Google Chat に到達できないため、**このスクリプトは実画面に対する
動作検証ができていません。** セレクタは日本語 UI の一般的な表示名に基づく推定です。

操作対象はすべて「役割 + 表示名」で `src/selectors.js` に集約してあり、候補を配列で複数持たせて
います。ずれていた場合は次の手順で修正できます。

```bash
npm run inspect
```

実画面に存在する `role` / `name` の一覧が出力されるので、該当する表示名を
`src/selectors.js` の対応する項目に追記してください。

なお 3 件連続で失敗し 1 件も作成できていない場合、スクリプトは自動的に中断します
（壊れた状態で 221 件走り続けないための安全装置）。

`npm run inspect` の出力を共有していただければ、セレクタはこちらで修正します。

## 検証済みの範囲

この環境で実行して確認済みなのは CSV 解析と登録計画の生成までです。
`awk` による独立集計と完全一致しています。

```
CSV データ行数       : 221
登録予定タスク数     : 221   （CSV 内のタイトル重複なし）
完了状態にする予定   : 1     （【長女】フォーム式ライフベスト）
assignee_hint        : 父 14 / 母 14 / どちらでも 193
期限別               : 8/11=5, 8/12=14, 8/13=14, 8/14=166, 8/15=22
```

ブラウザ操作部分は未検証です。

## ファイル構成

```
src/hawaii-chat-tasks.js   メイン処理（CLI・登録ロジック・レポート）
src/selectors.js           UI セレクタ定義（UI 変更時はここだけ直す）
src/csv.js                 依存なしの RFC 4180 CSV パーサ（BOM 対応）
data/...csv                入力データ 221 行
config.example.json        設定テンプレート
```
