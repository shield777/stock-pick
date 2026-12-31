#!/bin/bash
# 관심종목(주식 자동분석) 맥 설치 / 업데이트 (여러 번 실행해도 됨)
# 하는 일: ~/stock-auto 에 실행기·파이썬·분석 프로그램 사본 설치, ~/stock-pick 에 웹 저장소 받기, 매일 06:30 자동 실행 등록
# 먼저 예측지수 맥 설치(~/kospi-auto)가 되어 있어야 함 (파이썬 설치 도구와 GitHub 로그인을 함께 씀)
# 비밀번호·암호를 GitHub 나 원드라이브에 올리지 않음. 웹 암호는 이 맥의 ~/stock-auto/web_pw.txt 에만 보관
set -u
USER_GH="shield777"; REPO_NAME="stock-pick"
SRC="${STOCK_SRC:-https://raw.githubusercontent.com/$USER_GH/$REPO_NAME/mac}"
APP="$HOME/stock-auto"; REPO="$HOME/stock-pick"; PY="$APP/venv/bin/python"; KOSPI="$HOME/kospi-auto"
LABEL="com.shield777.stock-pick"; PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

step() { printf '\n\033[1m[%s] %s\033[0m\n' "$1" "$2"; }
die()  { printf '\n\033[31m멈춤: %s\033[0m\n' "$1"; exit 1; }

[ "$(uname -s)" = "Darwin" ] || die "이 설치는 맥 전용입니다"
echo "관심종목 설치 프로그램 버전 2 (2026-12-31)"
UV="$KOSPI/bin/uv"; [ -x "$UV" ] || die "예측지수 맥 설치가 먼저 되어 있어야 합니다"
GH="$(command -v gh || true)"; [ -n "$GH" ] || GH="$KOSPI/bin/gh"
"$GH" auth status --hostname github.com >/dev/null 2>&1 || die "GitHub 로그인이 풀려 있습니다. 예측지수 설치 명령을 먼저 다시 실행하세요"
mkdir -p "$APP" "$HOME/Library/LaunchAgents"

step 1/5 "프로그램과 파이썬 준비 (처음에는 몇 분 걸립니다)"
curl -fsSL "$SRC/stock_run.py" -o "$APP/.new_run" || die "실행기를 받지 못했습니다. 인터넷 연결을 확인하세요"
mv -f "$APP/.new_run" "$APP/stock_run.py"
export UV_PYTHON_INSTALL_DIR="$KOSPI/python"
[ -x "$PY" ] || "$UV" venv -q --managed-python --python 3.14 "$APP/venv" || die "파이썬을 설치하지 못했습니다"
# 윈도우 PC 에서 쓰던 것과 같은 판 (계산 결과가 달라지지 않게)
"$UV" pip install -q --python "$PY" "pykrx==1.2.8" "finance-datareader==0.9.202" "pandas==2.3.3" "openpyxl==3.1.5" \
  xlsxwriter cryptography requests certifi || die "파이썬 부품을 설치하지 못했습니다"
echo "저장 위치: $APP"

step 2/5 "웹 저장소 연결"
if [ ! -d "$REPO/.git" ]; then
  [ -e "$REPO" ] && [ -n "$(ls -A "$REPO" 2>/dev/null)" ] && die "$REPO 폴더에 다른 파일이 있습니다. 폴더 이름을 바꾼 뒤 다시 실행하세요"
  git clone -q --branch main "https://github.com/$USER_GH/$REPO_NAME.git" "$REPO" || die "저장소를 받지 못했습니다"
fi
git -C "$REPO" config user.name "$USER_GH"
git -C "$REPO" config user.email "$USER_GH@users.noreply.github.com"
git -C "$REPO" config --unset-all credential.https://github.com.helper 2>/dev/null
git -C "$REPO" config --add credential.https://github.com.helper ""
git -C "$REPO" config --add credential.https://github.com.helper "!'$GH' auth git-credential"
git -C "$REPO" fetch -q origin main && git -C "$REPO" merge -q --ff-only origin/main 2>/dev/null
GIT_TERMINAL_PROMPT=0 git -C "$REPO" push -q --dry-run origin origin/main:main 2>"$APP/.push" || { cat "$APP/.push"; die "올리기 권한이 없습니다. $USER_GH 계정으로 로그인했는지 확인하세요"; }
rm -f "$APP/.push"; echo "올리기 권한 확인됨"

step 3/5 "폴더 찾기와 웹 암호 등록"
"$PY" "$APP/stock_run.py" --setup || die "위의 ⚠ 표시나 '찾지 못함'을 먼저 해결해야 합니다. 이 화면을 캡처해서 클로드에게 보내 주세요"

step 4/5 "맥에서 같은 결과가 나오는지 시험 (원본은 읽기만 하고 웹에 올리지 않음)"
"$PY" "$APP/stock_run.py" --test || die "시험이 실패해 자동 실행을 등록하지 않았습니다. 이 화면을 캡처해서 클로드에게 보내 주세요"

