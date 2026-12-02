"""登録した型から組み立てる Relay の単件・一覧・node と、一覧の親参照."""

from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from django.test.utils import CaptureQueriesContext

import django_filters
import graphene
import pytest
from graphql import GraphQLError
from graphql_relay import to_global_id

from apibase.gql.types import DjangoObjectType
from apibase.graphql.relay import InvalidRelayId, ModelQuery, model_query_fields, related_node
from apibase.schema import NodeMixin
from tests.models import BatchItem, Child, Parent, Profile


def _names_starting_with_a(queryset, info):
    return queryset.filter(name__startswith="a"), info


def _bios_starting_with_a(queryset, info):
    return queryset.filter(bio__startswith="a"), info


def _every_row(queryset, info):
    return queryset, info


def _parents_with_x_children(queryset, info):
    return queryset.filter(child__name__startswith="x"), info


class ProfileNode(NodeMixin, DjangoObjectType):
    queryset_resolvers = [_bios_starting_with_a]

    class Meta:
        model = Profile
        interfaces = (graphene.relay.Node,)
        fields = ("bio",)
        skip_registry = True


class ParentNode(NodeMixin, DjangoObjectType):
    queryset_resolvers = [_names_starting_with_a]
    profile = related_node(ProfileNode, "profile")

    class Meta:
        model = Parent
        interfaces = (graphene.relay.Node,)
        fields = ("name",)
        skip_registry = True


class ChildNode(NodeMixin, DjangoObjectType):
    queryset_resolvers = [_every_row]
    parent = related_node(ParentNode, "parent")

    class Meta:
        model = Child
        interfaces = (graphene.relay.Node,)
        fields = ("name",)
        skip_registry = True


class UnregisteredItemNode(NodeMixin, DjangoObjectType):
    queryset_resolvers = [_every_row]

    class Meta:
        model = BatchItem
        interfaces = (graphene.relay.Node,)
        fields = ("name",)
        skip_registry = True


def _schema(*queries, **options):
    fields = model_query_fields(queries, **options)
    return graphene.Schema(
        query=type("Query", (graphene.ObjectType,), fields), types=[UnregisteredItemNode], auto_camelcase=False
    )


SCHEMA = _schema(ModelQuery(ParentNode), ModelQuery(ChildNode), ModelQuery(ProfileNode))


def _execute(schema, query, **variables):
    result = schema.execute(query, variable_values=variables)
    return result.data, [error.message for error in result.errors or []]


@pytest.mark.django_db
def test_single_node_and_set_apply_the_same_scope():
    query = """query ($id: ID!, $pk: Int!) {
      single: parent(id: $id) { name }
      lookup: node(id: $id) { ... on ParentNode { name } }
      list: parent_set(pk: $pk) { edges { node { name } } }
    }"""
    for name, visible in (("alpha", True), ("beta", False)):
        parent = Parent.objects.create(name=name)
        data, errors = _execute(SCHEMA, query, id=to_global_id("ParentNode", parent.pk), pk=parent.pk)
        row = {"name": name}
        assert errors == []
        assert data == {
            "single": row if visible else None,
            "lookup": row if visible else None,
            "list": {"edges": [{"node": row}] if visible else []},
        }


INVALID_IDS = [
    ("garbage", InvalidRelayId.FORMAT),
    (to_global_id("UnregisteredItemNode", 1), InvalidRelayId.TYPE),
    (to_global_id("MissingNode", 1), InvalidRelayId.TYPE),
    (to_global_id("ParentNode", "abc"), InvalidRelayId.PK),
    (to_global_id("ParentNode", 2**63), InvalidRelayId.PK),
]


