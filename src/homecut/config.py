"""Settings. Defaults match the machine this was built on; override in
`~/.homecut/config.yaml` (same structure as `Settings`) or with env vars:

    HOMECUT_HOME=/path/to/projects   where projects live
    HOMECUT_ENGINE=mock|real         mock: no language model and no speech model (tests, UI work)
    HOMECUT_PORT=8770
    HOMECUT_LLM_URL=http://127.0.0.1:8000/v1
    HOMECUT_LLM_MODEL=...            default: first model the server lists
    HOMECUT_MUSIC_URL=http://127.0.0.1:23765
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

CONFIG_PATH = Path("~/.homecut/config.yaml").expanduser()


class LLMSettings(BaseModel):
    base_url: str = "http://127.0.0.1:8000/v1"
    model: str | None = None  # None: use the first model listed by the server
    api_key: str = "local"
    temperature: float = 0.2
    max_tokens: int = 700
    request_timeout_s: float = 300.0
    # The app runs the model server itself (real engine only): it starts it when
    # the model is needed. False: you start and stop the server yourself.
    managed: bool = True
    # It also stops the server before work that needs its memory. None: on for Macs
    # with less than 60 GB. Nothing in the library needs that yet; renders will.
    release_for_renders: bool | None = None
    start_command: list[str] = Field(default_factory=lambda: [
        "mtplx", "serve", "--model", "Youssofal/Qwen4-35B-A3B-MTPLX-Optimized-Speed", "--port", "8000", "--yes",
    ])
    stop_command: list[str] = Field(default_factory=lambda: ["mtplx", "stop", "--port", "8000"])
    start_timeout_s: float = 240.0
    # Free memory the model needs to load. Below it the describe step refuses to
    # start the server instead of pushing the Mac into swap.
    need_gb: float = 27.0
    # Room a long conversation needs on top of that (the editor reads tens of
    # thousands of tokens; a description reads one picture).
    editor_room_gb: float = 4.0


class SpeechSettings(BaseModel):
    command: str = "whisper-cli"
    model: Path = Path("~/.cache/whisper-cpp/ggml-large-v3-turbo.bin")


class MusicSettings(BaseModel):
    """ACE Music V1 Flash, through its own local service."""

    base_url: str = "http://127.0.0.1:23765"
    # `acemusic` is looked up on PATH and where its installers put it (music.KNOWN_BINARIES).
    start_command: list[str] = Field(default_factory=lambda: ["acemusic", "service", "start"])
    # False: a service that the app started is shut down after each piece, so its
    # memory comes back. A service that was already running is never touched.
    keep_loaded: bool = False
    # Free memory the music model needs. Below it no music is started.
    need_gb: float = 6.0


class Settings(BaseModel):
    home: Path = Path("~/Movies/Homecut")
    engine: Literal["real", "mock"] = "real"
    host: str = "127.0.0.1"
    port: int = 8770
    llm: LLMSettings = Field(default_factory=LLMSettings)
    speech: SpeechSettings = Field(default_factory=SpeechSettings)
    music: MusicSettings = Field(default_factory=MusicSettings)

    @property
    def projects_dir(self) -> Path:
        return self.home.expanduser()


def load_settings() -> Settings:
    data: dict = {}
    if CONFIG_PATH.exists():
        data = yaml.safe_load(CONFIG_PATH.read_text()) or {}
    settings = Settings.model_validate(data)
    env = os.environ
    if env.get("HOMECUT_HOME"):
        settings.home = Path(env["HOMECUT_HOME"])
    if env.get("HOMECUT_ENGINE"):
        settings.engine = env["HOMECUT_ENGINE"]  # type: ignore[assignment]
    if env.get("HOMECUT_PORT"):
        settings.port = int(env["HOMECUT_PORT"])
    if env.get("HOMECUT_LLM_URL"):
        settings.llm.base_url = env["HOMECUT_LLM_URL"]
    if env.get("HOMECUT_LLM_MODEL"):
        settings.llm.model = env["HOMECUT_LLM_MODEL"]
    if env.get("HOMECUT_MUSIC_URL"):
        settings.music.base_url = env["HOMECUT_MUSIC_URL"]
    settings.speech.model = settings.speech.model.expanduser()
    return Settings.model_validate(settings.model_dump())


@lru_cache
def get_settings() -> Settings:
    return load_settings()
