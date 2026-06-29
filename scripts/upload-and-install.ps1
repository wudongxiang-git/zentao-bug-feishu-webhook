# 从 Windows 上传目录到 Linux 服务器（可选，需本机可 ssh/scp）
param(
    [string]$Server = "your-server.example.com",
    [string]$User = "root",
    [string]$RemoteDir = "/tmp/zentao-webhook"
)

$ErrorActionPreference = "Stop"
$LocalDir = Split-Path -Parent $MyInvocation.MyCommand.Path

Write-Host "上传 $LocalDir -> ${User}@${Server}:${RemoteDir}"
ssh "${User}@${Server}" "rm -rf '$RemoteDir' && mkdir -p '$RemoteDir'"
scp -r "$LocalDir\*" "${User}@${Server}:${RemoteDir}/"

Write-Host ""
Write-Host "请在服务器上："
Write-Host "  1. 复制并编辑 config: env 与 account-feishu-map.json（见 .example）"
Write-Host "  2. 执行: cd $RemoteDir && chmod +x install.sh && sudo bash install.sh"
Write-Host ""
Write-Host "或使用 Docker: 见 README.md 中的 docker compose 部署章节"
Write-Host "禅道 Webhook 填: http://${Server}:9981/zentao/hook"
