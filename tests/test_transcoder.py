"""Tests for the ABR transcoder module.

Run with: python3 -m pytest tests/test_transcoder.py -v
"""

import sys
from pathlib import Path

import pytest

# Add sidecar to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from sidecar import transcoder as transcoder_mod
from sidecar.cache import CACHE_VERSION
from sidecar.transcoder import (
    ABRTranscoder,
    HWACCEL_TEMPLATES,
    QualityTier,
    _parse_bitrate_kbps,
)


class TestParseBitrate:
    def test_kbps(self):
        assert _parse_bitrate_kbps("2000k") == 2000

    def test_mbps(self):
        assert _parse_bitrate_kbps("4M") == 4000

    def test_plain_number(self):
        assert _parse_bitrate_kbps("1500") == 1500

    def test_with_whitespace(self):
        assert _parse_bitrate_kbps("  2000k  ") == 2000

    def test_fractional_mbps(self):
        assert _parse_bitrate_kbps("2.5M") == 2500


class TestHwaccelTemplates:
    """Verify all hwaccel templates have required keys and valid format strings."""

    def test_all_templates_have_required_keys(self):
        for name, template in HWACCEL_TEMPLATES.items():
            assert "decode" in template, f"{name} missing 'decode'"
            assert "scale" in template, f"{name} missing 'scale'"
            assert "encode" in template, f"{name} missing 'encode'"

    def test_default_template_exists(self):
        assert "default" in HWACCEL_TEMPLATES

    def test_nvidia_template_exists(self):
        assert "preset-nvidia" in HWACCEL_TEMPLATES

    def test_vaapi_template_exists(self):
        assert "preset-vaapi" in HWACCEL_TEMPLATES

    def test_every_template_disables_b_frames(self):
        """B-frames break Safari on these recordings.

        Frigate's source files are variable frame rate (camera jitter of a few
        hundred ms is normal). A reordering encoder derives each B-frame's DTS
        from a constant frame duration, so on a long frame interval the DTS
        goes backwards and the mpegts muxer bumps it to prev+1 tick. Safari's
        decoder stops after the first such run of samples - video freezes while
        audio keeps playing. Chrome tolerates it, which is why this only shows
        up on WebKit.
        """
        for name, template in HWACCEL_TEMPLATES.items():
            assert "-bf 0" in template["encode"], f"{name} does not disable B-frames"

    def test_templates_format_without_error(self):
        params = {
            "gpu": "0",
            "w": "1280",
            "h": "720",
            "bitrate": "2000k",
            "maxrate": "2000k",
            "bufsize": "4000k",
        }
        for name, template in HWACCEL_TEMPLATES.items():
            # Should not raise KeyError or ValueError
            template["decode"].format(**params)
            template["scale"].format(**params)
            template["encode"].format(**params)


