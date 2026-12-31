# 部署

一台 Linux 服务器（2 核 4G 以上，x86-64），开放 22、80、443 端口。镜像在自己的电脑上构建后通过 SSH 上传，服务器不需要访问 Docker Hub、PyPI 或 npm，但需要能访问模型接口和 Let's Encrypt。

## 1. 安装 Docker

在服务器上安装 Docker Engine 和 compose 插件。国内服务器可以用云厂商的镜像源，例如阿里云的 [docker-ce 镜像](https://developer.aliyun.com/mirror/docker-ce)。登录用户要能直接运行 `docker`。

## 2. 首次上传

在自己的电脑上，仓库根目录：

```sh
deploy/push.sh user@服务器IP --base
```

第一次会停在“创建 .env”。到服务器上填写：

```sh
cd ~/atoms-demo && cp .env.example .env && chmod 600 .env && nano .env
```

必填：`LLM_API_KEY`、`POSTGRES_PASSWORD`、`IP_SALT`，保持 `SITE_MODE=http`。再运行一次 `deploy/push.sh user@服务器IP`，然后打开 `http://服务器IP`。

`POSTGRES_PASSWORD` 只在第一次启动时写入数据库，之后修改不会生效。

## 3. 开启 HTTPS

在服务器的 `.env` 里：

```sh
SITE_MODE=https
SITE_IP=服务器公网IP
COOKIE_SECURE=true
# 先用测试环境试通，避免触发正式环境的频率限制；成功后删掉这一行
ACME_CA=https://acme-staging-v02.api.letsencrypt.org/directory
```

```sh
docker compose -f compose.prod.yaml up -d
docker compose -f compose.prod.yaml logs -f caddy   # 等到 certificate obtained successfully
```

删掉 `ACME_CA` 后再执行一次 `up -d`，就会换成浏览器信任的证书。证书约 6 天有效，Caddy 会自动续期，不需要定时任务。

拿不到证书时改回 `SITE_MODE=http` 和 `COOKIE_SECURE=false`，网站仍可使用。

> 从 http 换成 https 后，浏览器保存的应用数据（待办事项、最高分）不会带过去，项目本身不受影响。

## 日常操作

在服务器的 `~/atoms-demo` 下，命令都以 `docker compose -f compose.prod.yaml` 开头：

| 目的 | 命令 |
|---|---|
| 更新版本 | 在自己的电脑上运行 `deploy/push.sh user@服务器IP`；运行中的任务会标为“已中断” |
| 看日志 | `… logs -f app` |
| 改了 `.env` | `… up -d` |
| 今天的费用（元） | `… exec db psql -U atoms -c "select sum(cost_cny) from runs where created_at > now() - interval '1 day'"` |
| 最近的运行和失败原因 | `… exec db psql -U atoms -c "select id, kind, status, end_reason from runs order by created_at desc limit 20"` |
| 某次运行里模型看到和回答了什么 | `… exec -T app python -m app.show_calls 运行编号 > calls.md`（含用户输入，默认保留 14 天） |
| 备份 | `… exec -T db pg_dump -U atoms atoms > backup.sql` |
| 停止 | `… down`（加 `-v` 会删除全部数据） |
