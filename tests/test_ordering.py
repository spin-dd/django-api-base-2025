"""REST ordering keeps one row per object: multi-valued terms are ignored."""

from typing import TypeVar

from django.contrib.auth.models import Group, User
from django.contrib.contenttypes.models import ContentType
from django.db.models import Min

import pytest
from rest_framework import serializers
from rest_framework.test import APIRequestFactory

from apibase.filters import OrderingFilter
from apibase.viewsets import BaseModelViewSet
from tests.models import Child, Parent, Vendor, VendorNote, VendorTag

pytestmark = pytest.mark.django_db


class TagSerializer(serializers.ModelSerializer):
    vendor_name = serializers.CharField(source="vendor.name")

    class Meta:
        model = VendorTag
        fields = ["id", "name", "vendor_name"]


class NoteSerializer(serializers.ModelSerializer):
    class Meta:
        model = VendorNote
        fields = ["id", "text"]


class VendorSerializer(serializers.ModelSerializer):
    tags = TagSerializer(many=True, read_only=True)
    notes = NoteSerializer(many=True, read_only=True)

    class Meta:
        model = Vendor
        fields = ["id", "name", "tags", "notes"]


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "username", "groups"]


class ChildSerializer(serializers.ModelSerializer):
    class Meta:
        model = Child
        fields = ["id", "name"]


class ParentSerializer(serializers.ModelSerializer):
    child_set = ChildSerializer(many=True, read_only=True)

    class Meta:
        model = Parent
        fields = ["id", "name", "child_set"]


class _OrderedViewSet(BaseModelViewSet):
    filter_backends = [OrderingFilter]
    ordering = ["id"]


class VendorViewSet(_OrderedViewSet):
    queryset = Vendor.all_objects.all()
    serializer_class = VendorSerializer


class DeclaredVendorViewSet(VendorViewSet):
    queryset = Vendor.all_objects.annotate(first_tag=Min("tags__name"))
    ordering_fields = ["name", "first_tag", "tags__name"]


class TagViewSet(_OrderedViewSet):
    queryset = VendorTag.objects.all()
    serializer_class = TagSerializer


class UserViewSet(_OrderedViewSet):
    queryset = User.objects.all()
    serializer_class = UserSerializer


class ParentViewSet(_OrderedViewSet):
    queryset = Parent.objects.all()
    serializer_class = ParentSerializer


SORT_KEYS = ("a", "b", "m", "y", "z")
_Row = TypeVar("_Row")


def _owner(key: str, many: _Row, single: _Row) -> _Row:
    """Give ``many`` the related rows at both ends of the key and pk order."""
    return single if key == "m" else many


@pytest.fixture
def rows() -> None:
    tagged, plain = Vendor.all_objects.create(name="tagged"), Vendor.all_objects.create(name="plain")
    vendor_type = ContentType.objects.get_for_model(Vendor)
    for key in SORT_KEYS:
        vendor = _owner(key, tagged, plain)
        VendorTag.objects.create(vendor=vendor, name=key)
        VendorNote.objects.create(content_type=vendor_type, object_id=vendor.pk, text=key)

    grouped, single = User.objects.create(username="grouped"), User.objects.create(username="single")
    for key in SORT_KEYS:
        _owner(key, grouped, single).groups.add(Group.objects.create(name=key))

    parent = Parent.objects.create(name="parent")
    Parent.objects.create(name="childless")
    for key in ("a", "z"):
        Child.objects.create(parent=parent, name=key)


def _walk_pages(viewset: type[BaseModelViewSet], ordering: str, label: str) -> tuple[int, list[str]]:
    """Return the count and the item labels of every page, one item per page."""
    view = viewset.as_view({"get": "list"})
    first = view(APIRequestFactory().get("/", {"ordering": ordering, "page_size": 1})).data
    pages = [first] + [
        view(APIRequestFactory().get("/", {"ordering": ordering, "page_size": 1, "page": number})).data
        for number in first["page_range"][1:]
    ]
    return first["count"], [row[label] for page in pages for row in page["results"]]


@pytest.mark.usefixtures("rows")
@pytest.mark.parametrize(
    ("viewset", "ordering", "label", "default_order"),
    [
        (VendorViewSet, "tags", "name", ["tagged", "plain"]),
        (VendorViewSet, "-notes", "name", ["tagged", "plain"]),
        (DeclaredVendorViewSet, "tags__name", "name", ["tagged", "plain"]),
        (UserViewSet, "-groups", "username", ["grouped", "single"]),
        (ParentViewSet, "child_set", "name", ["parent", "childless"]),
    ],
    ids=["reverse_fk", "generic_relation", "declared_reverse_fk", "m2m", "unresolved_accessor"],
)
def test_term_that_cannot_keep_one_row_per_object_falls_back_to_default(
    viewset: type[BaseModelViewSet], ordering: str, label: str, default_order: list[str]
) -> None:
    assert _walk_pages(viewset, ordering, label) == (len(default_order), default_order)


@pytest.mark.usefixtures("rows")
@pytest.mark.parametrize(
    ("viewset", "ordering", "label", "first"),
    [
        (DeclaredVendorViewSet, "-first_tag", "name", "plain"),
        (TagViewSet, "vendor__name", "vendor_name", "plain"),
    ],
    ids=["annotation", "forward_fk"],
)
def test_single_valued_term_still_orders(
    viewset: type[BaseModelViewSet], ordering: str, label: str, first: str
) -> None:
    assert _walk_pages(viewset, ordering, label)[1][0] == first
