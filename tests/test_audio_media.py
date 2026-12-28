import base64
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from yarl import URL

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from audio_groups import AudioGroups, MUSIC_GROUP, Problem
from media_tools import MediaTools


class AudioMediaTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.speakers = [{"dsn": "a", "name": "One", "deviceType": "echo"},
                         {"dsn": "b", "name": "Two", "deviceType": "echo"},
                         {"dsn": "c", "name": "Three", "deviceType": "echo"}]
        self.room = {"id": "amzn1.alexa.endpointGroup.room-1", "name": "Room"}
        self.group = {"id": "music-1", "name": "Music Test", "spaceId": "room-1",
                      "clusterType": MUSIC_GROUP, "members": [
                          {"dsn": "a", "deviceType": "echo", "speakerChannel": "ALL"},
                          {"dsn": "b", "deviceType": "echo", "speakerChannel": "ALL"},
                      ]}
        self.request = AsyncMock()
        home = SimpleNamespace(request=self.request, groups=AsyncMock(return_value=[self.room]))
        home.api = SimpleNamespace(_session_state_data=SimpleNamespace(language="en-US", retail_site_url=URL("https://www.amazon.com")),
                                   _http_wrapper=SimpleNamespace(refresh_data=AsyncMock(return_value=(True, {"access_token": "test"}))))
        home._send = AsyncMock()
        self.audio = AudioGroups(home)
        self.media = MediaTools(home)

    async def test_speaker_reads_and_create_use_app_group_types_and_room_id(self):
        self.request.side_effect = [{"groups": [self.group, {**self.group, "clusterType": "stereo"}]},
                                    {"deviceList": self.speakers}]
        self.assertEqual(len(await self.audio.read("list")), 1)
        self.assertEqual(len(await self.audio.read("candidates")), 3)
        self.request.reset_mock()
        self.request.side_effect = [{"groups": []}, {"deviceList": self.speakers}, None, {"groups": [self.group]}]
        self.assertEqual(await self.audio.change("Music Test", "create", "Room", "One", "Two"),
                         {"changed": True, "id": "music-1"})
        create = self.request.await_args_list[2]
        self.assertEqual(create.args, ("POST", "/api/wholeHomeAudio/v2/groups"))
        self.assertEqual(create.kwargs["body"], {"groupType": MUSIC_GROUP, "groupId": None, "name": "Music Test",
                                               "spaceId": "room-1", "device3PDASelected": False,
                                               "members": self.group["members"]})

    async def test_speaker_update_and_delete_keep_the_selected_group_id(self):
        renamed = {**self.group, "name": "New Name"}
        self.request.side_effect = [{"groups": [self.group]}, None, {"groups": [renamed]}]
        await self.audio.change("music-1", "rename", "New Name")
        self.assertEqual(self.request.await_args_list[1].args, ("PUT", "/api/wholeHomeAudio/v2/groups/music-1"))
        self.assertEqual(self.request.await_args_list[1].kwargs["body"]["members"], self.group["members"])
        changed = {**self.group, "members": [self.group["members"][0], {"dsn": "c", "deviceType": "echo", "speakerChannel": "ALL"}]}
        self.request.reset_mock()
        self.request.side_effect = [{"groups": [self.group]}, {"deviceList": self.speakers}, None, {"groups": [changed]}]
        await self.audio.change("music-1", "members", "One", "Three")
        self.assertEqual(self.request.await_args_list[2].kwargs["body"]["members"], changed["members"])
        self.request.reset_mock()
        self.request.side_effect = [{"groups": [self.group]}, None, {"groups": []}]
        await self.audio.change("music-1", "delete")
        self.assertEqual(self.request.await_args_list[1].args, ("DELETE", "/api/lemur/tail/music-1"))
        self.assertEqual(self.request.await_args_list[1].kwargs["body"]["clusterType"], MUSIC_GROUP)

    async def test_media_catalogs_only_return_fields_used_by_the_cli(self):
        self.request.side_effect = [[{"id": "provider", "displayName": "Provider", "availability": "AVAILABLE", "token": "hidden"}],
                                    [{"id": "skill", "friendlyName": "Skill", "enabled": True, "token": "hidden"}]]
        self.assertEqual(await self.media.read("providers"), [{"id": "provider", "name": "Provider", "availability": "AVAILABLE"}])
        self.assertEqual(await self.media.read("skills"), [{"id": "skill", "name": "Skill", "enabled": True, "requiresAccountLinking": None}])

    async def test_radio_search_and_play_preserve_the_selected_provider_id(self):
        self.request.side_effect = [{"id": "owner"}, {"hits": [{"id": "station", "secret": "hidden"}]}]
        self.assertEqual(await self.media.read("radio-search", "classical"), {"hits": [{"id": "station"}]})
        self.assertIn("mediaOwnerCustomerId=owner", self.request.await_args.args[1])
        self.request.side_effect = [{"devices": [{"accountName": "Echo", "serialNumber": "echo-1",
                                                    "deviceType": "echo-type", "deviceFamily": "ECHO"}]}, None]
        await self.media.radio("Echo", "station", "id-123")
        self.assertTrue(self.request.await_args.kwargs["write"])
        token = self.request.await_args.kwargs["body"]["contentToken"]
        self.assertIn(b'["music/tuneIn/stationId","id-123"]', base64.b64decode(base64.b64decode(token[6:])))

    async def test_tunein_search_uses_the_anonymous_directory_only_for_removed_endpoint(self):
        self.request.side_effect = [{"id": "owner"}, Problem("Missing", 404)]
        with patch.object(MediaTools, "tunein_directory", new=AsyncMock(return_value=[{"id": "s123", "name": "Test"}])) as public:
            self.assertEqual(await self.media.read("radio-search", "classical"), [{"id": "s123", "name": "Test"}])
            public.assert_awaited_once_with("classical")
        with patch.object(MediaTools, "public_directory", new=AsyncMock(return_value={"results": {"stations": [
            {"id": 12, "name": "Classical", "description": "Test"},
        ]}})) as public:
            self.assertEqual(await self.media.read("iheart-search", "classical"), [{"id": 12, "name": "Classical"}])
            public.assert_awaited_once_with("https://us.api.iheart.com/api/v3/search/all", {"keywords": "classical"}, "iHeartRadio")

    async def test_opening_audiobook_requires_amazon_to_validate_the_search(self):
        self.request.side_effect = [{"devices": [{"accountName": "Echo", "serialNumber": "echo-1", "deviceType": "echo-type",
                                                   "deviceFamily": "ECHO", "deviceOwnerCustomerId": "owner"}]},
                                    {"result": "VALID", "operationPayload": "approved"}, None]
        await self.media.audiobook("Echo", "Book")
        self.assertEqual(self.request.await_args.args, ("POST", "/api/behaviors/preview"))
        self.assertIn("approved", self.request.await_args.kwargs["body"]["sequenceJson"])
        self.assertTrue(self.request.await_args.kwargs["write"])

    async def test_skill_enable_and_disable_use_the_stage_and_only_the_offered_id(self):
        for state, method in ((True, "POST"), (False, "DELETE")):
            self.request.side_effect = [[{"id": "test-id", "friendlyName": "Skill", "enabled": not state}],
                                        {"alexaApiUrl": "https://api.amazonalexa.com"}]
            self.assertEqual(await self.media.skill("Skill", state, "live"), {"changed": True})
            call = self.media.home._send.await_args.args
            self.assertEqual((call[0], call[1].path), (method, "/api/v1/skills/test-id/stages/live/enablement"))
        self.request.side_effect = [[{"id": "test-id", "friendlyName": "Skill", "enabled": False, "requiresAccountLinking": True}]]
        with self.assertRaisesRegex(Problem, "Link this skill"):
            await self.media.skill("Skill", True, "live")

    async def test_voice_history_reads_two_pages_and_suppresses_tokens(self):
        api = self.media.home.api
        api._history_handler = SimpleNamespace(_update_vocal_history_token=AsyncMock(), _csrf_a2z_token="test-csrf")
        api._http_wrapper.session_request = AsyncMock(return_value=(None, "http-response"))
        api._http_wrapper.response_to_json = AsyncMock(side_effect=[
            {"customerHistoryRecords": [{"timestamp": 1, "voiceHistoryRecordItems": [{"recordItemType": "VOICE", "token": "hidden"}]}],
             "nextRequestToken": "next"}, {"customerHistoryRecords": [{"timestamp": 2, "recordType": "VOICE"}]},
        ])
        rows = await self.media.history("1", "2")
        self.assertEqual(rows, [{"timestamp": 1, "voiceHistoryRecordItems": [{"recordItemType": "VOICE"}]},
                                {"timestamp": 2, "recordType": "VOICE"}])
        self.assertEqual(api._http_wrapper.session_request.await_args.args[2], {"previousRequestToken": "next"})
