#!/bin/bash
# 관심종목 실시간 시세: 맥이 한국투자증권에서 받아 중계 서버로 넘기도록 설치 (여러 번 실행해도 됨)
# 하는 일: ~/stock-auto 에 실시간 도우미 설치, Cloudflare 중계 서버 stock-live 교체, 항상 실행 등록
# 한국투자증권 앱 키는 Cloudflare 에 이미 저장된 것을 그대로 씀 (맥에 저장하지 않음). 열쇠를 GitHub 나 원드라이브에 올리지 않음. Cloudflare 로그인은 끝나면 이 맥에서 지움
set -u
SRC="${LIVE_SRC:-https://raw.githubusercontent.com/shield777/stock-pick/mac/live}"
APP="$HOME/stock-auto"; PY="$APP/venv/bin/python"; KOSPI="$HOME/kospi-auto"; UV="$KOSPI/bin/uv"
LABEL="com.shield777.stock-live"; PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
export WRANGLER_SEND_METRICS=false WRANGLER_HIDE_BANNER=true

step() { printf '\n\033[1m[%s] %s\033[0m\n' "$1" "$2"; }
die()  { printf '\n\033[31m멈춤: %s\033[0m\n' "$1"; exit 1; }

[ "$(uname -s)" = "Darwin" ] || die "이 설치는 맥 전용입니다"
echo "실시간 시세 설치 프로그램 버전 3 (2026-12-31)"
[ -x "$PY" ] && [ -x "$UV" ] || die "관심종목 맥 설치가 먼저 되어 있어야 합니다"
[ -s "$APP/app/live/web_live.json" ] || die "중계 주소가 없습니다. 이 화면을 캡처해서 클로드에게 보내 주세요"
T="$(mktemp -d)" || die "임시 폴더를 만들지 못했습니다"
trap 'rm -rf "$T"' EXIT

step 1/3 "프로그램 준비 (1~3분)"
for f in live_agent.py worker.js wrangler.toml; do curl -fsSL "$SRC/$f" -o "$T/$f" || die "$f 를 받지 못했습니다. 인터넷 연결을 확인하세요"; done
"$UV" pip install -q --python "$PY" "websockets==17.4" certifi requests || die "파이썬 부품을 설치하지 못했습니다"
export UV_PYTHON_INSTALL_DIR="$KOSPI/python"
"$UV" venv -q --python "$PY" "$T/node" && "$UV" pip install -q --python "$T/node/bin/python" "nodejs-wheel-binaries==24.19.0" "nodejs-wheel==24.19.0" || die "배포 도구를 준비하지 못했습니다"
export PATH="$T/node/bin:$PATH"
WR="${LIVE_WRANGLER:-$T/node_modules/.bin/wrangler}"
echo '{"private":true}' > "$T/package.json"
[ -x "$WR" ] || (cd "$T" && npm install --no-audit --no-fund --loglevel=error "wrangler@4.177.0" >"$T/npm.log" 2>&1) || { tail -n 15 "$T/npm.log"; die "Cloudflare 배포 도구를 받지 못했습니다"; }
cp "$T/live_agent.py" "$APP/live_agent.py"
echo "준비됨"

step 2/3 "Cloudflare 중계 서버 바꾸기"
cd "$T" || die "임시 폴더로 가지 못했습니다"
IN=1
for n in 1 2 3 4 5; do
  echo "인터넷 창이 열리면 2분 안에 [Allow](허용) 단추를 눌러야 합니다."
  printf '준비되면 Enter 키를 누르세요. '; read -r _
  "$WR" login >"$T/login.log" 2>&1 && { IN=0; break; }
  if grep -q "Timed out" "$T/login.log"; then echo "2분이 지나 닫혔습니다. 다시 엽니다. 이미 로그인되어 있으면 [Allow]만 누르면 됩니다."
  else tail -n 8 "$T/login.log"; echo "로그인하지 못했습니다. 다시 해 봅니다."; fi
