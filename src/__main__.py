from html import escape
import logging
import os
from pathlib import Path

from . import settings
from .client import (
    APIError,
    get_sign_reward,
    get_sign_reward_list,
    get_user_info,
    sign_in,
)
from .models import SignRewardItemGetType
from .utils import get_current_month


def _write_summary(results: list[tuple[str, str]]) -> None:
    for task, result in results:
        logging.info("%s — %s", task, result)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        try:
            with Path(summary_path).open("a", encoding="utf-8") as summary:
                summary.write("## 石之家每日任务\n\n")
                for task, result in results:
                    summary.write(f"- {escape(task)} — {escape(result)}\n")
        except OSError:
            logging.warning("无法写入 GitHub 任务摘要")


def _check_house() -> None:
    user_info = get_user_info()
    data = user_info.get("data")
    if not isinstance(data, dict):
        raise APIError("用户资料格式错误，无法检查房屋")
    characters = data.get("characterDetail") or []
    if not isinstance(characters, list):
        raise APIError("角色资料格式错误，无法检查房屋")
    for character in characters:
        if not isinstance(character, dict):
            raise APIError("角色资料格式错误，无法检查房屋")
        house_remain_day = character.get("house_remain_day")
        if house_remain_day:
            raise APIError(f"房屋拆除倒计时为 {house_remain_day} 天")


def main() -> int:
    results: list[tuple[str, str]] = []
    failed = False
    logging.info("开始签到")
    try:
        sign_in()
    except APIError as exc:
        logging.error("签到失败，%s", exc)
        _write_summary([("签到", f"失败，{exc}")])
        return 1
    results.append(("签到", "完成"))

    if settings.input_check_house_remain:
        try:
            _check_house()
        except APIError as exc:
            logging.error("房屋检查失败，%s", exc)
            results.append(("房屋检查", f"失败，{exc}"))
            failed = True
        else:
            results.append(("房屋检查", "完成"))

    if settings.input_get_sign_reward:
        month = get_current_month()
        try:
            rewards = get_sign_reward_list(month)
        except APIError as exc:
            logging.error("签到已完成，查询奖励失败，%s", exc)
            results.append(("签到奖励", f"查询失败，签到已完成，{exc}"))
            failed = True
        else:
            available = [
                reward
                for reward in rewards
                if reward.is_get == SignRewardItemGetType.AVAILABLE
            ]
            claimed = 0
            claim_errors: list[str] = []
            for reward in available:
                logging.info("开始领取签到奖励，ID %s", reward.id)
                try:
                    get_sign_reward(reward.id, month)
                except APIError as exc:
                    logging.error("奖励 %s 领取失败，%s", reward.id, exc)
                    claim_errors.append(f"奖励 {reward.id} 失败，{exc}")
                    failed = True
                else:
                    claimed += 1
            results.append(("签到奖励", f"领取 {claimed}/{len(available)} 项"))
            results.extend(("签到奖励", error) for error in claim_errors)

    _write_summary(results)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
