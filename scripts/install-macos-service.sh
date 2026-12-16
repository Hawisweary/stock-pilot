#!/bin/bash
# 登录后自动启动服务(launchd,只启动一次;崩溃重启仍由 launch.sh 的保活负责)
#   scripts/install-macos-service.sh             安装(服务已在跑时不会动它)
#   scripts/install-macos-service.sh uninstall   卸载
# 用户级 LaunchAgent:要等这个账号登录后才会跑。机器重启后停在登录界面时不会启动。
set -e
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
LABEL="com.afr.researcher"
PLIST_DST="$HOME/Library/LaunchAgents/$LABEL.plist"
DOMAIN="gui/$(id -u)"

launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
if [ "${1:-}" = "uninstall" ]; then
  rm -f "$PLIST_DST"
  echo "已卸载(正在运行的服务不受影响)"
  exit 0
fi

mkdir -p "$PROJECT_DIR/.pids" "$HOME/Library/LaunchAgents"
sed "s|__PROJECT_DIR__|$PROJECT_DIR|g" "$SCRIPT_DIR/$LABEL.plist" > "$PLIST_DST"
plutil -lint "$PLIST_DST"
launchctl bootstrap "$DOMAIN" "$PLIST_DST"
echo "已安装 $PLIST_DST"
echo "日志: $PROJECT_DIR/.pids/launchd.log"
