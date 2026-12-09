from ..config import Settings
from .base import ChatModel, Embedder
from .fake import FakeChat, FakeEmbedder
from .openai_compat import OpenAICompatChat, OpenAICompatClient, OpenAICompatEmbedder


def build_models(settings: Settings) -> tuple[ChatModel, Embedder, OpenAICompatClient | None]:
    client: OpenAICompatClient | None = None

    def get_client() -> OpenAICompatClient:
        nonlocal client
        if client is None:
            client = OpenAICompatClient(settings.llm_base_url, settings.llm_api_key, settings.llm_timeout_s)
        return client

    chat: ChatModel = (
        FakeChat() if settings.llm_provider == "fake" else OpenAICompatChat(get_client(), settings.llm_model)
    )
    embedder: Embedder = (
        FakeEmbedder(settings.embedding_dim)
        if settings.embedding_provider == "fake"
        else OpenAICompatEmbedder(
            get_client(), settings.embedding_model, settings.embedding_dim, settings.embedding_batch_size
        )
    )
    return chat, embedder, client


def cost_usd(settings: Settings, prompt_tokens: int, completion_tokens: int) -> float:
    return (
        prompt_tokens * settings.llm_input_price_per_m + completion_tokens * settings.llm_output_price_per_m
    ) / 1_000_000
