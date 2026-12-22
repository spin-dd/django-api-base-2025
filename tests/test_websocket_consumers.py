from django.test import override_settings

import graphene
import pytest
from asgiref.sync import async_to_sync
from channels.testing import WebsocketCommunicator
from graphql import GraphQLResolveInfo

from apibase.consumers import create_schema_consumer
from tests.models import Parent


class Query(graphene.ObjectType):
    parent_name = graphene.String(required=True)

    def resolve_parent_name(self, info: GraphQLResolveInfo) -> str:
        return Parent.objects.get(name="websocket-parent").name


@pytest.mark.django_db(transaction=True)
@override_settings(CHANNEL_LAYERS={"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}})
def test_websocket_query_can_read_the_django_orm() -> None:
    Parent.objects.create(name="websocket-parent")
    consumer = create_schema_consumer(graphene.Schema(query=Query))

    async def request() -> None:
        socket = WebsocketCommunicator(consumer.as_asgi(), "/graphql/", subprotocols=["graphql-transport-ws"])
        connected, protocol = await socket.connect(timeout=5)
        assert (connected, protocol) == (True, "graphql-transport-ws")
        try:
            await socket.send_json_to({"type": "connection_init"})
            assert (await socket.receive_json_from(timeout=5))["type"] == "connection_ack"
            await socket.send_json_to({"id": "1", "type": "subscribe", "payload": {"query": "{ parentName }"}})
            assert await socket.receive_json_from(timeout=5) == {
                "id": "1",
                "type": "next",
                "payload": {"data": {"parentName": "websocket-parent"}},
            }
        finally:
            await socket.disconnect()

    async_to_sync(request)()
