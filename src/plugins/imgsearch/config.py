from pydantic import BaseModel, Field


class Config(BaseModel):
    """Reverse image search plugin configuration."""

    proxy: str | None = None
    imgsearch_timeout: float = Field(default=30.0, gt=0)
    imgsearch_max_file_size: int = Field(default=8 * 1024 * 1024, gt=0)
    imgsearch_result_limit: int = Field(default=5, ge=1, le=10)
    imgsearch_similarity_threshold: float = Field(default=0.0, ge=0, le=100)
    imgsearch_saucenao_api_key: str = ""
    # Soutubot: 1.2 keeps recall, 1.4 is the stricter mode the site offers.
    imgsearch_soutubot_factor: float = Field(default=1.2, gt=0)
    # Candidate count requested upstream before local ranking and truncation.
    imgsearch_soutubot_top_k: int = Field(default=25, ge=1, le=100)
    # Soutubot has its own score floor; the main result tier starts at 28.
    imgsearch_soutubot_min_score: float = Field(default=28.0, ge=0, le=100)