class TestCachePath:
    def test_deterministic(self, tmp_path):
        t = ABRTranscoder("/usr/bin/ffmpeg", "default", 0, str(tmp_path))
        tier = QualityTier("720p", 1280, 720, "2000k")
        p1 = t.cache_path_for("/recordings/a.mp4", tier)
        p2 = t.cache_path_for("/recordings/a.mp4", tier)
        assert p1 == p2

    def test_different_tiers_different_paths(self, tmp_path):
        t = ABRTranscoder("/usr/bin/ffmpeg", "default", 0, str(tmp_path))
        tier_720 = QualityTier("720p", 1280, 720, "2000k")
        tier_480 = QualityTier("480p", 854, 480, "800k")
        p1 = t.cache_path_for("/recordings/a.mp4", tier_720)
        p2 = t.cache_path_for("/recordings/a.mp4", tier_480)
        assert p1 != p2

    def test_different_clips_different_paths(self, tmp_path):
        t = ABRTranscoder("/usr/bin/ffmpeg", "default", 0, str(tmp_path))
        tier = QualityTier("720p", 1280, 720, "2000k")
        p1 = t.cache_path_for("/recordings/a.mp4", tier, clip_from_ms=0, duration_ms=10000)
        p2 = t.cache_path_for("/recordings/a.mp4", tier, clip_from_ms=5000, duration_ms=10000)
        assert p1 != p2

    def test_cache_version_is_part_of_the_key(self, tmp_path):
        """Segments cached by an incompatible build must not be reused. The
        sidecar wipes the cache directory when CACHE_VERSION changes; keying on
        it too means a cache that escaped the wipe still cannot be served."""
        tier = QualityTier("720p", 1280, 720, "2000k")
        t = ABRTranscoder("/usr/bin/ffmpeg", "default", 0, str(tmp_path))
        before = t.cache_path_for("/recordings/a.mp4", tier)
        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(transcoder_mod, "CACHE_VERSION", CACHE_VERSION + 1)
        try:
            after = t.cache_path_for("/recordings/a.mp4", tier)
        finally:
            monkeypatch.undo()
        assert before != after

    def test_path_is_ts(self, tmp_path):
        t = ABRTranscoder("/usr/bin/ffmpeg", "default", 0, str(tmp_path))
        tier = QualityTier("720p", 1280, 720, "2000k")
        p = t.cache_path_for("/recordings/a.mp4", tier)
        assert str(p).endswith(".ts")

    def test_path_contains_tier_name(self, tmp_path):
        t = ABRTranscoder("/usr/bin/ffmpeg", "default", 0, str(tmp_path))
        tier = QualityTier("720p", 1280, 720, "2000k")
        p = t.cache_path_for("/recordings/a.mp4", tier)
        assert "720p" in str(p)


class TestBuildCmd:
    def setup_method(self):
        self.transcoder = ABRTranscoder("/usr/bin/ffmpeg", "default", 0, "/tmp/cache")
        self.tier = QualityTier("720p", 1280, 720, "2000k")

    def test_basic_cmd_structure(self):
        cmd = self.transcoder._build_cmd("/input.mp4", "/output.mp4", self.tier)
        assert cmd[0] == "/usr/bin/ffmpeg"
        assert "-i" in cmd
        assert "/input.mp4" in cmd
        assert "/output.mp4" in cmd

    def test_contains_bitrate(self):
        cmd = self.transcoder._build_cmd("/in.mp4", "/out.mp4", self.tier)
        assert "2000k" in cmd

    def test_contains_scale(self):
        cmd = self.transcoder._build_cmd("/in.mp4", "/out.mp4", self.tier)
        cmd_str = " ".join(cmd)
        assert "1280" in cmd_str
        assert "720" in cmd_str

    def test_contains_audio_mapping(self):
        cmd = self.transcoder._build_cmd("/in.mp4", "/out.mp4", self.tier)
        assert "0:a:0?" in cmd

    def test_clip_from_adds_ss(self):
        cmd = self.transcoder._build_cmd("/in.mp4", "/out.mp4", self.tier, clip_from_ms=5000)
        assert "-ss" in cmd
        ss_idx = cmd.index("-ss")
        assert cmd[ss_idx + 1] == "5.000"

    def test_duration_adds_t(self):
        cmd = self.transcoder._build_cmd("/in.mp4", "/out.mp4", self.tier, duration_ms=10000)
        assert "-t" in cmd
        t_idx = cmd.index("-t")
        assert cmd[t_idx + 1] == "10.000"

    def test_no_clip_from_no_ss(self):
        cmd = self.transcoder._build_cmd("/in.mp4", "/out.mp4", self.tier)
        assert "-ss" not in cmd

    def test_nvidia_preset(self):
        t = ABRTranscoder("/usr/bin/ffmpeg", "preset-nvidia", 0, "/tmp/cache")
        cmd = t._build_cmd("/in.mp4", "/out.mp4", self.tier)
        cmd_str = " ".join(cmd)
        assert "h264_nvenc" in cmd_str
        assert "cuda" in cmd_str

    def test_vaapi_preset(self):
        t = ABRTranscoder("/usr/bin/ffmpeg", "preset-vaapi", "/dev/dri/renderD128", "/tmp/cache")
        cmd = t._build_cmd("/in.mp4", "/out.ts", self.tier)
        cmd_str = " ".join(cmd)
        assert "hwaccel qsv" in cmd_str
        assert "h264_qsv" in cmd_str
        assert "vpp_qsv" in cmd_str

    def test_unknown_preset_falls_back_to_default(self):
        t = ABRTranscoder("/usr/bin/ffmpeg", "nonexistent-preset", 0, "/tmp/cache")
        cmd = t._build_cmd("/in.mp4", "/out.mp4", self.tier)
        cmd_str = " ".join(cmd)
        assert "libx264" in cmd_str

    def test_hwaccel_cmd_disables_b_frames(self):
        for preset in ("preset-vaapi", "preset-nvidia", "preset-rkmpp", "default"):
            t = ABRTranscoder("/usr/bin/ffmpeg", preset, 0, "/tmp/cache")
            cmd = t._build_cmd("/in.mp4", "/out.ts", self.tier)
            idx = cmd.index("-bf")
            assert cmd[idx + 1] == "0", f"{preset}: {' '.join(cmd)}"

    def test_output_format_mpegts(self):
        cmd = self.transcoder._build_cmd("/in.mp4", "/out.ts", self.tier)
        assert "-f" in cmd
        f_idx = cmd.index("-f")
        assert cmd[f_idx + 1] == "mpegts"


