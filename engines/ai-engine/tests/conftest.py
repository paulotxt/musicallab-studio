from __future__ import annotations

import secrets
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from musicallab_engine.api import create_app
from musicallab_engine.config import Settings

BASE_URL = "http://127.0.0.1"


@pytest.fixture()
def token() -> str:
    return secrets.token_urlsafe(32)


@pytest.fixture()
def settings(tmp_path: Path, token: str) -> Settings:
    return Settings(session_token=token, data_dir=tmp_path / "data")


@pytest.fixture()
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture()
def client(app: FastAPI, token: str) -> Iterator[TestClient]:
    with TestClient(app, base_url=BASE_URL, headers={"Authorization": f"Bearer {token}"}) as c:
        yield c
