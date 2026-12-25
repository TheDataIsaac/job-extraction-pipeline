"""A small web API: send a posting, get structured data back."""

from functools import lru_cache
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException
from openai import OpenAIError
from pydantic import BaseModel, Field, ValidationError
from tenacity import RetryError

from job_extraction.extract import EmptyReply, Extractor, Settings
from job_extraction.schema import JobExtraction
from job_extraction.verify import check

app = FastAPI(title="Job extraction API")


@lru_cache(maxsize=1)
def get_extractor() -> Extractor:
    """Build the Extractor on first request so importing this module needs no API key."""
    return Extractor(Settings())


class PostingIn(BaseModel):
    title: str = ""
    description: str = Field(min_length=20, max_length=10_000)


class ExtractionOut(BaseModel):
    data: JobExtraction
    problems: list[str]  # empty when every quote and number was found in the posting


@app.post("/extract", response_model=ExtractionOut)
async def extract(
    posting: PostingIn,
    extractor: Annotated[Extractor, Depends(get_extractor)],
) -> ExtractionOut:
    try:
        data, _ = await extractor.extract(posting.title, posting.description)
    except EmptyReply as exc:
        raise HTTPException(status_code=502, detail="The model gave no usable answer.") from exc
    except (OpenAIError, RetryError, ValidationError) as exc:
        raise HTTPException(
            status_code=502, detail="The upstream extraction service failed."
        ) from exc
    return ExtractionOut(data=data, problems=check(data, posting.title + " " + posting.description))
