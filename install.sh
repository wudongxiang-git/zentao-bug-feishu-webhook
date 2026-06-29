#!/bin/bash
# 一键安装禅道 Bug → 飞书 Webhook（CentOS/RHEL 7+）
# 用法：sudo bash install.sh
# 安装前请先编辑 env 与 account-feishu-map.json（可从 .example 复制）

set -euo pipefail

INSTALL_DIR="${INSTALL_DIR:-/opt/zentao-webhook}"
SERVICE_NAME="zentao-bug-feishu-webhook"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

log() { echo "[install] $*"; }
die() { echo "[install] ERROR: $*" >&2; exit 1; }

[[ "$(id -u)" -eq 0 ]] || die "请用 root 执行: sudo bash install.sh"

command -v python3 >/dev/null 2>&1 || die "未找到 python3，请先: yum install -y python3"

for f in zentao-bug-feishu-webhook.py account-feishu-map.json.example zentao-bug-feishu-webhook.env.example; do
  [[ -f "$SCRIPT_DIR/$f" ]] || die "缺少文件: $SCRIPT_DIR/$f"
done

mkdir -p "$INSTALL_DIR/logs"

install -m 0755 "$SCRIPT_DIR/zentao-bug-feishu-webhook.py" "$INSTALL_DIR/"

if [[ -f "$INSTALL_DIR/account-feishu-map.json" ]]; then
  log "保留已有 $INSTALL_DIR/account-feishu-map.json（不覆盖）"
else
  install -m 0644 "$SCRIPT_DIR/account-feishu-map.json.example" "$INSTALL_DIR/account-feishu-map.json"
  log "已从 example 创建 account-feishu-map.json，请填入各人飞书群 webhook"
fi

if [[ -f "$INSTALL_DIR/env" ]]; then
  log "保留已有 $INSTALL_DIR/env（不覆盖）"
else
  install -m 0600 "$SCRIPT_DIR/zentao-bug-feishu-webhook.env.example" "$INSTALL_DIR/env"
  log "已创建 $INSTALL_DIR/env，请确认 ZENTAO_PASSWORD 与禅道地址"
fi

install -m 0644 "$SCRIPT_DIR/zentao-bug-feishu-webhook.service" "/etc/systemd/system/${SERVICE_NAME}.service"

systemctl daemon-reload
systemctl enable "${SERVICE_NAME}.service"

if grep -q 'change-me' "$INSTALL_DIR/env" 2>/dev/null; then
  log "WARN: env 中仍有 change-me，请先改 ZENTAO_PASSWORD 后再启动"
fi
if grep -q '请替换' "$INSTALL_DIR/account-feishu-map.json" 2>/dev/null; then
  log "WARN: account-feishu-map.json 中飞书 webhook 仍是占位，改完再 systemctl start"
fi

PORT="$(grep -E '^LISTEN_PORT=' "$INSTALL_DIR/env" | tail -1 | cut -d= -f2- | tr -d ' \r' || echo 9981)"
HOOK_PATH="$(grep -E '^HOOK_PATH=' "$INSTALL_DIR/env" | tail -1 | cut -d= -f2- | tr -d ' \r' || echo /zentao/hook)"

if command -v firewall-cmd >/dev/null 2>&1 && systemctl is-active --quiet firewalld; then
  firewall-cmd --permanent --add-port="${PORT}"/tcp >/dev/null 2>&1 || true
  firewall-cmd --reload >/dev/null 2>&1 || true
  log "已尝试 firewalld 放行 ${PORT}/tcp"
fi

systemctl restart "${SERVICE_NAME}.service" || {
  log "启动失败，请改好 env / map 后执行: systemctl start ${SERVICE_NAME}"
  exit 1
}

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
IP="${IP:-<本机IP>}"
ZENTAO_URL="$(grep -E '^ZENTAO_BASE_URL=' "$INSTALL_DIR/env" | tail -1 | cut -d= -f2- | tr -d ' \r' || echo <禅道地址>)"

log "安装完成"
log "服务状态: systemctl status ${SERVICE_NAME}"
log "禅道 Webhook 地址填: http://${IP}:${PORT}${HOOK_PATH}"
log "禅道地址已配置: ${ZENTAO_URL}"
log "日志: journalctl -u ${SERVICE_NAME} -f"
log "日志文件: tail -f ${INSTALL_DIR}/logs/zentao-bug-feishu.log"
