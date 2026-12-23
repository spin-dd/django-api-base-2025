# viewsets

ViewSet拡張クラスを提供するモジュールです。

## クラス

### BaseModelViewSet

`rest_framework.viewsets.ModelViewSet`を拡張した基底クラスです。

```python
from apibase.viewsets import BaseModelViewSet
```

**継承元**

- `viewsets.ModelViewSet`
- `ViewSetMixin`
- `DownloadMixin`

**属性**

| 属性 | 型 | 説明 |
|-----|-----|------|
| `pagination_class` | `class` | デフォルトで`paginations.Pagination` |
| `fields_query` | `str` | CSVエクスポート用のクエリパラメータ名 |

**メソッド**

#### batch_create

```python
@action(methods=["post"], detail=False)
def batch_create(self, request, *args, **kwargs)
```

複数レコードを一括作成します。

**引数**

- `request` - リクエストオブジェクト（bodyにリスト形式のデータ）

**戻り値**

- `Response` - 作成されたオブジェクトのリスト

#### batch_update

```python
@action(methods=["patch", "get"], detail=False)
def batch_update(self, request)
```

複数レコードを一括更新します。

**引数**

- `request` - リクエストオブジェクト（bodyにリスト形式のデータ、各要素にid必須）

**戻り値**

- `Response` - 更新されたオブジェクトのリスト

---

### ViewSetMixin

ViewSetにユーティリティメソッドを追加するミックスインです。

```python
from apibase.viewsets import ViewSetMixin
```

**クラスメソッド**

#### permissions

```python
@classmethod
def permissions(cls)
```

ViewSetに関連付けられたDjango Permissionオブジェクトのリストを取得します。

**戻り値**

- `list[Permission]` - Permissionオブジェクトのリスト

**プロパティ**

#### is_safe_method

```python
@property
def is_safe_method(self) -> bool
```

現在のリクエストが安全なメソッド（GET, HEAD, OPTIONS）かどうかを返します。

---

### DownloadMixin

FileFieldのダウンロード機能を追加するミックスインです。

```python
from apibase.viewsets import DownloadMixin
```

**メソッド**

#### download_filefield

```python
@action(methods=["get"], detail=True, url_path="(?P<field>[^/.]+)/download")
def download_filefield(self, request, pk, format=None, field=None)
```

指定されたFileFieldをダウンロードします。

**URL**

```
GET /{prefix}/{pk}/{field}/download/
```

#### download_filefield_storage

```python
@action(methods=["get"], detail=False, url_path=rf"{STORAGE_PREFIX}/?(?P<field>[^/\d]+)/(?P<name>.+)")
def download_filefield_storage(self, request, field=None, name=None, format=None)
```

ストレージパスからファイルをダウンロードします。

**URL**

```
GET /{prefix}/storage/{field}/{name}
```

#### get_download_filefield_name

```python
def get_download_filefield_name(self, instance, field) -> str
```

ダウンロードファイル名を生成します。オーバーライドしてカスタマイズ可能。

**引数**

- `instance` - モデルインスタンス
- `field` - FileFieldインスタンス

**戻り値**

- `str` - ファイル名

#### create_download_filefield_response

```python
def create_download_filefield_response(self, request, instance, field, format=None)
```

ダウンロードレスポンスを生成します。オーバーライドしてカスタマイズ可能。

---

## 関数

### static_serve

```python
def static_serve(request, path, name=None, document_root="/")
```

静的ファイルを配信します。

**引数**

- `request` - リクエストオブジェクト
- `path` - ファイルパス
- `name` - ダウンロードファイル名（オプション）
- `document_root` - ドキュメントルート

**戻り値**

- `HttpResponse` - ファイルレスポンス

## 使用例

```python
from apibase.viewsets import BaseModelViewSet
from .models import Product
from .serializers import ProductSerializer

class ProductViewSet(BaseModelViewSet):
    queryset = Product.objects.all()
    serializer_class = ProductSerializer
    fields_query = 'fields'  # CSV出力用

    def get_download_filefield_name(self, instance, field):
        # カスタムファイル名
        return f"{instance.name}_{field.field.name}.pdf"
```

## If-Match による更新

`apibase.drf_preconditions.expected_version(request)` は RFC 9110 の If-Match を解析します。ヘッダーの欠落は 428、構文不正は 400 です。本文にバージョンを指定する入力も拒否する場合は `field="version"` のようにフィールド名を指定します。成功応答には保存後の値で `etag_header(version)` を指定できます。

`apibase.commands.run_versioned(visible_rows, pk, expected_version=..., authorize=..., get_version=..., perform=...)` は、1つのトランザクションで次の順に処理します。

1. 主キーで対象の行をロックし、`visible_rows` に含まれることを確認します。対象なしと閲覧範囲外には同じモデルの `DoesNotExist` を送出します。
2. ロックした行で `authorize` を評価します。拒否には Django の `PermissionDenied` を送出します。
3. `get_version` の値を照合します。不一致には `apibase.preconditions.EntityVersionConflict` を送出します。
4. `perform` はロックした行とデータベースの alias を受け取ります。指定された接続で保存し、バージョンを更新します。処理中の例外は同じトランザクションの更新をロールバックします。

閲覧範囲の QuerySet と更新権限の関数は呼び出し元で指定します。QuerySet にデータベースの指定がある場合はその接続を利用し、省略時はモデルの書き込み先を利用します。command はその接続でトランザクションを開始します。選択した接続に既存トランザクションがある場合は `TransactionManagementError` を送出します。更新と同じトランザクションに含める処理は `perform` に含めます。

再送記録や応答の生成を更新と同じトランザクションに含める場合は、`apibase.commands.lock_versioned(visible_rows, pk, expected_version=..., authorize=..., get_version=...)` を、`visible_rows` に指定した接続（省略時はモデルの書き込み先）で開始した `transaction.atomic(using=...)` の中で呼び出します。上の手順 1〜3 を実行し、ロックした行を返します。書き込みとコミットは呼び出し元が管理します。選択した接続にトランザクションがない場合は `TransactionManagementError` を送出します。`authorize` が独自の例外を送出すると、バージョンの照合より先に呼び出し元へ伝わります。

MySQL の REPEATABLE READ では、同じトランザクションで先に実行した SELECT のスナップショットを閲覧範囲の確認にも利用します。`lock_versioned` を最初の読み取りにするか、READ COMMITTED で実行してください。閲覧範囲の QuerySet を組み立てるときに SELECT を発行する場合は、`visible_rows` に絞り込みのない QuerySet を指定し、閲覧範囲を `authorize` の中で確認します。

例外ハンドラーでは `precondition_exception_response(exc, context, type_uri=..., title=...)` を利用できます。関数はバージョン不一致を 412 に変換し、412・428・400 の更新条件エラーを返します。HTML・CSV では選択された renderer を利用します。PDF・TSV などの renderer が選択された場合もエラーは `application/problem+json` で返します。各 API の契約に従って `type_uri`、`title`、必要に応じて `detail` を指定します。関数が `None` を返す例外は、既存の例外ハンドラーで処理します。
