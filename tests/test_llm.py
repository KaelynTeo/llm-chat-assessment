import pytest

from app.llm import AnthropicProvider, FakeLLM, OllamaProvider, _split_system, get_provider


class TestFakeLLM:
    async def test_yields_default_tokens_in_order(self):
        tokens = [t async for t in FakeLLM().stream_completion([])]
        assert tokens == list(FakeLLM.DEFAULT_TOKENS)

    async def test_yields_custom_tokens_in_order(self):
        fake = FakeLLM(tokens=["one", "two", "three"])
        tokens = [t async for t in fake.stream_completion([])]
        assert tokens == ["one", "two", "three"]

    async def test_yields_nothing_when_configured_empty(self):
        fake = FakeLLM(tokens=[])
        tokens = [t async for t in fake.stream_completion([{"role": "user", "content": "hi"}])]
        assert tokens == []

    async def test_ignores_messages_argument(self):
        """FakeLLM's output is independent of input — the whole point of the fake."""
        fake = FakeLLM(tokens=["a", "b"])
        first = [t async for t in fake.stream_completion([{"role": "user", "content": "x"}])]
        second = [t async for t in fake.stream_completion([{"role": "user", "content": "y"}])]
        assert first == second == ["a", "b"]


class TestGetProvider:
    def test_defaults_to_ollama(self, monkeypatch):
        monkeypatch.delenv("LLM_PROVIDER", raising=False)
        assert isinstance(get_provider(), OllamaProvider)

    def test_selects_ollama(self, monkeypatch):
        monkeypatch.setenv("LLM_PROVIDER", "ollama")
        assert isinstance(get_provider(), OllamaProvider)

    def test_selects_anthropic(self, monkeypatch):
        monkeypatch.setenv("LLM_PROVIDER", "anthropic")
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
        assert isinstance(get_provider(), AnthropicProvider)

    def test_is_case_insensitive(self, monkeypatch):
        monkeypatch.setenv("LLM_PROVIDER", "Anthropic")
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
        assert isinstance(get_provider(), AnthropicProvider)

    def test_unknown_provider_raises(self, monkeypatch):
        monkeypatch.setenv("LLM_PROVIDER", "gpt5")
        with pytest.raises(ValueError, match="Unknown LLM_PROVIDER"):
            get_provider()


class TestSplitSystem:
    def test_returns_none_when_no_system(self):
        system, chat = _split_system([
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
        ])
        assert system is None
        assert chat == [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
        ]

    def test_extracts_single_system_prompt(self):
        system, chat = _split_system([
            {"role": "system", "content": "Be terse."},
            {"role": "user", "content": "hi"},
        ])
        assert system == "Be terse."
        assert chat == [{"role": "user", "content": "hi"}]

    def test_concatenates_multiple_system_prompts(self):
        system, chat = _split_system([
            {"role": "system", "content": "Be terse."},
            {"role": "system", "content": "Reply in English."},
            {"role": "user", "content": "hi"},
        ])
        assert system == "Be terse.\n\nReply in English."
        assert chat == [{"role": "user", "content": "hi"}]


class TestOllamaProviderConfig:
    def test_reads_defaults_from_env(self, monkeypatch):
        monkeypatch.delenv("OLLAMA_MODEL", raising=False)
        monkeypatch.delenv("OLLAMA_HOST", raising=False)
        provider = OllamaProvider()
        assert provider._model == "llama3"
        assert provider._host == "http://localhost:11434"

    def test_env_overrides_defaults(self, monkeypatch):
        monkeypatch.setenv("OLLAMA_MODEL", "qwen2.5")
        monkeypatch.setenv("OLLAMA_HOST", "http://ollama.local:12345/")
        provider = OllamaProvider()
        assert provider._model == "qwen2.5"
        assert provider._host == "http://ollama.local:12345"  # trailing slash stripped
