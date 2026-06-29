# 禅道 Bug → 自研 Webhook → 个人飞书群

## 1. 整体链路

```
禅道（Bug 动作触发）
  → POST JSON 到自研 Webhook（/zentao/hook）
  → 调禅道 API 查 Bug 详情（assignedTo 等）
  → 过滤「跟我有关」
  → POST 到该 account 对应的个人飞书群机器人
```

**一人一群**：每个禅道账号对应一个独立飞书小群 + 独立 Webhook，消息只进本人群，无需 @ 提醒。

禅道默认 Webhook **不带** `assignedTo`，过滤必须在自研服务里 **二次查 API**。

---

## 2. 禅道侧配置

### 2.1 开启 API 账号

1. **后台 → 系统 → 安全**（或「API」）：确认 REST API 已开启。
2. 准备专用 API 账号（如 `ops-bot`），权限能读 Bug 即可。

### 2.2 新建 Webhook

1. **后台 → 通知 → Webhook → 创建**
2. **类型**：选 **自定义**
3. **Hook 地址**：`http://<中继服务IP>:9981/zentao/hook`（HTTPS 更佳）
4. **产品/项目**：按需限定范围

> 禅道 Webhook Secret 签名校验：本服务**暂未实现**，计划后续支持。

### 2.3 勾选 Bug 触发动作

| 动作 | 建议 |
|------|------|
| Bug 创建 | 你是创建人时推送 |
| Bug 指派 | **最重要** |
| Bug 编辑 | 可选（噪音较多） |
| Bug 解决/关闭 | 可选 |

---

## 3. account → 个人飞书群映射

编辑 **`account-feishu-map.json`**（勿提交 Git，用 `.example` 复制）：

```json
{
  "zhangsan": "https://open.feishu.cn/open-apis/bot/v2/hook/张三个人群token",
  "lisi": "https://open.feishu.cn/open-apis/bot/v2/hook/李四个人群token"
}
```

- **key**：禅道登录账号
- **value**：该人**专属飞书群**的机器人 Webhook
- 飞书侧：建小群 → 设置 → 群机器人 → 添加自定义机器人 → 复制 URL

同一 Bug 关联多人时分别推到各自群内；同一 webhook URL 只推一次。

---

## 4. 「与我有关」判定

对映射表每个 account 检查（可通过 env 关闭某项）：

| 规则 | 字段 |
|------|------|
| 指派给我 | `assignedTo` |
| 我创建的 | `openedBy` |
| 我解决的 | `resolvedBy` |
| 我关闭的 | `closedBy` |
| 我最后编辑 | `lastEditedBy` |
| 抄送给我 | `mailto` |
| 本次操作人是我 | `actor` |

生产环境若推送过多，可只保留 `MATCH_ASSIGNED=1`。

---

## 5. 飞书侧

1. 为每位同事建 **个人小群**（或「xxx-禅道Bug」群）
2. 群内添加 **自定义机器人**，复制 Webhook
3. 写入 `account-feishu-map.json` 对应 account

消息为纯文本，包含动作、标题、严重程度、指派人、禅道链接等。

---

## 6. 部署方式

| 方式 | 文档 |
|------|------|
| Docker Compose（推荐） | [README.md](README.md) |
| systemd | [部署说明.md](部署说明.md) |

主要文件：

| 文件 | 说明 |
|------|------|
| `zentao-bug-feishu-webhook.py` | 中继服务，Python 3 标准库 |
| `account-feishu-map.json.example` | 映射模板 |
| `zentao-bug-feishu-webhook.env.example` | 环境变量模板 |

---

## 7. 自测

```bash
curl -s -X POST http://127.0.0.1:9981/zentao/hook \
  -H 'Content-Type: application/json' \
  -d '{"objectType":"bug","objectID":1,"action":"assigned","actor":"admin","date":"2026-06-10","text":"test"}'
```

将 `objectID` 换成真实 Bug ID；若 Bug 与 map 中某 account 相关，对应飞书群应收消息。

---

## 8. 常见问题

| 现象 | 处理 |
|------|------|
| 禅道有 Webhook 日志，飞书无消息 | 查过滤规则；查 Bug 的 `assignedTo` 与 map 中 account |
| 401 调禅道 API | 检查 API 账号、REST 是否开启 |
| 禅道报 Webhook 失败 | 服务须 **5 秒内** 返回 HTTP 200 |
| 推送太多 | 只开 `MATCH_ASSIGNED=1`；禅道通知里去掉「编辑」 |
| Webhook 泄露 | 飞书群重置机器人，更新 map，见 [SECURITY.md](SECURITY.md) |

---

## 9. 部署检查清单

- [ ] `config/env` 或 `/opt/zentao-webhook/env` 中禅道 API 账号密码
- [ ] `account-feishu-map.json` 中每人一群 webhook 已填真实 URL
- [ ] 禅道 Webhook Hook 指向 `http://<中继IP>:9981/zentao/hook`
- [ ] `curl http://127.0.0.1:9981/health` 返回 `ok`
