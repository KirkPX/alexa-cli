import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from yarl import URL

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from communications import Communications, Problem


class CommunicationsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.call = AsyncMock()
        self.home = SimpleNamespace(
            api=SimpleNamespace(_session_state_data=SimpleNamespace(domain="com", language="en-US"),
                                _http_wrapper=SimpleNamespace(_load_website_cookies=Mock(return_value={}))),
            http=SimpleNamespace(cookie_jar=Mock()), root=URL("https://alexa.amazon.com"),
            csrf_token=AsyncMock(return_value="test-csrf"), _send=self.call, request=AsyncMock(),
        )
        self.service = Communications(self.home)

    async def test_household_and_identity_reads_remove_unneeded_account_fields(self):
        self.home.request.return_value = {"accounts": [{"id": "test-account", "firstName": "Test", "email": "removed"}]}
        self.assertEqual(await self.service.read("household"), [{"id": "test-account", "name": "Test", "role": None}])
        self.call.return_value = [{"commsId": "test-comms", "displayName": "Testing", "accessToken": "discard"}]
        self.assertEqual(await self.service.read("identities"), [{"id": "test-comms", "name": "Testing"}])
        self.assertEqual(self.call.await_args.args[1].host, "alexa-comms-mobile-service.amazon.com")

    async def test_contacts_and_conversations_use_the_selected_identity(self):
        accounts = [{"commsId": "first"}, {"commsId": "second"}]
        self.call.side_effect = [accounts]
        with self.assertRaisesRegex(Problem, "Use --identity"):
            await self.service.read("contacts")
        self.call.side_effect = [accounts, {"contacts": [{"contactId": "id", "firstName": "Test", "lastName": "Contact"}]}]
        self.assertEqual(await self.service.read("contacts", "second"), [{"id": "id", "name": "Test Contact"}])
        self.assertEqual(self.call.await_args.args[1].path, "/users/second/contacts")
        self.call.side_effect = [accounts, [{"conversationId": "thread", "lastMessageId": "1"}]]
        self.assertEqual((await self.service.read("conversations", "second"))[0]["id"], "thread")

    async def test_message_and_delete_are_limited_to_the_selected_conversation(self):
        accounts = [{"commsId": "sender"}]
        conversations = [{"conversationId": "thread", "lastMessageId": "last"}]
        self.call.side_effect = [accounts, conversations, None, accounts, conversations, None]
        await self.service.change("thread", "send", "", "Fake message")
        method, path, body, headers, parse = self.call.await_args.args
        self.assertEqual((method, path.path), ("POST", "/users/sender/conversations/thread/messages"))
        self.assertEqual((body[0]["sender"], body[0]["payload"], headers["csrf"], parse),
                         ("sender", {"text": "Fake message"}, "test-csrf", False))
        await self.service.change("thread", "delete", "")
        method, path, *_ = self.call.await_args.args
        self.assertEqual((method, path.query["lastMessageId"]), ("DELETE", "last"))