@pytest.mark.django_db
@pytest.mark.parametrize(("global_id", "reason"), INVALID_IDS)
def test_invalid_ids_return_null_or_reach_the_hook(global_id, reason):
    Parent.objects.create(name="alpha")
    query = "query ($id: ID!) { single: parent(id: $id) { name } lookup: node(id: $id) { id } }"
    assert _execute(SCHEMA, query, id=global_id) == ({"single": None, "lookup": None}, [])

    def reject(invalid):
        raise GraphQLError(f"invalid {invalid.value}")

    strict = _schema(ModelQuery(ParentNode), ModelQuery(ChildNode), on_invalid_id=reject)
    assert _execute(strict, query, id=global_id) == (
        {"single": None, "lookup": None},
        [f"invalid {reason.value}", f"invalid {reason.value}"],
    )


@pytest.mark.django_db
def test_single_rejects_an_id_of_another_registered_type():
    child = Child.objects.create(parent=Parent.objects.create(name="alpha"), name="c")
    child_id = to_global_id("ChildNode", child.pk)
    reasons = []
    schema = _schema(ModelQuery(ParentNode), ModelQuery(ChildNode), on_invalid_id=reasons.append)
    data, errors = _execute(schema, "query ($id: ID!) { parent(id: $id) { name } node(id: $id) { id } }", id=child_id)
    assert (data, errors, reasons) == ({"parent": None, "node": {"id": child_id}}, [], [InvalidRelayId.TYPE])


@pytest.mark.django_db
def test_extra_node_types_resolve_through_their_own_get_node():
    item = BatchItem.objects.create(name="beta", code="b")
    global_id = to_global_id("UnregisteredItemNode", item.pk)
    schema = _schema(ModelQuery(ParentNode), extra_node_types=(UnregisteredItemNode,))
    data, errors = _execute(
        schema, "query ($id: ID!) { node(id: $id) { ... on UnregisteredItemNode { name } } }", id=global_id
    )
    assert (data, errors) == ({"node": {"name": "beta"}}, [])


class ParentWithXChildrenNode(NodeMixin, DjangoObjectType):
    queryset_resolvers = [_parents_with_x_children]

    class Meta:
        model = Parent
        interfaces = (graphene.relay.Node,)
        fields = ("name",)
        skip_registry = True


@pytest.mark.django_db
def test_scope_joining_many_rows_still_returns_the_single_row():
    parent = Parent.objects.create(name="alpha")
    Child.objects.create(parent=parent, name="x1")
    Child.objects.create(parent=parent, name="x2")
    global_id = to_global_id("ParentWithXChildrenNode", parent.pk)
    registered = _schema(ModelQuery(ParentWithXChildrenNode, name="parent"))
    stock = graphene.Schema(
        query=type("Query", (graphene.ObjectType,), {"parent": graphene.relay.Node.Field(ParentWithXChildrenNode)}),
        auto_camelcase=False,
    )
    for schema in (registered, stock):
        assert _execute(schema, "query ($id: ID!) { parent(id: $id) { name } }", id=global_id) == (
            {"parent": {"name": "alpha"}},
            [],
        )


@pytest.mark.django_db
def test_stock_node_field_returns_null_for_a_malformed_primary_key():
    schema = graphene.Schema(
        query=type("Query", (graphene.ObjectType,), {"parent": graphene.relay.Node.Field(ParentNode)})
    )
    data, errors = _execute(
        schema, "query ($id: ID!) { parent(id: $id) { name } }", id=to_global_id("ParentNode", "abc")
    )
    assert (data, errors) == ({"parent": None}, [])


class ChildNameFilter(django_filters.FilterSet):
    name = django_filters.CharFilter()

    class Meta:
        model = Child
        fields = []


class FilteredChildNode(NodeMixin, DjangoObjectType):
    queryset_resolvers = [_every_row]

    class Meta:
        model = Child
        interfaces = (graphene.relay.Node,)
        fields = ("name",)
        filterset_class = ChildNameFilter
        skip_registry = True


@pytest.mark.django_db
def test_set_adds_pk_to_a_filterset_without_it():
    parent = Parent.objects.create(name="alpha")
    Child.objects.create(parent=parent, name="c")
    target = Child.objects.create(parent=parent, name="c")
    schema = _schema(ModelQuery(FilteredChildNode, name="child"))
    data, errors = _execute(
        schema, 'query ($pk: Int!) { child_set(pk: $pk, name: "c") { edges { node { name } } } }', pk=target.pk
    )
    assert (data, errors) == ({"child_set": {"edges": [{"node": {"name": "c"}}]}}, [])


