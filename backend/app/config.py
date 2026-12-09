from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    environment: str = Field("development", alias="ENVIRONMENT")
    database_url: str = Field(..., alias="DATABASE_URL")
    jwt_secret: str = Field(..., alias="JWT_SECRET", min_length=16)

    # Any OpenAI-compatible endpoint (Gemini, OpenAI, Groq, Ollama, ...), or "fake" for tests.
    llm_provider: str = Field("openai_compat", alias="LLM_PROVIDER")
    llm_base_url: str = Field("https://generativelanguage.googleapis.com/v1beta/openai", alias="LLM_BASE_URL")
    llm_api_key: str = Field("", alias="LLM_API_KEY")
    llm_model: str = Field("gemini-3.5-flash-lite", alias="LLM_MODEL")
    llm_temperature: float = Field(0.1, alias="LLM_TEMPERATURE")
    llm_max_output_tokens: int = Field(1024, alias="LLM_MAX_OUTPUT_TOKENS")
    llm_timeout_s: float = Field(60.0, alias="LLM_TIMEOUT_S")
    # USD per 1M tokens, used to estimate cost per question. Check your provider's price list.
    llm_input_price_per_m: float = Field(0.30, alias="LLM_INPUT_PRICE_PER_M")
    llm_output_price_per_m: float = Field(2.50, alias="LLM_OUTPUT_PRICE_PER_M")

    embedding_provider: str = Field("openai_compat", alias="EMBEDDING_PROVIDER")
    embedding_model: str = Field("gemini-embedding-001", alias="EMBEDDING_MODEL")
    # Fixed at migration time; changing it requires re-embedding every chunk.
    embedding_dim: int = Field(768, alias="EMBEDDING_DIM")
    embedding_batch_size: int = Field(64, alias="EMBEDDING_BATCH_SIZE")

    # Retrieval
    chunk_target_tokens: int = Field(350, alias="CHUNK_TARGET_TOKENS")
    chunk_overlap_tokens: int = Field(50, alias="CHUNK_OVERLAP_TOKENS")
    retrieval_candidates: int = Field(20, alias="RETRIEVAL_CANDIDATES")
    retrieval_top_k: int = Field(6, alias="RETRIEVAL_TOP_K")
    retrieval_mode: str = Field("hybrid", alias="RETRIEVAL_MODE")  # hybrid | vector | keyword

    # Limits (protect the API budget of a public demo)
    max_upload_mb: int = Field(10, alias="MAX_UPLOAD_MB")
    max_documents_per_user: int = Field(25, alias="MAX_DOCUMENTS_PER_USER")
    daily_questions_per_user: int = Field(50, alias="DAILY_QUESTIONS_PER_USER")
    daily_questions_global: int = Field(500, alias="DAILY_QUESTIONS_GLOBAL")
    answer_cache_ttl_hours: int = Field(24, alias="ANSWER_CACHE_TTL_HOURS")

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
