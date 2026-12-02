# queryset の JOIN 判定

## duplicating_join_aliases

`apibase.querysets.duplicating_join_aliases(queryset)` は、元の行を複製しうる
JOIN の alias を `set[str]` で返します。逆 FK、M2M、GenericRelation を含み、
単値 FK と一対一の JOIN、および SQL から外れた JOIN は含みません。SQL は実行しません。

差分を取る場合、`filtered_queryset` は `base_queryset` から派生させてください。
無関係な queryset 同士では alias 名の対応が保証されません。

```python
from apibase.querysets import duplicating_join_aliases

base_aliases = duplicating_join_aliases(base_queryset)
filtered_aliases = duplicating_join_aliases(filtered_queryset)
new_fan_out = filtered_aliases - base_aliases
```

REST 側は `new_fan_out` から新たに張られた多値 JOIN を検査できます。
GraphQL 側も同じ判定を使い、判定中に例外が起きた場合は従来どおり
保守的に `DISTINCT` を適用します。alias の集合は行数を保証するものではなく、
JOIN が行を複製しうるかを示します。

対象は filter・annotate・values などで queryset に張られた JOIN です。`order_by()` の JOIN は
SQL を組み立てる時点で張られるため含みません。並べ替えは `keeps_one_row_per_object` で判定します。

## keeps_one_row_per_object

`apibase.querysets.keeps_one_row_per_object(queryset, name)` は、`queryset.order_by(name)` で
1 件が 1 行のまま残るかを `bool` で返します。`name` は先頭の `-` を除いた並べ替えの指定です。
SQL は実行しません。

| `name` | 結果 |
|--------|------|
| annotation の名前 | `True` |
| 単値 FK・一対一だけをたどるフィールド | `True` |
| 逆 FK・M2M・GenericRelation をたどるフィールド | `False` |
| 登録済みの transform を付けた単値のフィールド（`name__lower`） | `True` |
| 解決できない名前・lookup・transform（`child_set`、`name__nope`） | `False` |

多値の関連で並べ替えると、関連先の件数だけ行が複製されます。`order_by()` の列は `SELECT` に
加わるため、`distinct()` を掛けても複製された行は残ります。REST では
[`OrderingFilter`](filters.md#orderingfilter) がこの判定で並べ替えの候補を絞ります。
