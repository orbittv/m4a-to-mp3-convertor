from dataclasses import dataclass, field
from enum import Enum
import os
import uuid
from typing import Optional

APP_NAME = "AudioConverter"
APP_VERSION = "0.3"

AUDIO_EXTENSIONS = {
    ".m4a", ".aac", ".mp3", ".flac", ".wav", ".ogg", ".oga",
    ".wma", ".opus", ".aiff", ".aif", ".ape", ".mp2", ".ac3",
    ".wv", ".mka", ".ra", ".amr",
}


class FileStatus(Enum):
    READY = "Ready"
    QUEUED = "Queued"
    CONVERTING = "Progress"
    DONE = "Done"
    SKIPPED = "Skipped"
    CANCELLED = "Cancelled"
    ERROR = "Error"


@dataclass(frozen=True)
class FormatSpec:
    key: str
    ffmpeg_format: str
    codec_flags: tuple[str, ...]
    ext: str
    is_lossless: bool
    min_bitrate: int = 0
    max_bitrate: int = 0
    default_bitrate: int = 192
    allowed_sample_rates: Optional[tuple[int, ...]] = None
    min_sample_rate: int = 8000
    max_sample_rate: int = 192000
    supports_cover_art: bool = False


MP3_SAMPLE_RATES = (8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000)

OUTPUT_FORMATS: dict[str, FormatSpec] = {
    "mp3": FormatSpec(
        key="mp3",
        ffmpeg_format="mp3",
        codec_flags=("-c:a", "libmp3lame"),
        ext=".mp3",
        is_lossless=False,
        min_bitrate=32,
        max_bitrate=320,
        default_bitrate=192,
        allowed_sample_rates=MP3_SAMPLE_RATES,
        max_sample_rate=48000,
        supports_cover_art=True,
    ),
    "flac": FormatSpec(
        key="flac",
        ffmpeg_format="flac",
        codec_flags=("-c:a", "flac"),
        ext=".flac",
        is_lossless=True,
        supports_cover_art=True,
    ),
    "ogg": FormatSpec(
        key="ogg",
        ffmpeg_format="ogg",
        codec_flags=("-c:a", "libvorbis"),
        ext=".ogg",
        is_lossless=False,
        min_bitrate=48,
        max_bitrate=320,
        default_bitrate=192,
        max_sample_rate=48000,
        supports_cover_art=False,
    ),
    "wav": FormatSpec(
        key="wav",
        ffmpeg_format="wav",
        codec_flags=("-c:a", "pcm_s16le"),
        ext=".wav",
        is_lossless=True,
        supports_cover_art=False,
    ),
}


@dataclass
class AudioItem:
    src_path: str
    rel_path: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    size_bytes: int = 0
    selected: bool = True
    bitrate_kbps: Optional[int] = None
    sample_rate_hz: Optional[int] = None
    duration_sec: Optional[float] = None
    channels: Optional[int] = None
    has_cover_art: bool = False
    probed: bool = False
    status: FileStatus = FileStatus.READY
    progress: float = 0.0
    out_path: str = ""
    out_size_bytes: Optional[int] = None
    error_message: str = ""

    @property
    def filename(self) -> str:
        return os.path.basename(self.src_path)

    @property
    def src_format(self) -> str:
        return os.path.splitext(self.filename)[1].lstrip(".").upper() or "?"

    @property
    def bitrate_label(self) -> str:
        if not self.probed:
            return "..."
        return f"{self.bitrate_kbps} kbps" if self.bitrate_kbps else "?"

    @property
    def samplerate_label(self) -> str:
        if not self.probed:
            return "..."
        return f"{self.sample_rate_hz} Hz" if self.sample_rate_hz else "?"

    @property
    def duration_label(self) -> str:
        if not self.probed:
            return "..."
        if self.duration_sec is None or self.duration_sec < 0:
            return "?"
        total = int(round(self.duration_sec))
        hrs, rem = divmod(total, 3600)
        mins, secs = divmod(rem, 60)
        if hrs:
            return f"{hrs}:{mins:02d}:{secs:02d}"
        return f"{mins:02d}:{secs:02d}"

    @property
    def size_label(self) -> str:
        return format_bytes(self.size_bytes)


@dataclass
class ConversionSettings:
    target_format: str = "mp3"
    bitrate_mode: str = "auto"
    sample_rate_mode: str = "auto"
    keep_metadata: bool = True
    keep_cover_art: bool = True
    include_subfolders: bool = False
    conflict_policy: str = "rename"  # overwrite | skip | rename
    normalize_loudness: bool = False
    force_mono: bool = False
    max_workers: int = 0  # 0 = auto


