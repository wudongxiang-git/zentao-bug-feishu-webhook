# zentao-bug-feishu-webhook

禅道 Bug 动作 → 自研 Webhook 中继 → **个人飞书群**及时通知。

> 独立维护副本：[github.com/wudongxiang-git/zentao-bug-feishu-webhook](https://github.com/wudongxiang-git/zentao-bug-feishu-webhook)

## 为什么做这个项目

企业申请飞书 **自建应用 / 租户级 API** 往往审批周期长、权限范围大。本项目采用 **群自定义机器人 Webhook**：

- **无需飞书 App 审批**：每人建一个小群、添加自定义机器人即可
- **一人一群**：禅道 `account` 映射到个人飞书群，只收与自己相关的 Bug
- **自研过滤**：禅道 Webhook 不带 `assignedTo`，本服务二次查禅道 API 再推送

## 架构

```
禅道 Bug 动作
  → POST /zentao/hook
  → 查禅道 API（REST v1 / Legacy）
  → 按 account-feishu-map.json 过滤「与我有关」
  → 推到对应个人的飞书群 Webhook
```

## 快速开始（Docker，推荐）

```bash
mkdir -p /opt/zentao-webhook/config /opt/zentao-webhook/logs
cd /opt/zentao-webhook

# 复制模板
cp docker-compose.prod.example.yml docker-compose.yml
cp zentao-bug-feishu-webhook.env.example config/env
cp account-feishu-map.json.example config/account-feishu-map.json

# 编辑 config/env（禅道 API）与 config/account-feishu-map.json（每人一群 webhook）

docker compose pull
docker compose up -d
curl http://127.0.0.1:9981/health
```

镜像：`ghcr.io/wudongxiang-git/zentao-bug-feishu-webhook:latest`

## 映射表（一人一群）

```json
{
  "zhangsan": "https://open.feishu.cn/open-apis/bot/v2/hook/张三个人群token",
  "lisi": "https://open.feishu.cn/open-apis/bot/v2/hook/李四个人群token"
}
```

- **key**：禅道登录账号
- **value**：该人**专属飞书小群**的机器人 Webhook URL
- 新增同事：新建飞书群 → 加机器人 → map 里加一行（**无需重启**，保存即生效）

## 禅道后台

1. **通知 → Webhook → 创建**，类型选 **自定义**
2. Hook 地址：`http://<中继服务IP>:9981/zentao/hook`
3. **通知 → 设置**，勾选 Bug 创建、指派、解决等

## 部署方式对比

| 方式 | 适用 | 说明 |
|------|------|------|
| Docker Compose | **推荐** | 见上文；升级 `docker compose pull && up -d` |
| systemd + install.sh | CentOS 裸机 | `sudo bash install.sh`，见 [部署说明.md](部署说明.md) |
| 开发调试 | 本机 | `docker compose up --build`（需先准备 `config/`） |

## 配置说明

复制 [`zentao-bug-feishu-webhook.env.example`](zentao-bug-feishu-webhook.env.example) 为 `env`，主要项：

| 变量 | 说明 |
|------|------|
| `ZENTAO_BASE_URL` | 禅道根 URL，如 `http://zentao.example.com/zentao` |
| `ZENTAO_ACCOUNT` / `ZENTAO_PASSWORD` | 可读 Bug 的 API 账号 |
| `LISTEN_PORT` | 默认 `9981` |
| `MATCH_ASSIGNED` 等 | 过滤规则，生产可只开 `MATCH_ASSIGNED=1` 降噪 |
| `MIN_SEVERITY` | 可选，仅推送 severity ≤ 该值的 Bug |

详见 [禅道Bug飞书Webhook-运维手册.md](禅道Bug飞书Webhook-运维手册.md)。

## CI/CD

- **CI**：push/PR 时跑语法检查与单元测试（`.github/workflows/ci.yml`）
- **CD**：push `main` 或 tag `v*` 时构建并推送 GHCR 镜像（`.github/workflows/docker-publish.yml`）

## 安全

勿将 `account-feishu-map.json`、`env` 提交到 Git。Webhook 泄露请在飞书群重置机器人，见 [SECURITY.md](SECURITY.md)。

## 后续扩展（Roadmap）

- 抽象多通道通知（钉钉、企业微信等）
- 禅道 Webhook 签名校验（当前未实现）

## License

MIT — 见 [LICENSE](LICENSE)
