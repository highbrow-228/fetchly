# Third-party imports
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class MaterialsSettings(BaseSettings):
    # No env_file: the values come from the environment, which compose
    # fills from .env
    # Reading the file here would happen on import, in every test
    model_config = SettingsConfigDict(env_prefix="MATERIALS_")

    instagram_story_path: str = Field(
        default="/stories/",
        min_length=1,
        description="Start of the path of an Instagram story link",
    )
    slideshow_timeout_seconds: int = Field(
        default=120,
        gt=0,
        description=(
            "Longest one ffmpeg step of a slideshow may take, in seconds;"
            " past it the photos are sent as they are"
        ),
    )


materials_settings = MaterialsSettings()
