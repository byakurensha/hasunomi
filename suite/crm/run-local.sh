#!/bin/sh
# 汎用 CRM（寺院顧客管理）を localhost で起動する（空/架空データ）。
# 設定は env（CRM_HOST / CRM_PORT / CRM_DATA_DIR 等。App/customer_admin_ods_server.py の CONFIG 節参照）。
set -e
DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
export CRM_HOST="${CRM_HOST:-127.0.0.1}"
export CRM_PORT="${CRM_PORT:-8787}"
export CRM_DATA_DIR="${CRM_DATA_DIR:-$DIR/data}"
if [ ! -f "$CRM_DATA_DIR/crm.ods" ]; then
  echo "data/crm.ods が無いため、架空サンプルデータを生成します（実データは使いません）"
  python3 "$DIR/tools/make-sample-data.py" --out "$CRM_DATA_DIR/crm.ods"
fi
echo "URL: http://${CRM_HOST}:${CRM_PORT}/ （Ctrl+C で停止）"
exec python3 "$DIR/App/customer_admin_ods_server.py"