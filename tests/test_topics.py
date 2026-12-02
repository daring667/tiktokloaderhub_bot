"""Results must land in the forum topic their link arrived in.

Reported from a group with topics: a link posted in «Видосики» came back in
the main topic. Telegram files a message by `message_thread_id` and a send
without one goes to General, but Pyrogram 2.0.106 predates forum topics
entirely — no send method takes that argument and `Message` does not carry it.
Replying to the message that asked for the download threads it instead,
because Telegram files a reply into the topic of the message it answers.
"""
import pytest
from unittest.mock import patch, AsyncMock, MagicMock

from handlers.base import thread_target
from _helpers import FakeApp, make_message, make_client


class TestThreadTarget:

    def test_it_replies_to_the_asking_message(self):
        assert thread_target(make_message("x", message_id=4242)) == {
            "reply_to_message_id": 4242}

    def test_no_id_means_no_keywords(self):
        """Splatted straight into a send, so it has to stay empty."""
        assert thread_target(object()) == {}
        assert thread_target(None) == {}

    def test_a_missing_id_is_not_sent_as_none(self):
        message = MagicMock()
        message.id = None
        assert thread_target(message) == {}


class TestYouTubeStaysInItsTopic:

    URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    MB = 1024 * 1024

    def _register(self, db=None):
        from handlers.youtube import register
        app = FakeApp()
        register(app, db if db is not None else MagicMock())
        return app.message_handlers[0]

    def _meta(self, streams):
        meta = MagicMock()
        meta.length = 60
        meta.streams = streams
        meta.title = "Test"
        meta.url = self.URL
        return meta

    @pytest.mark.asyncio
    async def test_video_is_sent_as_a_reply(self, tmp_path):
        handler = self._register()
        message = make_message(self.URL, message_id=77)
        client = make_client()
        fake = tmp_path / "v.mp4"

        streams = [{"itag": "18", "res": "360p", "width": 640, "height": 360,
                    "filesize": 5 * self.MB, "type": "video"}]
        with patch("handlers.youtube.YouTubeDownloader") as MockYT:
            meta = self._meta(streams)

            async def download(itag, filename, msg, status_msg):
                fake.write_bytes(b"x")
                return str(fake)

            meta.download = AsyncMock(side_effect=download)
            MockYT.return_value = meta
            await handler(client, message)

        assert client.send_video.await_args.kwargs["reply_to_message_id"] == 77

    @pytest.mark.asyncio
    async def test_audio_is_sent_as_a_reply(self, tmp_path):
        db = MagicMock()
        db.get_user_settings.return_value = {"format": "mp3"}
        handler = self._register(db)
        message = make_message(self.URL, message_id=78)
        client = make_client()
        fake = tmp_path / "a.mp3"

        streams = [
            {"itag": "18", "res": "360p", "width": 640, "height": 360,
             "filesize": 5 * self.MB, "type": "video"},
            {"itag": "bestaudio", "res": "audio (mp3)",
             "filesize": 1 * self.MB, "type": "audio"},
        ]
        with patch("handlers.youtube.YouTubeDownloader") as MockYT:
            meta = self._meta(streams)

            async def download(itag, filename, msg, status_msg):
                fake.write_bytes(b"x")
                return str(fake)

            meta.download = AsyncMock(side_effect=download)
            MockYT.return_value = meta
            await handler(client, message)

        assert client.send_audio.await_args.kwargs["reply_to_message_id"] == 78