@pytest.mark.django_db
def test_single_name_renames_only_the_single_field():
    parent = Parent.objects.create(name="alpha")
    schema = _schema(ModelQuery(ParentNode, single_name="parent_node"))
    data, errors = _execute(
        schema,
        "query ($id: ID!) { parent_node(id: $id) { name } parent_set { edges { node { name } } } }",
        id=to_global_id("ParentNode", parent.pk),
    )
    assert (data, errors) == (
        {"parent_node": {"name": "alpha"}, "parent_set": {"edges": [{"node": {"name": "alpha"}}]}},
        [],
    )
    assert "parent" not in schema.graphql_schema.query_type.fields


def test_registering_a_type_without_a_scope_is_rejected():
    class UnscopedParentNode(DjangoObjectType):
        class Meta:
            model = Parent
            interfaces = (graphene.relay.Node,)
            fields = ("name",)
            skip_registry = True

    with pytest.raises(ImproperlyConfigured, match="UnscopedParentNode"):
        model_query_fields([ModelQuery(UnscopedParentNode)])


def test_single_and_node_keep_the_node_field_signature():
    stock = graphene.Schema(
        query=type(
            "Query",
            (graphene.ObjectType,),
            {"parent": graphene.relay.Node.Field(ParentNode), "node": graphene.relay.Node.Field()},
        ),
        types=[ChildNode, ProfileNode],
        auto_camelcase=False,
    )

    def signature(schema, name):
        field = schema.graphql_schema.query_type.fields[name]
        return str(field.type), {key: (str(arg.type), arg.description) for key, arg in field.args.items()}

    for name in ("parent", "node"):
        assert signature(SCHEMA, name) == signature(stock, name)


def _count_queries(query):
    with CaptureQueriesContext(connection) as captured:
        data, errors = _execute(SCHEMA, query)
    assert errors == []
    return len(captured.captured_queries), data


@pytest.mark.django_db
def test_related_parents_are_fetched_once_per_page_and_hidden_parents_are_null():
    query = "{ child_set { edges { node { name parent { name } again: parent { name } } } } }"
    alpha = Parent.objects.create(name="alpha")
    beta = Parent.objects.create(name="beta")
    Child.objects.create(parent=alpha, name="c1")
    one_row, _ = _count_queries(query)
    for index, parent in enumerate((beta, alpha, beta), start=2):
        Child.objects.create(parent=parent, name=f"c{index}")
    four_rows, data = _count_queries(query)
    assert four_rows == one_row
    assert [(edge["node"]["parent"], edge["node"]["again"]) for edge in data["child_set"]["edges"]] == [
        ({"name": "alpha"}, {"name": "alpha"}),
        (None, None),
        ({"name": "alpha"}, {"name": "alpha"}),
        (None, None),
    ]


@pytest.mark.django_db
def test_reverse_one_to_one_is_fetched_once_per_page():
    query = "{ parent_set { edges { node { name profile { bio } } } } }"
    Profile.objects.create(parent=Parent.objects.create(name="a1"), bio="about")
    one_row, _ = _count_queries(query)
    Profile.objects.create(parent=Parent.objects.create(name="a2"), bio="hidden")
    Parent.objects.create(name="a3")
    three_rows, data = _count_queries(query)
    assert three_rows == one_row
    assert [edge["node"]["profile"] for edge in data["parent_set"]["edges"]] == [{"bio": "about"}, None, None]


@pytest.mark.django_db
def test_related_parent_of_a_single_row_applies_the_scope():
    child = Child.objects.create(parent=Parent.objects.create(name="beta"), name="c")
    data, errors = _execute(
        SCHEMA, "query ($id: ID!) { child(id: $id) { parent { name } } }", id=to_global_id("ChildNode", child.pk)
    )
    assert (data, errors) == ({"child": {"parent": None}}, [])