import asyncio  # noqa: E402

from tests.ts_helpers import FFMPEG, first_pts, make_ts, needs_ffmpeg  # noqa: E402


@needs_ffmpeg
class TestShiftTimestamps:
    def _transcoder(self, tmp_path):
        return ABRTranscoder(
            ffmpeg_path=FFMPEG, hwaccel_preset="default", gpu=0,
            cache_dir=str(tmp_path / "cache"),
        )

    def test_video_pts_shifted_by_offset(self, tmp_path):
        src = make_ts(tmp_path / "src.ts")
        data = asyncio.run(self._transcoder(tmp_path).shift_timestamps(str(src), 12.5))
        out = tmp_path / "out.ts"
        out.write_bytes(data)
        assert first_pts(out) == pytest.approx(first_pts(src) + 12.5, abs=0.001)

    def test_audio_pts_shifted_by_same_offset(self, tmp_path):
        src = make_ts(tmp_path / "src.ts")
        data = asyncio.run(self._transcoder(tmp_path).shift_timestamps(str(src), 12.5))
        out = tmp_path / "out.ts"
        out.write_bytes(data)
        assert first_pts(out, "a:0") == pytest.approx(first_pts(src, "a:0") + 12.5, abs=0.001)

    def test_returns_none_when_source_missing(self, tmp_path):
        result = asyncio.run(
            self._transcoder(tmp_path).shift_timestamps(str(tmp_path / "missing.ts"), 1.0)
        )
        assert result is None


def _first_packet_has_discontinuity_indicator(data: bytes) -> dict[int, bool]:
    """Map PID -> whether its first TS packet carries the adaptation-field
    discontinuity_indicator (ISO 13818-1 2.4.3.5)."""
    seen: dict[int, bool] = {}
    for off in range(0, len(data) - 187, 188):
        pk = data[off:off + 188]
        if pk[0] != 0x47:
            continue
        pid = ((pk[1] & 0x1F) << 8) | pk[2]
        if pid in seen:
            continue
        afc = (pk[3] >> 4) & 3
        seen[pid] = bool(afc & 2) and pk[4] > 0 and bool(pk[5] & 0x80)
    return seen


