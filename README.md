# PipWebAdmin

[![tests](https://github.com/monou-jp/PipWebAdmin-OSS/actions/workflows/tests.yml/badge.svg)](https://github.com/monou-jp/PipWebAdmin-OSS/actions/workflows/tests.yml)
[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](LICENSE)

PipWebAdmin は、Web ブラウザから Python のパッケージマネージャー **pip** を操作・管理するための Web アプリケーションです。
共有レンタルサーバー（CGI 環境）など、SSH やターミナル操作が制限されている環境での利用を主な対象としています。

- デモ: <https://pipwebadmin.monou.jp>（デモモードで動作しています）

![ダッシュボード](docs/asset/img/ss_dashboard.png)

## 特徴

- **パッケージ管理** — 一覧・検索・並べ替え、インストール、更新、削除、バージョン変更（ダウングレード）
- **一括操作** — 「すべて更新」や、選択したパッケージの一括更新・一括削除
- **ページ遷移なしの操作** — 実行中の経過時間表示、完了通知、pip の出力表示
- **アップデート確認** — PyPI の最新バージョンと比較して更新可能なパッケージを表示（CGI でも動作）
- **インストール前の確認** — 入力候補 → パッケージ概要・ライセンス・対応 Python・バージョン一覧のプレビュー → インストール
- **安全な削除** — 依存しているパッケージがある場合は削除前に警告。PipWebAdmin 自身の依存パッケージは削除不可
- **バージョン指定** — `requests==2.31.0` / `django>=4.2,<5` / `uvicorn[standard]` などに対応
- **requirements.txt エクスポート**、**操作ログ（検索・絞り込み）**
- **使いやすい UI** — ライト／ダークモード自動切り替え、スマートフォン対応、キーボード操作（`/` で検索）
- **セキュリティ** — 初期パスワードの自動生成と初回変更の強制、ブルートフォース対策、CSRF 対策、
  コマンド／オプションインジェクション対策、CSP 等のセキュリティヘッダー、自分自身の依存パッケージの削除防止
- **デモモード** — 実際の環境を変更せずに UI を試せるモード
- **軽量** — Bottle / Jinja2 / peewee / itsdangerous のみに依存。データベースは SQLite。
  画面の CSS / JavaScript / アイコンはすべて同梱しており、外部 CDN を読み込みません

## 動作要件

- Python 3.9 以上
- pip（未インストールの場合は画面から get-pip.py で導入できます）
- 依存ライブラリ: `bottle`, `Jinja2`, `peewee`, `itsdangerous`（[requirements.txt](requirements.txt)）
- サーバーから `pypi.org` へ HTTPS で接続できること

> PipWebAdmin は **自分自身を実行している Python 環境**（`sys.executable`）のパッケージを管理します。
> 別の Python 環境を管理したい場合は、その環境で PipWebAdmin を起動してください。

## クイックスタート（ローカル PC で試す）

```bash
git clone https://github.com/monou-jp/PipWebAdmin-OSS.git
cd PipWebAdmin-OSS

# 仮想環境の利用を推奨（管理対象もこの仮想環境になります）
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

pip install -r requirements.txt
python index.py
```

ブラウザで <http://127.0.0.1:8080> を開きます。初回起動時に管理者アカウントが作成されます。

- ユーザー名: `admin`
- パスワード: `data/initial_admin_password.txt` に記載されたランダムな文字列

初回ログイン後にパスワードの変更を求められます。変更が完了すると `initial_admin_password.txt` は自動的に削除されます。

まず UI だけ試したい場合は、ルートディレクトリに空ファイル `demo.flag` を作成してから起動するとデモモードになります（pip は一切実行されません）。

### 起動オプション

```bash
python index.py --host 0.0.0.0 --port 9000   # 待ち受けアドレス・ポートの変更
python index.py --debug                      # 開発用（自動リロード）。本番では使用しないでください
python index.py --server waitress            # 別の WSGI サーバーを使用（要インストール）
python index.py --reset-password             # admin のパスワードを再発行
```

> 開発用サーバーは既定で `127.0.0.1` のみで待ち受けます。外部に公開する場合は必ず HTTPS のリバースプロキシを前段に置いてください。

## 共有サーバー（CGI）への導入

ロリポップ!、さくらのレンタルサーバ、エックスサーバーなど、Python CGI が使えるサーバー向けの手順です。

1. **依存ライブラリをインストール**
   SSH が使える場合は `python3 -m pip install --user -r requirements.txt`。
   SSH が使えない場合は、ローカル PC で `pip install --target lib -r requirements.txt` を実行し、
   できた `lib/` ディレクトリを一緒にアップロードしてください（`index.py` は `lib/` を自動で読み込みます）。
   その際、`data/.htaccess` を `lib/.htaccess` としてコピーし、Web からアクセスできないようにしてください。

2. **ファイルをアップロード**
   リポジトリの内容をサーバーの公開ディレクトリ（例: `public_html/pipwebadmin/`）にアップロードします。
   `.git/`、`docs/`、`tests/` はアップロード不要です。
   **改行コードは LF のまま**アップロードしてください（CRLF になると `index.py` の 1 行目が壊れ、500 エラーになります）。
   FTP クライアントの「アスキーモード」での転送、Windows で改行を変換するエディタでの保存に注意してください。

3. **パーミッションを設定**
   ```bash
   chmod 755 index.py index.cgi     # 実行権限（サーバーにより 700 / 705 を指定）
   chmod 700 data                   # データディレクトリは書き込み可能に
   ```

4. **Python のパスを確認**
   `index.py` / `index.cgi` の 1 行目は `#!/usr/bin/env python3` です。サーバーの指定がある場合は
   `#!/usr/local/bin/python3` などに書き換えてください。`.py` が CGI として実行されないサーバーでは `index.cgi` を使用します。

5. **.htaccess を確認**
   同梱の `.htaccess` は `config.ini`・`*.flag` などへのアクセスを拒否します。また `data/`・`pipwebadmin/`・`views/`・`tests/`
   にはそれぞれアクセス拒否の `.htaccess` が入っています。**ブラウザで `https://example.com/pipwebadmin/data/pip_manager.db`
   にアクセスし、403 / 404 になることを必ず確認してください。**
   500 エラーになる場合は、ホスティング側で許可されていないディレクティブを `.htaccess` からコメントアウトしてください。

6. **アクセスして初期パスワードでログイン**
   `https://example.com/pipwebadmin/index.py` にアクセスします。初期パスワードは FTP 等で
   `data/initial_admin_password.txt` を開いて確認してください。

7. **設定画面で `--user` を有効のままにする**
   共有サーバーではシステム領域に書き込めないため、`--user`（既定で有効）を使用します。

> **CGI での注意**
> - パッケージのインストールは CGI の実行時間制限（サーバーにより 30〜120 秒程度）を超えると中断されます。
>   numpy のような大きなパッケージや、ビルドが必要なパッケージは失敗する場合があります。
> - 可能であれば `data_dir` を公開ディレクトリの外に設定してください（[設定](#設定)）。
> - 必ず HTTPS でアクセスしてください。

## その他の WSGI サーバー

`index.py` は WSGI アプリケーション `application` を提供します。

```bash
pip install gunicorn
gunicorn --bind 127.0.0.1:8080 "index:application"
```

Passenger（`passenger_wsgi.py` で `from index import application`）や mod_wsgi でも利用できます。
リバースプロキシのサブパスで公開する場合は、`SCRIPT_NAME` を正しく渡してください。

> pip の実行中はリクエストがブロックされるため、ワーカーのタイムアウトは `pip_timeout` より長く設定してください。

## 設定

設定は次の優先順位で読み込まれます。すべて省略可能です。

1. 環境変数 `PIPWEBADMIN_<キー名大文字>`（例: `PIPWEBADMIN_DATA_DIR=/home/me/pwa-data`）
2. アプリケーションディレクトリの `config.ini`（[config.example.ini](config.example.ini) をコピーして作成）
3. 既定値

| キー | 既定値 | 説明 |
| --- | --- | --- |
| `data_dir` | `data` | DB・ログ・キャッシュ・秘密鍵の保存先。CGI では公開ディレクトリ外を推奨 |
| `secret_key` | 自動生成 | セッション署名鍵。未指定時は `data/secret_key` に自動生成 |
| `admin_password` | 自動生成 | 初回 DB 作成時の admin パスワード。未指定時はランダム生成し初回変更を強制 |
| `demo_mode` | `false` | デモモード（`demo.flag` ファイルでも有効化可能） |
| `demo_username` / `demo_password` | `demo` / `demo` | デモモードで使うアカウント（ログイン画面に表示されます） |
| `pip_timeout` | `300` | インストール・更新・削除のタイムアウト（秒） |
| `pip_query_timeout` | `60` | 一覧・詳細・バージョン取得のタイムアウト（秒） |
| `cache_expiry` | `86400` | パッケージ情報キャッシュの有効期間（秒） |
| `session_lifetime` | `86400` | ログインセッションの有効期間（秒） |
| `cookie_secure` | `auto` | Cookie の Secure 属性（`auto` は HTTPS アクセス時のみ付与） |
| `login_max_attempts` | `5` | この回数ログインに失敗すると IP アドレスを一時ロック |
| `login_lockout_seconds` | `900` | ロック期間（秒） |
| `pypi_simple_url` | `https://pypi.org/simple/` | 入力補完用のパッケージ名一覧の取得元 |
| `pypi_json_url` | `https://pypi.org/pypi/{name}/json` | パッケージ情報の取得元 |
| `protected_packages` | （空） | 削除を禁止する追加パッケージ（カンマ区切り） |

`pip`, `setuptools`, `bottle`, `jinja2`, `markupsafe`, `peewee`, `itsdangerous` は PipWebAdmin 自身の動作に必要なため、常に削除できません。

## 使い方

![インストール画面](docs/asset/img/ss_install.png)

| 画面 | 内容 |
| --- | --- |
| パッケージ | インストール済みパッケージの一覧。名前で絞り込み、「更新可能」だけを表示、並べ替えができます。「更新を確認」で全パッケージの最新版を PyPI から取得し、各行の「更新」や「すべて更新」で更新します。チェックボックスで選択して一括更新・一括削除もできます。行の「…」メニューから詳細・PyPI・削除 |
| インストール | パッケージ名を入力すると候補が表示されます。選ぶと概要・ライセンス・対応 Python・バージョン一覧が表示されるので、バージョンを選んでインストールします。実行されるコマンドも表示されます |
| 詳細 | パッケージ情報、依存関係（使用しているもの／依存されているもの）、バージョン一覧からの変更・ダウングレード、更新、削除 |
| 操作ログ | ログイン・インストール・削除などの履歴（最新 500 件）。キーワードと「警告・エラー」で絞り込み |
| 設定 | `--user` の切り替え、キャッシュの更新・クリア、動作環境の確認 |

インストール・更新・削除はページを移動せずに実行され、右下に進行状況と結果が表示されます。
失敗した場合は「pip の出力を表示」でエラーの詳細を確認できます。

インストール欄に指定できるのはパッケージ名と任意のバージョン指定・extras のみです。
セキュリティのため、pip のオプション（`-e`, `-r`, `--index-url` など）、URL、ローカルパスは指定できません。

## パスワードを忘れた場合

サーバー上で次のコマンドを実行すると、新しいランダムパスワードが表示されます（次回ログイン時に変更が必要です）。

```bash
python3 index.py --reset-password
```

コマンドを実行できない環境では、`data/pip_manager.db` を削除すると初期状態に戻ります（設定とアカウントは初期化されます）。

## デモモード

ルートディレクトリに `demo.flag` という空ファイルを作成するか、`demo_mode = true` を設定するとデモモードになります。
サンプルデータを表示し、インストール・削除・設定変更・パスワード変更などの操作はすべて拒否されます。公開デモ環境向けの機能です。

- ログイン画面にデモ用アカウント（既定はユーザー名 `demo` ／ パスワード `demo`）が表示され、誰でもログインできます。
  `demo_username` / `demo_password` で変更できます。
- 操作ログは実際のログ（訪問者の IP アドレスを含む）の代わりにサンプルを表示し、サーバー上のパスも表示しません。

## セキュリティについて

PipWebAdmin にログインできる人は、サーバー上で任意の Python パッケージ（＝任意のコード）をインストールできます。
**管理者アカウントはサーバーのシェルアカウントと同等の権限**として扱ってください。

- 必ず HTTPS で公開し、推測されにくいパスワードを設定してください
- 可能であれば Basic 認証や IP アドレス制限（`.htaccess` の `Require ip`）を併用してください
- `data/` ディレクトリが Web から参照できないことを確認してください
- 使わないときは `index.py` の実行権限を外す、またはファイルを削除するのも有効です

脆弱性を発見した場合は [SECURITY.md](SECURITY.md) の手順で報告してください。

## v1.2 以前からのアップグレード

1. `data/` ディレクトリ以外のファイルを新しいものに置き換えます（`pipwebadmin/` ディレクトリが追加されています）
2. 既存の DB はそのまま利用でき、必要なカラムは自動で追加されます
3. セッション署名鍵が変わるため、一度ログアウトされます
4. パスワードが 8 文字未満（初期値 `admin` など）の場合、ログイン後にパスワード変更を求められます
5. `index.py` 内の `SECRET_KEY` / `INITIAL_ADMIN_PASSWORD` 定数は廃止されました。必要なら `config.ini` を使用してください

詳細は [CHANGELOG.md](CHANGELOG.md) を参照してください。

## ディレクトリ構成

```
PipWebAdmin/
├── index.py              # エントリポイント（CGI / 開発サーバー / WSGI）
├── index.cgi             # *.cgi しか実行できないサーバー用のエントリポイント
├── .htaccess             # Apache 用設定（機密ファイルへのアクセス拒否）
├── config.example.ini    # 設定ファイルの例（config.ini にコピーして使用）
├── requirements.txt      # 実行時の依存ライブラリ
├── requirements-dev.txt  # テスト用の依存ライブラリ
├── pipwebadmin/          # アプリケーション本体
│   ├── app.py            #   ルーティング・認証・画面
│   ├── config.py         #   設定の読み込み
│   ├── models.py         #   データベース（SQLite / peewee）
│   ├── pip_ops.py        #   pip / PyPI の操作、キャッシュ、デモデータ
│   └── security.py       #   パスワード、セッション、入力検証
├── views/                # Jinja2 テンプレート
├── static/               # CSS / JavaScript
├── data/                 # 実行時データ（DB・ログ・キャッシュ・秘密鍵）※Git 管理外
├── tests/                # テスト（pytest）
└── docs/                 # 紹介サイト（GitHub Pages）
```

## 開発

```bash
pip install -r requirements-dev.txt
python -m pytest
python index.py --debug
```

テストは pip を実際には実行しません（`tests/conftest.py` の `FakePip` を使用）。
コントリビューションの方法は [CONTRIBUTING.md](CONTRIBUTING.md) を参照してください。

## ライセンス

[GNU Affero General Public License v3.0](LICENSE)

AGPL-3.0 のため、改変したものをネットワーク経由で利用者に提供する場合は、そのソースコードを利用者に提供する必要があります。

Copyright (c) 2026, 門王 (https://monou.jp)