@dataclass(frozen=True)
class ResolvedParams:
    spec: FormatSpec
    bitrate_flag: Optional[tuple[str, str]]
    sample_rate_hz: int
    to_fmt_label: str
    to_br_label: str
    to_sr_label: str


def format_bytes(num_bytes: Optional[int]) -> str:
    if num_bytes is None or num_bytes < 0:
        return "?"
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024.0 or unit == "GB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024.0
    return f"{size:.1f} GB"


def resolve_output_params(
    settings_or_fmt,
    bitrate_kbps: Optional[int] = None,
    sample_rate_hz: Optional[int] = None,
) -> ResolvedParams:
    """Single source of truth for computing safe target codec parameters."""
    if isinstance(settings_or_fmt, ConversionSettings):
        fmt_key = settings_or_fmt.target_format
        br_mode = settings_or_fmt.bitrate_mode
        sr_mode = settings_or_fmt.sample_rate_mode
    else:
        fmt_key = str(settings_or_fmt)
        br_mode = "auto"
        sr_mode = "auto"

    spec = OUTPUT_FORMATS.get(fmt_key, OUTPUT_FORMATS["mp3"])

    # Determine target sample rate
    raw_sr: Optional[int] = None
    if sr_mode and sr_mode != "auto":
        try:
            raw_sr = int(sr_mode)
        except ValueError:
            raw_sr = None
    if raw_sr is None:
        raw_sr = sample_rate_hz

    if not raw_sr or raw_sr <= 0:
        target_sr = 44100
    elif spec.allowed_sample_rates:
        clamped = max(spec.allowed_sample_rates[0], min(raw_sr, spec.allowed_sample_rates[-1]))
        target_sr = min(spec.allowed_sample_rates, key=lambda r: abs(r - clamped))
    else:
        target_sr = max(spec.min_sample_rate, min(raw_sr, spec.max_sample_rate))

    # Determine target bitrate
    bitrate_flag: Optional[tuple[str, str]] = None
    if spec.is_lossless:
        to_br_label = "lossless"
    elif br_mode == "vbr0" and spec.key == "mp3":
        bitrate_flag = ("-q:a", "0")
        to_br_label = "VBR V0"
    else:
        raw_br: Optional[int] = None
        if br_mode and br_mode != "auto":
            try:
                raw_br = int(br_mode.lower().rstrip("k"))
            except ValueError:
                raw_br = None
        if raw_br is None:
            raw_br = bitrate_kbps
        if not raw_br or raw_br <= 0:
            target_br = spec.default_bitrate
        else:
            target_br = max(spec.min_bitrate, min(raw_br, spec.max_bitrate))
        bitrate_flag = ("-b:a", f"{target_br}k")
        to_br_label = f"{target_br}k"

    return ResolvedParams(
        spec=spec,
        bitrate_flag=bitrate_flag,
        sample_rate_hz=target_sr,
        to_fmt_label=spec.key.upper(),
        to_br_label=to_br_label,
        to_sr_label=f"{target_sr} Hz",
    )


def make_safe_output_path(
    src_path: str,
    output_dir: str,
    ext: str,
    used_paths: set[str],
    rel_subdir: str = "",
    conflict_policy: str = "rename",
) -> tuple[str, bool]:
    """
    Compute output path honoring conflict_policy ('overwrite' | 'skip' | 'rename').
    Returns (target_path, should_skip). Never returns src_path itself.
    """
    target_dir = os.path.join(output_dir, rel_subdir) if rel_subdir else output_dir
    stem = os.path.splitext(os.path.basename(src_path))[0]
    src_norm = os.path.normcase(os.path.abspath(src_path))

    base_candidate = os.path.join(target_dir, stem + ext)
    base_norm = os.path.normcase(os.path.abspath(base_candidate))

    if conflict_policy == "skip" and base_norm != src_norm and os.path.isfile(base_candidate):
        used_paths.add(base_norm)
        return base_candidate, True

    if conflict_policy == "overwrite" and base_norm != src_norm and base_norm not in used_paths:
        used_paths.add(base_norm)
        return base_candidate, False

    if base_norm != src_norm and base_norm not in used_paths and (
        conflict_policy != "rename" or not os.path.isfile(base_candidate)
    ):
        used_paths.add(base_norm)
        return base_candidate, False

    # Disambiguate collisions or self-overwrite
    counter = 1
    while True:
        candidate = os.path.join(target_dir, f"{stem}_{counter}{ext}")
        cand_norm = os.path.normcase(os.path.abspath(candidate))
        exists_conflict = (conflict_policy == "rename" and os.path.isfile(candidate))
        if cand_norm != src_norm and cand_norm not in used_paths and not exists_conflict:
            used_paths.add(cand_norm)
            return candidate, False
        counter += 1