@needs_ffmpeg
class TestShiftTimestampsContinuityCounters:
    """Each cached segment is muxed on its own, so its continuity counters
    restart at 0. Without an HLS discontinuity tag, demuxers must be told
    that at the TS level or they flag the boundary packet as corrupt."""

    def _shift(self, tmp_path, name, offset):
        src = make_ts(tmp_path / f"{name}.ts")
        t = ABRTranscoder(
            ffmpeg_path=FFMPEG, hwaccel_preset="default", gpu=0,
            cache_dir=str(tmp_path / "cache"),
        )
        return asyncio.run(t.shift_timestamps(str(src), offset))

    def test_first_packet_of_each_elementary_pid_marks_discontinuity(self, tmp_path):
        data = self._shift(tmp_path, "seg", 1.0)
        flags = _first_packet_has_discontinuity_indicator(data)
        elementary = {pid: v for pid, v in flags.items() if pid >= 0x100 and pid != 0x1FFF}
        assert elementary, "no elementary stream PIDs found"
        assert all(elementary.values()), f"indicator missing on PIDs: {[hex(p) for p, v in elementary.items() if not v]}"

    def test_concatenated_segments_have_no_corrupt_packets(self, tmp_path):
        import subprocess
        seg0 = self._shift(tmp_path, "a", 0.0)
        seg1 = self._shift(tmp_path, "b", 1.0)
        cat = tmp_path / "cat.ts"
        cat.write_bytes(seg0 + seg1)
        r = subprocess.run(
            [FFMPEG, "-hide_banner", "-loglevel", "warning", "-i", str(cat), "-c", "copy", "-f", "null", "-"],
            capture_output=True, text=True,
        )
        assert "corrupt" not in r.stderr.lower(), r.stderr


class TestSegmentLocks:
    """One transcode per segment, and no lock left behind once nobody needs it."""

    def _transcoder(self, tmp_path, monkeypatch, succeed=True):
        calls = []

        async def fake_transcode(recording_path, output_path, *args):
            calls.append(recording_path)
            await asyncio.sleep(0.01)
            if succeed:
                Path(output_path).write_bytes(b"ts")
            return succeed

        t = ABRTranscoder("ffmpeg", "preset-vaapi", "0", str(tmp_path / "cache"))
        monkeypatch.setattr(t, "_transcode", fake_transcode)
        return t, calls

    def _recording(self, tmp_path, name="00.00.mp4"):
        src = tmp_path / name
        src.write_bytes(b"mp4")
        return str(src)

    TIER = QualityTier("480p", 854, 480, "800k")

    @pytest.mark.parametrize("succeed", [True, False])
    def test_locks_are_dropped_after_use(self, tmp_path, monkeypatch, succeed):
        t, _ = self._transcoder(tmp_path, monkeypatch, succeed)

        async def run():
            for i in range(20):
                await t.get_or_transcode(self._recording(tmp_path, f"{i}.mp4"), self.TIER)

        asyncio.run(run())
        assert t._segment_locks == {}

    def test_concurrent_requests_share_one_transcode(self, tmp_path, monkeypatch):
        t, calls = self._transcoder(tmp_path, monkeypatch)
        src = self._recording(tmp_path)

        async def run():
            return await asyncio.gather(*(t.get_or_transcode(src, self.TIER) for _ in range(8)))

        results = asyncio.run(run())
        assert len(calls) == 1
        assert len(set(results)) == 1 and results[0] is not None
        assert t._segment_locks == {}

    def test_cancelled_waiter_leaves_no_lock(self, tmp_path, monkeypatch):
        t, calls = self._transcoder(tmp_path, monkeypatch)
        src = self._recording(tmp_path)

        async def run():
            first = asyncio.create_task(t.get_or_transcode(src, self.TIER))
            waiter = asyncio.create_task(t.get_or_transcode(src, self.TIER))
            await asyncio.sleep(0.002)
            waiter.cancel()
            await asyncio.gather(first, waiter, return_exceptions=True)

        asyncio.run(run())
        assert len(calls) == 1
        assert t._segment_locks == {}
