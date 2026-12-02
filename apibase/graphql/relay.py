"""Relay single, list and ``node`` fields built from registered model types."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import Enum
from functools import partial
from typing import Any

from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db.models import IntegerField, Model, Prefetch, prefetch_related_objects

import graphene
from django_filters import FilterSet
from graphene_django import DjangoObjectType as GrapheneDjangoObjectType
from graphene_django.filter.utils import custom_filterset_factory
from graphql import GraphQLResolveInfo
from graphql_relay import from_global_id

from ..filters import IntFilter
from ..gql.types import DjangoObjectType
from .fields import NodeSet
from .nodes import PAGE_ROWS, concrete_pk_field, get_visible_node, visible_rows

ID_DESCRIPTION = "The ID of the object"


class InvalidRelayId(Enum):
    FORMAT = "format"
    TYPE = "type"
    PK = "pk"


InvalidIdHandler = Callable[[InvalidRelayId], object]


@dataclass(frozen=True)
class ModelQuery:
    node: type[GrapheneDjangoObjectType]
    connection: type[NodeSet] = NodeSet
    name: str = ""
    single_name: str = ""

    def __post_init__(self) -> None:
        name = self.name or self.node._meta.model._meta.model_name
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "single_name", self.single_name or name)


def _require_scope(node: type[GrapheneDjangoObjectType]) -> None:
    get_queryset = getattr(node.get_queryset, "__func__", node.get_queryset)
    unscoped = get_queryset is GrapheneDjangoObjectType.get_queryset.__func__ or (
        get_queryset is DjangoObjectType.get_queryset.__func__ and not getattr(node, "queryset_resolvers", None)
    )
    if unscoped:
        raise ImproperlyConfigured(
            f"{node.__name__} must narrow rows to the viewer in get_queryset (or queryset_resolvers) "
            "before it is registered as a model query."
        )


def _filterset_with_pk(node: type[GrapheneDjangoObjectType]) -> type[FilterSet] | None:
    model = node._meta.model
    filterset = node._meta.filterset_class
    if not isinstance(concrete_pk_field(model), IntegerField):
        return filterset
    if filterset is None:
        filterset = custom_filterset_factory(model=model, fields=node._meta.filter_fields or ())
    if "pk" in filterset.base_filters:
        return filterset
    return type(filterset.__name__, (filterset,), {"pk": IntFilter(field_name="pk")})


def _reject(on_invalid_id: InvalidIdHandler | None, reason: InvalidRelayId) -> None:
    if on_invalid_id is not None:
        on_invalid_id(reason)
    return None


def _fetch(
    node_type: type[GrapheneDjangoObjectType],
    on_invalid_id: InvalidIdHandler | None,
    info: GraphQLResolveInfo,
    raw_pk: str,
) -> Model | None:
    try:
        return get_visible_node(node_type, info, raw_pk)
    except ValidationError:
        return _reject(on_invalid_id, InvalidRelayId.PK)


def _resolve_single(
    node_type: type[GrapheneDjangoObjectType],
    on_invalid_id: InvalidIdHandler | None,
    root: Any,
    info: GraphQLResolveInfo,
    id: str,
) -> Model | None:
    type_name, raw_pk = from_global_id(id)
    if not type_name:
        return _reject(on_invalid_id, InvalidRelayId.FORMAT)
    if type_name != node_type._meta.name:
        return _reject(on_invalid_id, InvalidRelayId.TYPE)
    return _fetch(node_type, on_invalid_id, info, raw_pk)


def _resolve_any(
    registered: Mapping[str, type[GrapheneDjangoObjectType]],
    extra: Mapping[str, type[graphene.ObjectType]],
    on_invalid_id: InvalidIdHandler | None,
    root: Any,
    info: GraphQLResolveInfo,
    id: str,
) -> Any:
    type_name, raw_pk = from_global_id(id)
    if not type_name:
        return _reject(on_invalid_id, InvalidRelayId.FORMAT)
    if type_name in registered:
        return _fetch(registered[type_name], on_invalid_id, info, raw_pk)
    if type_name not in extra:
        return _reject(on_invalid_id, InvalidRelayId.TYPE)
    try:
        return extra[type_name].get_node(info, raw_pk)
    except (ValidationError, ValueError, TypeError, OverflowError):
        return _reject(on_invalid_id, InvalidRelayId.PK)


def model_query_fields(
    queries: Iterable[ModelQuery],
    *,
    extra_node_types: Iterable[type[graphene.ObjectType]] = (),
    on_invalid_id: InvalidIdHandler | None = None,
) -> dict[str, graphene.Field]:
    """Build ``{single_name}(id:)``, ``{name}_set`` and a ``node(id:)`` limited to the registered types.

    ``name`` defaults to the model name and ``single_name`` to ``name``. The single field and ``node`` read rows through the same ``get_queryset`` as the list. A malformed ID,
    an ID of another type and an ID whose key cannot exist resolve to null; ``on_invalid_id`` receives the
    reason first and may raise to report an error instead. ``extra_node_types`` are reachable only through
    ``node`` and are fetched by their own ``get_node``.
    """
    queries = tuple(queries)
    fields: dict[str, graphene.Field] = {}
    for query in queries:
        _require_scope(query.node)
        fields[query.single_name] = graphene.Field(
            query.node,
            id=graphene.ID(required=True, description=ID_DESCRIPTION),
            resolver=partial(_resolve_single, query.node, on_invalid_id),
        )
        fields[f"{query.name}_set"] = query.connection(query.node, filterset_class=_filterset_with_pk(query.node))
    fields["node"] = graphene.Field(
        graphene.relay.Node,
        id=graphene.ID(required=True, description=ID_DESCRIPTION),
        resolver=partial(
            _resolve_any,
            {query.node._meta.name: query.node for query in queries},
            {node._meta.name: node for node in extra_node_types},
            on_invalid_id,
        ),
    )
    return fields


def related_node(node_type: type[GrapheneDjangoObjectType], relation: str, **field_options: Any) -> graphene.Field:
    """Resolve a forward foreign key or reverse one-to-one through ``node_type``'s ``get_queryset``.

    Rows of the current ``NodeSet`` page are fetched together in one query; a related row outside the
    viewer's scope resolves to null.
    """
    cached = f"_apibase_related_{relation}"

    def resolve(root: Model, info: GraphQLResolveInfo) -> Model | None:
        if not hasattr(root, cached):
            rows = getattr(root, PAGE_ROWS, (root,))
            prefetch_related_objects(
                list(rows), Prefetch(relation, queryset=visible_rows(node_type, info), to_attr=cached)
            )
        return getattr(root, cached)

    return graphene.Field(node_type, resolver=resolve, **field_options)
