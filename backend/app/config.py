import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import SplitResult, urlsplit

from dotenv import dotenv_values

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
DEFAULT_MODEL_CACHE = Path.home() / ".cache" / "voiceattend" / "model"
DEFAULT_STT_CACHE = Path.home() / ".cache" / "voiceattend" / "whisper-small"


def parse_url(name: str, value: str, schemes: tuple[str, ...]) -> SplitResult:
    message = f"{name} harus berisi URL {', '.join(schemes)} yang valid."
    if any(character.isspace() or ord(character) < 32 or character == "\\" for character in value):
        raise ValueError(message)
    try:
        parsed = urlsplit(value)
        hostname, port = parsed.hostname, parsed.port
    except ValueError:
        raise ValueError(message) from None
    if parsed.scheme not in schemes or not hostname or port == 0 or parsed.netloc.endswith(":"):
        raise ValueError(message)
    return parsed


def parse_origin(name: str, value: str, schemes: tuple[str, ...]) -> str:
    parsed = parse_url(name, value, schemes)
    if parsed.username is not None or parsed.path or "?" in value or "#" in value:
        raise ValueError(f"{name} harus berupa origin tanpa kredensial, path, query, atau fragmen.")

    hostname = parsed.hostname
    assert hostname is not None  # Validated by parse_url.
    try:
        host = f"[{hostname}]" if ":" in hostname else hostname.encode("idna").decode("ascii")
    except UnicodeError:
        raise ValueError(f"{name} harus berisi hostname yang valid.") from None
    if "%" in host or "*" in host:
        raise ValueError(f"{name} harus berisi hostname yang valid.")
    default_port = 443 if parsed.scheme == "https" else 80
    port = f":{parsed.port}" if parsed.port not in (None, default_port) else ""
    return f"{parsed.scheme}://{host}{port}"


@dataclass(frozen=True)
class Settings:
    frontend_origins: tuple[str, ...]
    database_url: str | None = field(repr=False)
    supabase_url: str | None = field(repr=False)
    supabase_storage_key: str | None = field(repr=False)
    admin_code: str | None = field(repr=False)
    model_device: str | None = None
    model_cache_dir: Path = DEFAULT_MODEL_CACHE
    stt_device: str | None = None
    stt_cache_dir: Path = DEFAULT_STT_CACHE
    challenge_key: bytes | None = field(default=None, repr=False)

    @classmethod
    def load(cls) -> "Settings":
        values = {**dotenv_values(ENV_FILE, interpolate=False), **os.environ}
        origin_list = values.get("FRONTEND_ORIGINS") or ""
        frontend_origins = tuple(
            dict.fromkeys(
                parse_origin("FRONTEND_ORIGINS", origin.strip(), ("http", "https"))
                for origin in origin_list.split(",")
                if origin.strip()
            )
        )

        database_url = values.get("DATABASE_URL") or None
        if database_url:
            database = parse_url("DATABASE_URL", database_url, ("postgresql", "postgres"))
            if database.path in ("", "/") or "#" in database_url:
                raise ValueError("DATABASE_URL harus mencantumkan nama database tanpa fragmen.")

        supabase_url = values.get("SUPABASE_URL") or None
        if supabase_url:
            supabase_url = parse_origin("SUPABASE_URL", supabase_url.removesuffix("/"), ("https",))

        storage_key = values.get("SUPABASE_STORAGE_KEY") or None
        if storage_key and (
            not storage_key.startswith("sb_secret_")
            or len(storage_key) == len("sb_secret_")
            or any(not 33 <= ord(character) <= 126 for character in storage_key)
        ):
            raise ValueError("SUPABASE_STORAGE_KEY harus berupa Secret key Supabase.")

        admin_code = values.get("ADMIN_CODE") or None
        if admin_code and any(0xD800 <= ord(character) <= 0xDFFF for character in admin_code):
            raise ValueError("ADMIN_CODE harus berupa teks UTF-8 yang valid.")
        if admin_code and (not admin_code.strip() or len(admin_code) > 128):
            raise ValueError("ADMIN_CODE harus berisi 1–128 karakter dan tidak boleh kosong.")

        device = values.get("MODEL_DEVICE") or None
        if device is not None and not re.fullmatch(r"cpu|cuda(?::[0-9]+)?", device):
            raise ValueError("MODEL_DEVICE harus cpu, cuda, atau cuda:N.")
        cache_dir = values.get("MODEL_CACHE_DIR")
        stt_device = values.get("STT_DEVICE") or None
        if stt_device is not None and not re.fullmatch(r"cpu|cuda(?::[0-9]+)?", stt_device):
            raise ValueError("STT_DEVICE harus cpu, cuda, atau cuda:N.")
        stt_cache = values.get("STT_CACHE_DIR")
        challenge_key = values.get("SPOKEN_CHALLENGE_KEY") or None
        if challenge_key is not None and not re.fullmatch(r"[0-9a-fA-F]{64}", challenge_key):
            raise ValueError("SPOKEN_CHALLENGE_KEY harus berupa 64 digit heksadesimal.")
        return cls(
            frontend_origins, database_url, supabase_url, storage_key, admin_code, device,
            Path(cache_dir).expanduser() if cache_dir else DEFAULT_MODEL_CACHE,
            stt_device, Path(stt_cache).expanduser() if stt_cache else DEFAULT_STT_CACHE,
            bytes.fromhex(challenge_key) if challenge_key else None,
        )
