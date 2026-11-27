import json
import os
from dataclasses import asdict, dataclass

from core.ffmpeg_manager import get_data_dir


@dataclass
class AppConfig:
    source_dir: str = ""
    output_dir: str = ""
    target_format: str = "mp3"
    bitrate_mode: str = "auto"
    sample_rate_mode: str = "auto"
    keep_metadata: bool = True
    keep_cover_art: bool = True
    include_subfolders: bool = False
    conflict_policy: str = "rename"
    normalize_loudness: bool = False
    force_mono: bool = False
    max_workers: int = 0
    window_geometry: str = ""


def get_config_path() -> str:
    return os.path.join(get_data_dir(), "config.json")


def load_config(path: str | None = None) -> AppConfig:
    cfg_path = path or get_config_path()
    if not os.path.isfile(cfg_path):
        return AppConfig()
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            return AppConfig()
        valid = {k: v for k, v in raw.items() if k in AppConfig.__dataclass_fields__}
        return AppConfig(**valid)
    except Exception:
        return AppConfig()


def save_config(cfg: AppConfig, path: str | None = None) -> None:
    cfg_path = path or get_config_path()
    os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
    tmp = cfg_path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(asdict(cfg), f, indent=2, ensure_ascii=False)
        os.replace(tmp, cfg_path)
    except OSError:
        if os.path.isfile(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