class TestTikTokStaysInItsTopic:

    URL = "https://www.tiktok.com/@user/video/123"
    PHOTO_URL = "https://www.tiktok.com/@user/photo/789"

    def _register(self):
        from handlers.tiktok import TikTokHandler
        app = FakeApp()
        TikTokHandler(app, MagicMock()).register()
        return app.message_handlers[0]

    @pytest.mark.asyncio
    async def test_video_is_sent_as_a_reply(self, tmp_path):
        handler = self._register()
        message = make_message(self.URL, message_id=55)
        client = make_client()
        fake = tmp_path / "v.mp4"
        fake.write_bytes(b"x")

        with patch("handlers.tiktok.TikTokDownloader") as MockDl, \
             patch("handlers.tiktok.asyncio.sleep", new=AsyncMock()):
            MockDl.return_value.probe = AsyncMock(return_value={"data": {}})
            MockDl.return_value.download = AsyncMock(return_value=str(fake))
            await handler(client, message)

        assert client.send_video.await_args.kwargs["reply_to_message_id"] == 55

    @pytest.mark.asyncio
    async def test_a_slideshow_album_is_sent_as_a_reply(self, tmp_path):
        handler = self._register()
        message = make_message(self.PHOTO_URL, message_id=56)
        client = make_client()
        client.send_media_group = AsyncMock()

        paths = [str(tmp_path / f"i{i}.jpg") for i in range(3)]
        for p in paths:
            open(p, "wb").close()

        with patch("handlers.tiktok.TikTokDownloader") as MockDl, \
             patch("handlers.tiktok.asyncio.sleep", new=AsyncMock()):
            MockDl.return_value.probe = AsyncMock(
                return_value={"data": {"images": paths}})
            MockDl.return_value.download_slideshow = AsyncMock(return_value=paths)
            await handler(client, message)

        call = client.send_media_group.await_args
        assert call.kwargs["reply_to_message_id"] == 56
        # The chat and the media stay positional, as the other tests expect.
        assert call.args[0] == message.chat.id
        assert len(call.args[1]) == 3

    @pytest.mark.asyncio
    async def test_every_chunk_of_a_long_slideshow_is_threaded(self, tmp_path):
        """Chunk two would otherwise drift into the main topic on its own."""
        handler = self._register()
        message = make_message(self.PHOTO_URL, message_id=57)
        client = make_client()
        client.send_media_group = AsyncMock()

        paths = [str(tmp_path / f"i{i}.jpg") for i in range(13)]
        for p in paths:
            open(p, "wb").close()

        with patch("handlers.tiktok.TikTokDownloader") as MockDl, \
             patch("handlers.tiktok.asyncio.sleep", new=AsyncMock()):
            MockDl.return_value.probe = AsyncMock(
                return_value={"data": {"images": paths}})
            MockDl.return_value.download_slideshow = AsyncMock(return_value=paths)
            await handler(client, message)

        assert client.send_media_group.await_count == 2
        for call in client.send_media_group.await_args_list:
            assert call.kwargs["reply_to_message_id"] == 57


class TestInstagramStaysInItsTopic:

    URL = "https://www.instagram.com/reel/ABC123/"

    @pytest.mark.asyncio
    async def test_video_is_sent_as_a_reply(self, tmp_path):
        from handlers.instagram import register
        app = FakeApp()
        register(app, MagicMock())
        handler = app.message_handlers[0]

        message = make_message(self.URL, message_id=88)
        client = make_client()
        fake = tmp_path / "v.mp4"

        with patch("handlers.instagram.InstagramDownloader") as MockDl:
            instance = MockDl.return_value
            instance.title = "Reel"

            async def download(filename):
                fake.write_bytes(b"x")
                return str(fake)

            instance.download = AsyncMock(side_effect=download)
            await handler(client, message)

        assert client.send_video.await_args.kwargs["reply_to_message_id"] == 88


class TestTwitterStaysInItsTopic:

    URL = "https://twitter.com/user/status/123456"

    @pytest.mark.asyncio
    async def test_video_is_sent_as_a_reply(self, tmp_path):
        from handlers.twitter import register
        app = FakeApp()
        register(app, MagicMock())
        handler = app.message_handlers[0]

        message = make_message(self.URL, message_id=99)
        client = make_client()
        fake = tmp_path / "v.mp4"

        with patch("handlers.twitter.TwitterDownloader") as MockDl:
            instance = MockDl.return_value
            instance.title = "Tweet"

            async def download(filename):
                fake.write_bytes(b"x")
                return str(fake)

            instance.download = AsyncMock(side_effect=download)
            await handler(client, message)

        assert client.send_video.await_args.kwargs["reply_to_message_id"] == 99
