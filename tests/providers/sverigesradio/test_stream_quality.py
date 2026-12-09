"""Test stream selection with simulated Sveriges Radio responses."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from music_assistant_models.enums import ContentType, MediaType, StreamType

from music_assistant.providers.sverigesradio import P2_FLAC_URL, SverigesRadio
from tests.common import use_real_create_task


@pytest.mark.parametrize(
    ("quality", "station", "probe_types", "templates", "path", "codec", "stream_type"),
    [
        (None, 163, [], [""], "standard", ContentType.MP3, StreamType.HTTP),
        ("best", 163, ["audio/aac"], ["5"], "5", ContentType.AAC, StreamType.HTTP),
        (
            "best",
            132,
            ["text/html", "application/x-mpegURL"],
            ["5", "10"],
            "redirected.m3u8",
            ContentType.AAC,
            StreamType.HLS,
        ),
        (
            "best",
            132,
            ["text/html", "text/html"],
            ["5", "10", ""],
            "standard",
            ContentType.MP3,
            StreamType.HTTP,
        ),
        ("lossless", 163, ["application/ogg"], [], P2_FLAC_URL, ContentType.OGG, StreamType.HTTP),
        ("lossless", 163, ["text/html", "audio/aac"], ["5"], "5", ContentType.AAC, StreamType.HTTP),
        ("lossless", 2562, ["audio/aac"], ["5"], "5", ContentType.AAC, StreamType.HTTP),
    ],
    ids=[
        "standard-by-default",
        "direct-aac",
        "fallback-to-hls",
        "fallback-to-standard",
        "p2-flac",
        "p2-flac-fallback",
        "p2-musik-uses-aac",
    ],
)
async def test_stream_quality(
    quality: str | None,
    station: int,
    probe_types: list[str],
    templates: list[str],
    path: str,
    codec: ContentType,
    stream_type: StreamType,
) -> None:
    """Select the first available stream and stop probing once it is found."""
    mass = MagicMock()
    mass.cache.get_with_freshness = AsyncMock(return_value=(None, False, False))
    mass.cache.set = AsyncMock()
    use_real_create_task(mass)
    base = "https://example.test/"
    responses = []
    for template in templates:
        response = MagicMock()
        channel = {"id": station, "liveaudio": {"url": base + (template or "standard")}}
        response.__aenter__.return_value.json = AsyncMock(return_value={"channels": [channel]})
        responses.append(response)
    mass.http_session.get.side_effect = responses
    probes = []
    for mime in probe_types:
        probe = MagicMock()
        probe.__aenter__.return_value = MagicMock(
            status=200, content_type=mime, url=base + "redirected.m3u8"
        )
        probes.append(probe)
    mass.http_session.head.side_effect = probes

    config = MagicMock(instance_id="sr_test")
    config.get_value.side_effect = lambda key, default=None: (
        quality if key == "quality" else default
    )
    provider = SverigesRadio(mass, MagicMock(domain="sverigesradio"), config)
    await provider.handle_async_init()
    assert (await provider.get_config_entries())[0].default_value == "standard"
    details = await provider.get_stream_details(str(station), MediaType.RADIO)

    assert (details.path, details.audio_format.content_type, details.stream_type) == (
        P2_FLAC_URL if path == P2_FLAC_URL else base + path,
        codec,
        stream_type,
    )
    if codec == ContentType.OGG:
        assert details.audio_format.codec_type == ContentType.FLAC
    probed_urls = [call.args[0] for call in mass.http_session.head.call_args_list]
    assert (P2_FLAC_URL in probed_urls) == (station == 163 and quality == "lossless")
    assert mass.http_session.head.call_count == len(probe_types)
    params = [call.kwargs["params"] for call in mass.http_session.get.call_args_list]
    assert [p.get("liveaudiotemplateid", "") for p in params] == templates
    assert all(
        p.get("audioquality") == ("hi" if template else None)
        for p, template in zip(params, templates, strict=True)
    )
