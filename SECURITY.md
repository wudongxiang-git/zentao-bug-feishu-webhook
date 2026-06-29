# Security Policy

## 请勿提交到 Git 的内容

- `account-feishu-map.json`（含飞书群机器人 Webhook URL / token）
- `env` 或任何含 `ZENTAO_PASSWORD` 的文件
- 内网 IP、真实员工账号（请使用 `.example` 占位）

## 飞书 Webhook 泄露后怎么办

1. 在对应飞书群 → **设置 → 群机器人** → 删除或重置该自定义机器人
2. 重新创建机器人，获得新的 Webhook URL
3. 更新服务器上 `config/account-feishu-map.json` 或 `/opt/zentao-webhook/account-feishu-map.json`
4. **无需重启服务**（映射文件热加载）；若改 env 则需 `systemctl restart` 或 `docker compose restart`

## 历史泄露说明

若仓库历史中曾提交过真实 Webhook token，即使后续 commit 已删除，仍建议在飞书侧**立即轮换** token，并视情况清理 Git 历史（`git filter-repo`）。

## 报告问题

可在 GitHub Issues 中说明问题类型；**请勿在 Issue 中粘贴 Webhook URL 或禅道密码**。
