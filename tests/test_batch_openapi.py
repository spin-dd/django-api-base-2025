from django.test import override_settings

import pytest
from rest_framework.routers import SimpleRouter
from rest_framework.test import APIClient

from apibase.serializers import BaseModelSerializer
from apibase.viewsets import BaseModelViewSet
from tests.models import BatchItem

SchemaGenerator = pytest.importorskip("drf_spectacular.generators").SchemaGenerator


class BatchSchemaItemSerializer(BaseModelSerializer):
    class Meta:
        model = BatchItem
        fields = ["id", "name", "code"]


class BatchSchemaItemViewSet(BaseModelViewSet):
    queryset = BatchItem.objects.all()
    serializer_class = BatchSchemaItemSerializer


router = SimpleRouter()
router.register("items", BatchSchemaItemViewSet)
urlpatterns = router.urls


@pytest.mark.django_db
@override_settings(ROOT_URLCONF=__name__)
@pytest.mark.parametrize(
    ("method", "action", "status_code", "serializer_name"),
    [
        ("post", "batch_create", 201, "BatchSchemaItem"),
        ("patch", "batch_update", 200, "PatchedBatchSchemaItem"),
    ],
)
def test_batch_write_openapi_matches_api(method: str, action: str, status_code: int, serializer_name: str) -> None:
    path = f"/items/{action}/"
    payload = [{"name": "changed"}]
    if method == "patch":
        item = BatchItem.objects.create(name="original", code="first")
        payload[0]["id"] = item.pk
    else:
        payload[0]["code"] = "first"

    response = getattr(APIClient(), method)(path, payload, format="json")
    assert response.status_code == status_code
    assert response.json()[0]["name"] == "changed"

    operation = SchemaGenerator().get_schema(public=True)["paths"][path][method]
    request_schema = operation["requestBody"]["content"]["application/json"]["schema"]
    response_schema = operation["responses"][str(status_code)]["content"]["application/json"]["schema"]
    assert request_schema == {"type": "array", "items": {"$ref": f"#/components/schemas/{serializer_name}"}}
    assert response_schema == {"type": "array", "items": {"$ref": "#/components/schemas/BatchSchemaItem"}}
