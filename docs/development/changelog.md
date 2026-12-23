# 変更履歴

apibaseの変更履歴です。

## v0.4.17 (2026-12-23)

### Added

- `apibase.graphql.errors.format_graphql_error()` は、想定外の例外のログに失敗した項目のスキーマ上の名前を `graphql_field` として記録する。

## v0.4.16 (2026-12-23)

### Added

- `apibase.commands.lock_versioned` を追加する。呼び出し元のトランザクションの中で、行ロック、閲覧範囲、更新権限、バージョンの照合を順に実行し、ロックした行を返す。

## v0.4.15 (2026-12-22)

### Added

- `apibase.problems` に RFC 9457 の Problem Details の本文生成を追加する。GraphQL の入力エラー・既知のエラー・想定外の例外の分類も共通化する。
- `apibase.commands.run_versioned()` を追加する。レコードをロックしてバージョンを照合し、更新を同じトランザクションで実行する。更新先の DB ですでにトランザクションが開始されている場合は例外を送出する。
- `apibase.drf_preconditions` に ETag の生成と、If-Match の欠落・不正・不一致を 428・400・412 の Problem Details で返す処理を追加する。

### Fixed

- WebSocket の GraphQL API で同期リゾルバーをスレッドで実行し、Django ORM を参照できるようにする。

### Removed

- `clone_filter_fields()` は django-filter の `OrderingFilter` を複製対象から除外する。複製した並べ替え引数は GraphQL スキーマから除外される。関連先の列で並べ替える場合は複製先のフィルタセットで宣言する。

## v0.4.14 (2026-12-22)

### Fixed

- GraphQL のリスト型フィルターで `APIBASE["GRAPHQL_ALLOW_NULL_FILTER_ITEMS"] = True` を指定すると、既存の `[Int]` や `[String]` 型の変数を引き続き使用できる。

## v0.4.13 (2026-12-22)

### Fixed

- `apibase.utils.gql_query()` が Graphene 3 のスキーマを受け付け、Django ORM を参照するローカル GraphQL リゾルバーを同期実行する。

## v0.4.12 (2026-12-15)

### Added

- `apibase.preconditions.parse_if_match` で If-Match を解析し、強いタグだけを現在のバージョンと比較する。
- `apibase[s3]` をインストールすると、`apibase.storage_urls.signed_file_url` で有効期限が最大300秒の URL を発行できる。S3 の署名が無効な場合や CloudFront の署名者が未設定の場合は `None` を返す。

## v0.4.11 (2026-12-02)

### Added

- `apibase.filters.OrderingFilter` を追加する。逆 FK・M2M・GenericRelation をたどる並べ替えの指定と、解決できない指定を無視し、view の既定の並び順で返す。一覧の件数とページの中身が一致する。
- `apibase.querysets.keeps_one_row_per_object()` を追加する。並べ替えの指定が 1 件 1 行のまま残るかを、SQL を実行せずに判定する。

## v0.4.8 (2026-10-05)

### Fixed

- 入れ子保存と一括保存で、後続の検証・制約エラー時に先行更新を巻き戻す。
- 一括保存で各親に対応する子データを保持し、省略と空配列を親ごとに区別する。
- 一括更新で識別子を省略した入力を400で断る。
- 一括更新の対象instanceが選ぶDBで全件を保護し、複数DBへの更新は保存前に断る。

## v0.2.1

### Fixed

- drf-spectacularをオプション依存として扱うよう修正
- DownloadMixinにdrf-spectacular用の@extend_schemaを追加
- utilsモジュールのインポートを直接インポートに変更

## v0.2.0

### Added

- BaseModelViewSetにバッチ操作機能を追加
  - `batch_create`: 一括作成
  - `batch_update`: 一括更新
- WordFilterで日本語検索をサポート
  - 全角/半角自動変換
  - 複数キーワードAND検索
- GraphQL統合機能
  - CountableConnection
  - カスタムフィールド
- ドキュメントをMkDocsで作成

### Changed

- Pagination設定をカスタマイズ可能に
- シリアライザのネストフィールド処理を改善

### Fixed

- CSVエクスポート時のエンコーディング問題を修正
- フィルタのdistinct処理を修正

## v0.1.0

### Added

- 初期リリース
- BaseModelViewSet
- BaseModelSerializer
- BaseFilter
- URNシステム
- DownloadMixin

---

## バージョニングポリシー

このプロジェクトは[セマンティックバージョニング](https://semver.org/lang/ja/)に従います。

- **MAJOR**: 後方互換性のない変更
- **MINOR**: 後方互換性のある機能追加
- **PATCH**: 後方互換性のあるバグ修正

## 貢献

変更履歴はPull Requestのマージ時に更新されます。
各変更は適切なカテゴリに分類してください:

- **Added**: 新機能
- **Changed**: 既存機能の変更
- **Deprecated**: 非推奨になった機能
- **Removed**: 削除された機能
- **Fixed**: バグ修正
- **Security**: セキュリティ関連の修正