step 5/5 "매일 06:30 자동 실행 등록"
NEW="$APP/자동실행설정.plist"
cat > "$NEW" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>$PY</string><string>$APP/stock_run.py</string><string>--auto</string></array>
  <key>EnvironmentVariables</key><dict>
    <key>PYTHONUTF8</key><string>1</string>
    <key>LANG</key><string>ko_KR.UTF-8</string>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
  </dict>
  <key>StartCalendarInterval</key><array>
    <dict><key>Hour</key><integer>6</integer><key>Minute</key><integer>30</integer></dict>
    <dict><key>Hour</key><integer>7</integer><key>Minute</key><integer>30</integer></dict>
    <dict><key>Hour</key><integer>12</integer><key>Minute</key><integer>30</integer></dict>
  </array>
  <key>RunAtLoad</key><true/>
  <key>MaterializeDatalessFiles</key><true/>
  <key>StandardOutPath</key><string>/dev/null</string>
  <key>StandardErrorPath</key><string>$APP/오류.txt</string>
</dict></plist>
PL
plutil -lint "$NEW" >/dev/null || die "자동 실행 설정 파일이 잘못되었습니다"
if ! cp "$NEW" "$PLIST" 2>/dev/null; then
  echo "등록 폴더에 쓰기 권한이 없어 관리자 권한으로 등록합니다. 맥 암호를 입력하세요(화면에 보이지 않습니다)."
  sudo cp "$NEW" "$PLIST" && sudo chown "$(id -un)" "$PLIST" && sudo chmod 644 "$PLIST"
fi
cmp -s "$NEW" "$PLIST" || die "자동 실행 설정을 등록 폴더에 넣지 못했습니다. 이 화면을 캡처해서 클로드에게 보내 주세요"
for c in 지금실행:--now 점검:--check; do
  printf '#!/bin/bash\n"%s" "%s" %s\necho; echo "창을 닫아도 됩니다."\n' "$PY" "$APP/stock_run.py" "${c#*:}" > "$APP/${c%%:*}.command"
  chmod +x "$APP/${c%%:*}.command"
done

SLEEP="$(pmset -g 2>/dev/null | awk '$1 == "sleep" { print $2; exit }')"
if [ "${SLEEP:-0}" != "0" ]; then
  echo "맥의 예약 깨우기는 하루 한 번(18:58)만 됩니다. 아침 06:30에도 돌려면 본체가 잠들지 않아야 합니다."
  printf '화면만 꺼지고 본체는 계속 켜져 있도록 바꿀까요? 맥 암호가 필요합니다. [Y/n] '
  read -r ans
  case "$ans" in [nN]*) echo "건너뜀. 잠자는 동안 놓친 분석은 맥을 깨울 때 이어서 합니다.";;
    *) sudo pmset -a sleep 0 && echo "본체 자동 잠자기를 껐습니다 (화면은 그대로 꺼집니다)" || echo "⚠ 바꾸지 못했습니다. 놓친 분석은 맥을 깨울 때 이어서 합니다.";;
  esac
fi

echo; echo "자동 실행과 똑같은 방식으로 지금 한 번 돌려 봅니다. 접근 허용을 물으면 [허용]을 누르세요. (밀린 날이 있으면 몇 분 걸립니다)"
D="gui/$(id -u)"
launchctl bootout "$D/$LABEL" >/dev/null 2>&1
rm -f "$APP/마지막성공.txt"; touch "$APP/실행기록.txt"
SHOWN="$(wc -l < "$APP/실행기록.txt" | tr -d ' ')"
OK=1; for _ in 1 2 3 4 5; do launchctl bootstrap "$D" "$PLIST" 2>/dev/null && { OK=0; break; }; sleep 2; done
[ $OK -eq 0 ] || die "자동 실행을 등록하지 못했습니다"
I=0
while [ $I -lt 3600 ]; do
  T="$(wc -l < "$APP/실행기록.txt" | tr -d ' ')"
  if [ "$T" -gt "$SHOWN" ]; then
    sed -n "$((SHOWN + 1)),${T}p" "$APP/실행기록.txt"
    if sed -n "$((SHOWN + 1)),${T}p" "$APP/실행기록.txt" | grep -q " 결과: "; then break; fi
    SHOWN="$T"
  fi
  sleep 1; I=$((I + 1))
done
if tail -n 1 "$APP/실행기록.txt" | grep -q " 결과: 성공"; then
  printf '\n\033[32m설치 완료. 앞으로 매일 06:30에 자동으로 실행됩니다.\033[0m\n'
else
  printf '\n\033[31m등록은 됐지만 첫 실행이 실패했습니다. 이 화면을 캡처해서 클로드에게 보내 주세요.\033[0m\n'; exit 1
fi
