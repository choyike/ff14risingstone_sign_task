# FF14 石之家签到脚本

## 使用方法

Fork 本仓库，在 GitHub Actions 页面启用工作流，然后配置下面的两个 Secret。
仓库自带的 `Daily Tasks` 会直接运行当前 fork 的代码，使用 Python 3.12 和
`uv.lock` 中的运行依赖，不依赖上游作者发布的 Docker 镜像。

- 每天上海时间（UTC+8）08:30 执行，14:30 再次执行以补做未完成的任务。
- 修改源码、依赖或每日工作流并推送到 `master` 后会自动执行。
- 可以在 Actions > Daily Tasks > Run workflow 手动执行。
- 同一分支的每日任务串行执行。GitHub 定时任务可能延迟，不保证准点启动。
- 签到和领奖分别显示在运行摘要中，失败时直接显示具体原因，任一启用任务最终失败会保留失败状态。

- 在 Settings > Secrets and variables > Actions，添加如下 Secret

1. `COOKIE`

值为 `Cookie` 头中以等号 `=` 分割的 `ff14risingstones` 键值对，其中右值为 urlencode 后的结果。

例：

```bash
ff14risingstones=s%3A1111.2222222%2F33333
```

2. `USER_AGENT`

> [!NOTE]
> 由于石之家 API 新增的检测机制，需要设置与登录（获取 Cookie）时相同的 User-Agent 头，详情参考 [#17](https://github.com/StarHeartHunt/ff14risingstone_sign_task/issues/17)

值为登录时向石之家 API 所发送的 `User-Agent` 头。

例：

```bash
Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36
```

## 配置项

### 必填配置项

- `cookie`：石之家 API cookie 中的 `ff14risingstones` 键值对
- `user_agent`：请求 API 时使用的用户代理

### 可选配置项

使用 Docker Action 时，可选配置项可从 `with` 传入。直接运行 Python 时，
将配置名加上 `INPUT_` 前缀并转为大写，例如 `INPUT_GET_SIGN_REWARD=false`。

- `base_url`：API 的入口域名。默认值：`https://apiff14risingstones.web.sdo.com`
- `comment_content`：完成评论任务时的评论内容。默认值：`<p><span class="at-emo">[emo6]</span>&nbsp;</p>`
- `like_post_id`：完成点赞任务时要点赞的根帖子 id。默认值：`8`
- `comment_post_id`：完成评论任务时要评论的根帖子 id。默认值：`8`
- `check_house_remain`：是否检查角色房屋拆除倒计时。默认值：`false`
- `get_sign_reward`：是否使用脚本领取当月签到奖励。默认值：`true`


- `request_attempts`：临时错误的最大请求次数，默认 `4`，范围 `1` 至 `6`。
- `request_timeout`：单次请求的读取超时秒数，默认 `30`，连接超时固定为 `10` 秒。
- `retry_delay`：重试的初始等待秒数，默认 `5`，后续指数增加并添加少量随机延迟。

连接错误、超时、HTTP 408/429/500/502/503/504/522/524 和非 JSON 响应会有限重试。
HTTP 522/524 按临时 HTTP 故障进行有限重试，不会仅凭状态码判断已签到。
签到和指定奖励的领取允许重试。评论、点赞等其他写操作不自动重试。
认证失效和其他业务错误会直接报错。Cookie 到期后仍需在 GitHub Secrets 中更新，
`USER_AGENT` 应与获取该 Cookie 时的请求一致。日志只提取业务错误码、脱敏后的错误消息和少量诊断响应头，不会输出完整请求头、响应正文或配置。
签到仍只接受正常 HTTP 响应中的业务码 `10000` 或 `10001`，不会把 HTTP 522 当作成功放行。

## 本地验证

不需要真实 Cookie，测试会模拟接口响应，不访问签到接口。

```bash
uv sync --frozen --dev
uv run --no-sync python -m unittest discover -s tests -v
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
```

## Docker 镜像

`Docker Image` 工作流向当前仓库对应的 GHCR 地址发布镜像，支持手动触发。
每日任务独立运行，镜像发布状态不会阻止定时签到。

## 许可证

本仓库使用 MIT 许可证
