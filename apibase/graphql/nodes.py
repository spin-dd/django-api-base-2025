from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.db.models import Field, Model, QuerySet

from graphql import GraphQLResolveInfo

PAGE_ROWS = "_apibase_page_rows"


def concrete_pk_field(model: type[Model]) -> Field:
    field = model._meta.pk
    while field.is_relation:
        field = field.target_field
    return field


def parse_pk(model: type[Model], raw: Any) -> Any:
    field = concrete_pk_field(model)
    try:
        value = field.to_python(raw)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValidationError(str(error)) from error
    field.run_validators(value)
    return value


def visible_rows(node_type: Any, info: GraphQLResolveInfo) -> QuerySet:
    model = node_type._meta.model
    return node_type.get_queryset(model._default_manager.all(), info)


def get_visible_node(node_type: Any, info: GraphQLResolveInfo, raw_pk: Any) -> Model | None:
    pk = parse_pk(node_type._meta.model, raw_pk)
    return visible_rows(node_type, info).filter(pk=pk).first()
