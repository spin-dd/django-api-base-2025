# GraphQL統合

apibaseは、Graphene-Djangoを拡張したGraphQL統合機能を提供します。

## 概要

apibaseのGraphQL機能:

- カスタムミックスイン
- 拡張フィールド
- コネクション（Relay対応）
- WebSocketサブスクリプション

## 基本設定

### settings.py

```python
INSTALLED_APPS = [
    # ...
    'graphene_django',
]

GRAPHENE = {
    'SCHEMA': 'myproject.schema.schema',
}
```

### スキーマの作成

```python
# myproject/schema.py
import graphene
from graphene_django import DjangoObjectType
from myapp.models import Book

class BookType(DjangoObjectType):
    class Meta:
        model = Book
        fields = '__all__'

class Query(graphene.ObjectType):
    books = graphene.List(BookType)
    book = graphene.Field(BookType, id=graphene.ID(required=True))

    def resolve_books(self, info):
        return Book.objects.all()

    def resolve_book(self, info, id):
        return Book.objects.get(pk=id)

schema = graphene.Schema(query=Query)
```

### URLの設定

```python
from django.urls import path
from graphene_django.views import GraphQLView

urlpatterns = [
    path('graphql/', GraphQLView.as_view(graphiql=True)),
]
```

## DRF の認証と権限

`apibase.views.DRFAuthenticatedGraphQLView` は、GraphQL の実行前に DRF の認証と権限を適用します。
`authentication_classes` の既定値は DRF の `DEFAULT_AUTHENTICATION_CLASSES`、`permission_classes` の既定値は `(IsAuthenticated,)` です。
クラス属性または `as_view()` の引数で変更できます。
GraphQL の resolver は `info.context.user` から認証済みのユーザーを取得します。

セッションとユーザー付き OAuth2 Bearer を併用する場合は `apibase[oauth2]` をインストールし、Django OAuth Toolkit を設定します。
以下は読み取り専用のスキーマで、アプリの `CanUseApp` と Bearer の read scope を併用する例です。

```python
from rest_framework.authentication import SessionAuthentication

from apibase.oauth2 import IsAuthenticatedSession, TokenHasReadScope, UserBearerAuthentication
from apibase.views import DRFAuthenticatedGraphQLView

from .permissions import CanUseApp


class AppGraphQLView(DRFAuthenticatedGraphQLView):
    authentication_classes = (UserBearerAuthentication, SessionAuthentication)
    permission_classes = (IsAuthenticatedSession | TokenHasReadScope, CanUseApp)
```

`UserBearerAuthentication` は `SessionAuthentication` より先に指定します。
`Authorization: Bearer` が指定されたリクエストのトークンは Django OAuth Toolkit が検証します。
トークンが無効、期限切れ、または有効なユーザーに関連付いていない場合は HTTP 401 を返します。
有効なトークンにユーザーがいない場合や、そのユーザーが無効な場合に HTTP 403 を返す API では、サブクラスの `invalid_user_exception` に DRF の `PermissionDenied` を指定できます。
`TokenHasReadScope` は GET と POST の両方に Django OAuth Toolkit の `READ_SCOPE` を要求します。
REST で HTTP メソッドに応じて read/write を判定する場合は、`IsAuthenticatedSession | TokenHasReadWriteScope` を使用します。

認証クラスの設定はユーザー付き Bearer を受け付けるビューに適用します。ユーザーなしのトークンを扱う連携 API は、その API の認証・権限クラスを指定します。本人のデータ取得や組織別の認可は、各アプリで resolver と Relay ノードの `get_queryset` に適用します。

## エラー分類

`apibase.graphql.errors.format_graphql_error()` は `errors[]` の要素を整形し、`path` と `locations` を保持します。既知の業務エラーは `graphql_problem()` で生成します。入力エラーには指定された `validation_type_uri` と項目別のエラーを設定します。想定外の例外には固定文と `about:blank` を設定し、元の例外と traceback をログに記録します。

```python
from apibase.graphql.errors import format_graphql_error
from apibase.views import DRFAuthenticatedGraphQLView


class ProjectGraphQLView(DRFAuthenticatedGraphQLView):
    @staticmethod
    def format_error(error: BaseException) -> dict[str, object]:
        return format_graphql_error(error, validation_type_uri="/problems/validation-error")
```

