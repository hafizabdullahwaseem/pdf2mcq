import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _load_sample_module():
    spec = importlib.util.spec_from_file_location("make_sample", ROOT / "examples" / "make_sample.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def sample_pdf(tmp_path_factory):
    return _load_sample_module().build(tmp_path_factory.mktemp("pdf") / "sample.pdf")


@pytest.fixture()
def pages(sample_pdf):
    from pdf2mcq.extract import extract_pages

    return extract_pages(sample_pdf)


class FakeClient:
    """Mimics anthropic.Anthropic().messages.create for tests."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        text = self.replies.pop(0)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)])


@pytest.fixture()
def fake_client():
    return FakeClient


@pytest.fixture(scope="session")
def sample_module():
    return _load_sample_module()
