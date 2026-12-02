# graphql.relay

業務モデルの型を登録し、Relay の単件 `{name}(id:)`、一覧 `{name}_set`、汎用の `node(id:)` を組み立てるモジュールです。

```python
from apibase.graphql.relay import InvalidRelayId, ModelQuery, model_query_fields, related_node
```

## 閲覧範囲

単件・`node`・一覧は、登録した型の `get_queryset(model._default_manager.all(), info)` から行を取得します。閲覧範囲の条件が多値の JOIN を含んでも、単件は 1 行を返します。

`get_queryset` を上書きしていない型（`apibase.gql.types.DjangoObjectType` では `queryset_resolvers` が空の型）を登録すると、`ImproperlyConfigured` を送出します。

## ModelQuery

| 引数 | 既定値 | 説明 |
| --- | --- | --- |
| `node` | — | 登録する `DjangoObjectType` |
| `connection` | `NodeSet` | `{name}_set` のフィールドのクラス |
| `name` | モデル名 | 一覧のフィールド名 `{name}_set` と、単件のフィールド名の既定値 |
| `single_name` | `name` | 単件のフィールド名。一覧の名前は変わらない |

主キーが整数で、FilterSet に `pk` が無い場合は、`{name}_set` に `pk: Int` を追加します。

## model_query_fields

```python
import graphene

from apibase.graphql.relay import ModelQuery, model_query_fields

Query = type(
    "Query",
    (graphene.ObjectType,),
    model_query_fields(
        [
            ModelQuery(BookNode),
            ModelQuery(AuthorNode, connection=AuthorNodeSet),
            ModelQuery(ReportNode, single_name="report_node"),
        ],
        extra_node_types=(ProfileNode,),
    ),
)
```

`node(id:)` が解決する型は、登録した型と `extra_node_types` だけです。`extra_node_types` の型は、その型の `get_node` で取得します。

単件と `node` は、次の ID に null を返します。

| 理由 | ID |
| --- | --- |
| `InvalidRelayId.FORMAT` | Relay ID として解析できない |
| `InvalidRelayId.TYPE` | 単件の型と違う型、または登録していない型 |
| `InvalidRelayId.PK` | 主キーの型・範囲に合わない（`BookNode:abc`、BigAutoField で `2**63` など） |

`on_invalid_id` を指定すると、null を返す前に理由を渡して呼び出します。例外を送出すると、その例外を GraphQL のエラーとして返します。

```python
from graphql import GraphQLError


def reject(reason: InvalidRelayId) -> None:
    raise GraphQLError(f"Invalid Relay ID ({reason.value})")


fields = model_query_fields(queries, on_invalid_id=reject)
```

単件の引数は `graphene.relay.Node.Field` と同じ `id: ID!`（説明 `The ID of the object`）です。

## related_node

一覧の行から親（外部キー）または逆向きの一対一の行を参照するフィールドです。`NodeSet` の現在のページの行の参照先を、参照先の型の `get_queryset` で 1 回のクエリにまとめて取得します。閲覧範囲外の参照先には null を返します。

```python
from apibase.graphql.relay import related_node


class ChapterNode(NodeMixin, DjangoObjectType):
    book = related_node(BookNode, "book")
    summary = related_node(SummaryNode, "summary")
```

`required`・`description` など `graphene.Field` の引数も指定できます。`required=True` にした場合、閲覧範囲外の参照先は GraphQL のエラーになります。

参照先の型の `get_queryset` が `prefetch_related` を含む場合は、参照先の `pk` だけを選択したときも、その prefetch のクエリを発行します。クエリ数はページの行数によらず一定です。

同じフィールドを別名で複数回選択しても、取得結果を再利用します。`NodeSet` 以外から取得した行では、その行の参照先だけを取得します。
