from django.contrib.contenttypes.models import ContentType

import graphene
import pytest
from graphql import GraphQLSchema

from apibase.utils import gql_query


class Query(graphene.ObjectType):
    count = graphene.Int(app_label=graphene.String(required=True))

    def resolve_count(self, info: graphene.ResolveInfo, app_label: str) -> int:
        return ContentType.objects.filter(app_label=app_label).count()


@pytest.mark.django_db
@pytest.mark.parametrize("use_graphene_schema", [True, False])
def test_gql_query_executes_database_resolver_with_variables(use_graphene_schema: bool) -> None:
    ContentType.objects.create(app_label="schema_test", model="example")
    schema = graphene.Schema(query=Query)
    local_schema: graphene.Schema | GraphQLSchema = schema if use_graphene_schema else schema.graphql_schema

    result = gql_query(local_schema, "query ($app: String!) { count(appLabel: $app) }", app="schema_test")

    assert result == {"count": 1}