- 業務例外やフレームワーク固有の例外を変換するには `map_error` を指定します。関数には受け取ったエラーと元の例外が渡ります。公開するエラーを `graphql_problem()` で生成して返すか、共通の分類を適用する場合は `None` を返します。
- 入力位置の既定値は変数が `#/variables/<name>`、引数が `#/<name>` です。既存の API が別の位置を使用する場合は `input_pointer` に変換関数を指定します。
- `trace_id` を指定すると、応答の `extensions.trace_id` と想定外の例外のログに同じ値を記録します。アプリケーションで固定文を翻訳する場合は `internal_error_detail` に翻訳済みの文を指定します。
- 想定外の例外のログには、失敗した項目のスキーマ上の名前を `graphql_field` に記録します。項目名を特定できない例外では省略します。クライアントが指定したエイリアスは記録しません。

## ミックスイン

### ModelTypeMixin

DjangoObjectTypeを拡張するミックスイン:

```python
from apibase.graphql.mixins import ModelTypeMixin
from graphene_django import DjangoObjectType

class BookType(ModelTypeMixin, DjangoObjectType):
    class Meta:
        model = Book
        fields = '__all__'
```

### 提供される機能

- 権限チェック
- フィルタリング
- ページネーション

## フィールド

### DjangoListField拡張

リスト取得の拡張:

```python
from apibase.graphql.fields import DjangoListField

class Query(graphene.ObjectType):
    books = DjangoListField(BookType)
```

### DjangoFilterConnectionField

django-filterとの統合:

```python
from apibase.graphql.fields import DjangoFilterConnectionField

class Query(graphene.ObjectType):
    books = DjangoFilterConnectionField(BookType)
```

## コネクション

Relay仕様のコネクション:

```python
from apibase.graphql.connections import Connection, CountableConnection

class BookConnection(CountableConnection):
    class Meta:
        node = BookType

class Query(graphene.ObjectType):
    books = graphene.relay.ConnectionField(BookConnection)
```

### CountableConnection

総件数を含むコネクション:

```graphql
query {
  books(first: 10) {
    totalCount
    edges {
      node {
        id
        title
      }
    }
    pageInfo {
      hasNextPage
      endCursor
    }
  }
}
```

## フィルタリング

### FilterSetとの統合

```python
from apibase.filters import BaseFilter, WordFilter

class BookFilter(BaseFilter):
    search = WordFilter(lookups=['title', 'author__name'])

    class Meta:
        model = Book
        fields = {
            'title': ['exact', 'contains'],
            'published_date': ['exact', 'gte', 'lte'],
        }

class BookType(DjangoObjectType):
    class Meta:
        model = Book
        fields = '__all__'
        filterset_class = BookFilter
```

GraphQLクエリ:

```graphql
query {
  books(search: "Django", publishedDate_Gte: "2024-01-01") {
    id
    title
    author {
      name
    }
  }
}
```

## ミューテーション

### 基本的なミューテーション

```python
class CreateBook(graphene.Mutation):
    class Arguments:
        title = graphene.String(required=True)
        author_id = graphene.ID(required=True)

    book = graphene.Field(BookType)

    def mutate(self, info, title, author_id):
        author = Author.objects.get(pk=author_id)
        book = Book.objects.create(title=title, author=author)
        return CreateBook(book=book)

class Mutation(graphene.ObjectType):
    create_book = CreateBook.Field()
```

### SerializerMutation

シリアライザを使用したミューテーション:

```python
from graphene_django.rest_framework.mutation import SerializerMutation
from .serializers import BookSerializer

class BookMutation(SerializerMutation):
    class Meta:
        serializer_class = BookSerializer

class Mutation(graphene.ObjectType):
    book = BookMutation.Field()
```

## エンコーダー

### GraphQLJSONEncoder

Django モデルをJSON互換形式にエンコード:

```python
from apibase.graphql.encoders import GraphQLJSONEncoder
import json

data = {'book': book_instance}
json.dumps(data, cls=GraphQLJSONEncoder)
```

## ユーティリティ

### resolve_qs

QuerySetを安全に解決:

```python
from apibase.graphql.utils import resolve_qs

class BookType(DjangoObjectType):
    class Meta:
        model = Book
        fields = '__all__'

    @classmethod
    def get_queryset(cls, queryset, info):
        return resolve_qs(queryset, info)
```

## 次のステップ

- [GraphQL型定義](graphql-types.md)
- [GraphQL API構築チュートリアル](../tutorials/graphql-api.md)
- [GraphQL Nodeの実例](../examples/graphql-node.md)