done
[ $IN -eq 0 ] || die "Cloudflare 로그인을 마치지 못했습니다. 이 화면을 캡처해서 클로드에게 보내 주세요"
echo "로그인됨"
out() { "$WR" logout >/dev/null 2>&1; }
"$WR" deployments list --name stock-live </dev/null >"$T/list.log" 2>&1 || { tail -n 12 "$T/list.log"; out; die "이 Cloudflare 계정에서 기존 중계 서버(stock-live)를 찾지 못해 아무것도 바꾸지 않았습니다"; }
"$WR" secret list --name stock-live </dev/null >"$T/names.log" 2>&1
grep -q KIS_APPKEY "$T/names.log" && grep -q KIS_APPSECRET "$T/names.log" || { out; die "중계 서버에 저장된 한국투자증권 앱 키를 찾지 못해 아무것도 바꾸지 않았습니다. 이 화면을 캡처해서 클로드에게 보내 주세요"; }
(umask 077; "$PY" "$APP/live_agent.py" --secrets > "$T/secrets.json") || { out; die "열쇠를 읽지 못했습니다"; }
"$WR" deploy --secrets-file "$T/secrets.json" </dev/null >"$T/deploy.log" 2>&1 || { tail -n 20 "$T/deploy.log"; out; die "중계 서버를 바꾸지 못했습니다. 이 화면을 캡처해서 클로드에게 보내 주세요"; }
out
grep -qF "$("$PY" "$APP/live_agent.py" --url)" "$T/deploy.log" || die "중계 서버 주소가 앱에 저장된 것과 다릅니다. 이 화면을 캡처해서 클로드에게 보내 주세요"
echo "중계 서버를 바꿨습니다 (주소와 앱 열쇠는 그대로). 이 맥의 Cloudflare 로그인은 지웠습니다."

step 3/3 "항상 실행 등록"
NEW="$APP/실시간실행설정.plist"
cat > "$NEW" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>$PY</string><string>$APP/live_agent.py</string><string>--run</string></array>
  <key>EnvironmentVariables</key><dict><key>PYTHONUTF8</key><string>1</string></dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>StandardOutPath</key><string>/dev/null</string>
  <key>StandardErrorPath</key><string>$APP/실시간오류.txt</string>
</dict></plist>
PL
plutil -lint "$NEW" >/dev/null || die "자동 실행 설정 파일이 잘못되었습니다"
if ! cp "$NEW" "$PLIST" 2>/dev/null; then
  echo "등록 폴더에 쓰기 권한이 없어 관리자 권한으로 등록합니다. 맥 암호를 입력하세요(화면에 보이지 않습니다)."
  sudo cp "$NEW" "$PLIST" && sudo chown "$(id -un)" "$PLIST" && sudo chmod 644 "$PLIST"
fi
cmp -s "$NEW" "$PLIST" || die "자동 실행 설정을 등록 폴더에 넣지 못했습니다. 이 화면을 캡처해서 클로드에게 보내 주세요"
D="gui/$(id -u)"
launchctl bootout "$D/$LABEL" >/dev/null 2>&1
OK=1; for _ in 1 2 3 4 5; do launchctl bootstrap "$D" "$PLIST" 2>/dev/null && { OK=0; break; }; sleep 2; done
[ $OK -eq 0 ] || die "자동 실행을 등록하지 못했습니다"
sleep 4
if "$PY" "$APP/live_agent.py" --test; then
  printf '\n\033[32m설치 완료. 앱을 새로 고치면 실시간 금액이 나옵니다.\033[0m\n'
else
  tail -n 5 "$APP/실시간기록.txt" 2>/dev/null
  printf '\n\033[31m등록은 됐지만 시세가 오지 않습니다. 이 화면을 캡처해서 클로드에게 보내 주세요.\033[0m\n'; exit 1
fi
