import json

from django.core.exceptions import ValidationError
from django.db.models import QuerySet

import graphene.relay
from graphene.types import generic

from .. import identity
from .encoders import JSONEncode
from .nodes import get_visible_node


class NodeMixin:
    # self: Model Class

    pk = graphene.Int()
    endpoint = graphene.String()
    urn = graphene.String()
    display = graphene.String()

    def resolve_pk(self, info):
        return self.pk

    def resolve_endpoint(self, info):
        path = identity.endpoint(self)
        builder = info.context if hasattr(info.context, "build_absolute_uri") else None
        return identity.absolute_uri(path, builder=builder, fallback=path)

    def resolve_urn(self, info):
        return identity.urn(self)

    def resolve_display(self, info):
        return identity.display(self)

    @classmethod
    def get_node(cls, info, id):
        try:
            return get_visible_node(cls, info, id)
        except ValidationError:
            return None


class SummaryMixin:
    total_count = graphene.Int()
    records = graphene.Int()
    summary = generic.GenericScalar()

    def resolve_total_count(self, info, **kwargs):
        return self.length

    def resolve_summary(self, info, **kwargs):
        if isinstance(self.iterable, QuerySet) and hasattr(self.iterable, "summary"):
            data = json.dumps(self.iterable.summary(), cls=JSONEncode)
            return json.loads(data)
        return None

    def resolve_records(self, info, **kwargs):
        if isinstance(self.iterable, QuerySet):
            # TODO: each models may have it own countable criteria
            return self.iterable.order_by("id").distinct().count()

        return self.length
