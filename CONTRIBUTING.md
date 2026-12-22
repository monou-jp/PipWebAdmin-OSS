# コントリビューションガイド

PipWebAdmin への貢献を歓迎します。

## Issue

- バグ報告には、PipWebAdmin・Python・pip のバージョン、動作環境（ローカル / CGI / サーバー名）、再現手順、エラーメッセージを記載してください
- セキュリティ上の問題は Issue ではなく [SECURITY.md](SECURITY.md) の方法で報告してください

## 開発環境

```bash
git clone https://github.com/monou-jp/PipWebAdmin-OSS.git
cd PipWebAdmin-OSS
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt

python index.py --debug            # http://127.0.0.1:8080
python -m pytest                   # テスト
```

UI の確認だけならルートに `demo.flag` を作成するとデモモードで動作します。

## プルリクエスト

1. `main` からブランチを作成してください
2. 変更に対応するテストを `tests/` に追加し、`python -m pytest` が通ることを確認してください
3. ユーザーに影響する変更は `CHANGELOG.md` の未リリース欄に追記してください
4. 投稿されたコードは本プロジェクトのライセンス（AGPL-3.0）で公開されることに同意したものとみなします

## コーディング方針

- 依存ライブラリは最小限に保つ（共有サーバーへの導入を容易にするため）
- pip の実行には必ず `PipManager` を使い、ユーザー入力は `security.py` の関数で検証する
- テンプレートにインライン JavaScript・`style` 属性を書かない（Content-Security-Policy のため）。JS は `static/js/` に置く
- 外部 CDN を使わない。スタイルは `static/css/app.css` の CSS 変数（ライト／ダーク両対応）を使い、
  アイコンは `views/partials/icons.html` のシンボルを `icon()` マクロ（JS では `PWA.icon()`）で参照する
- 画面内のリンクは `url()`、静的ファイルは `static_url()` を使う（サブディレクトリ設置・CGI に対応するため）
- 改行コードは LF
