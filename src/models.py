from enum import IntEnum
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

StrippedStr = Annotated[
    str,
    BeforeValidator(lambda x: str.strip(str(x))),
]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", hide_input_in_errors=True
    )

    input_base_url: str = "https://apiff14risingstones.web.sdo.com"
    input_cookie: StrippedStr = Field(default=..., min_length=1, repr=False)
    input_user_agent: StrippedStr = Field(default=..., min_length=1, repr=False)
    input_comment_content: str = '<p><span class="at-emo">[emo6]</span>&nbsp;</p>'
    input_like_post_id: int = 8
    input_comment_post_id: int = 8
    input_check_house_remain: bool = False
    input_get_sign_reward: bool = True
    input_request_attempts: int = Field(default=4, ge=1, le=6)
    input_request_timeout: float = Field(default=30, gt=0, le=120)
    input_retry_delay: float = Field(default=5, ge=0, le=60)


class SealType(IntEnum):
    SIGN = 1
    LIKE = 2
    COMMENT = 3


class SignRewardItem(BaseModel):
    id: int
    begin_date: str | None = None
    end_date: str | None = None
    rule: int | None = None
    item_name: str | None = None
    item_pic: str | None = None
    num: int | None = None
    item_desc: str | None = None
    is_get: int


class SignRewardItemGetType(IntEnum):
    UNMET = -1
    AVAILABLE = 0
    GOTTEN = 1


class SignRewardListResponse(BaseModel):
    code: int
    msg: str
    data: list[SignRewardItem]
