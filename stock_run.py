# -*- coding: utf-8 -*-
"""
맥 자동 실행기: 주식 자동분석 → 관심종목 웹 올리기

  stock_run.py --auto    launchd 가 부름. 오늘 할 일을 이미 끝냈으면 아무것도 안 함
  stock_run.py --now     지금 바로 한 번 실행
  stock_run.py --check   폴더·프로그램·로그인 파일을 찾아 보여 주기만 함
  stock_run.py --setup   (설치할 때) 프로그램 복사, 웹 암호 등록
  stock_run.py --test    (설치할 때) 가장 최근 결과를 시험 폴더에 다시 만들어 기존 결과와 비교. 원본은 읽기만 하고 웹에 올리지 않음

원칙
  - 분석 프로그램(daily_run.py 등)의 계산은 고치지 않음. 실행할 때 폴더 위치와 윈도우 전용 기능만 맥 것으로 바꿈
  - 원본 엑셀을 바꾸는 순서·백업은 daily_run.py 가 하던 그대로
"""
import getpass, importlib, json, os, re, shutil, subprocess, sys, time, types, unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOME = Path.home()
APP = HERE / "app"                       # 분석 프로그램 사본 + last_run.txt, web_last.txt, live/
REPO = HOME / "stock-pick"
STAMP, LOG, PW_FILE, LOGIN_FAIL = HERE / "마지막성공.txt", HERE / "실행기록.txt", HERE / "web_pw.txt", HERE / "로그인실패.txt"
PROGRAM = ("daily_run.py", "screening.py", "analysis.py", "formatting.py", "krx_client.py", "web_export.py")
WATCH, BUY, TEMPLATE = "0.관심종목.xlsx", "0.매수종목.xlsx", "★양식_Pick4.xlsx"
RESULT = re.compile(r"\d{4}-\d{2}-\d{2}\.xlsx")
RUN_AT = (6, 30)
SHOW = re.compile(r"네이버 응답|처리할 날짜|처리할 거래일이 없|종목검출 완료|분석 완료|관심종목 추가 \d|웹 갱신|로그인|다시 시도|기다립니다|중단|실패| ERROR ")
nfc = lambda s: unicodedata.normalize("NFC", s)


def say(msg):
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def notify(msg):
    if sys.platform == "darwin":
        q = json.dumps(msg, ensure_ascii=False)
        subprocess.run(["/usr/bin/osascript", "-e", f'display notification {q} with title "관심종목 자동 실행"'], capture_output=True)


# ─────────────────────────── 원드라이브에서 찾기 ───────────────────────────
def onedrive_roots():
    out = []
    for base in (HOME / "Library" / "CloudStorage", HOME):
        try:
            names = sorted(os.listdir(base))
        except OSError:
            continue
        for n in names:
            p = base / n
            if n.startswith("OneDrive") and p.is_dir() and p.resolve() not in [x.resolve() for x in out]:
                out.append(p)
    return out


def results(folder):
    try:
        return sorted(n for n in os.listdir(folder) if RESULT.fullmatch(n))
    except OSError:
        return []


def discover():
    """엑셀 폴더(얕은 곳 우선 → 시험용 사본을 고르지 않게), 분석 프로그램(가장 최근 것), KRX 로그인 파일"""
    data, prog, login = [], [], []
    for root in onedrive_roots():
        for d, dirs, files in os.walk(root):
            depth = d[len(str(root)):].count(os.sep)
            dirs[:] = [] if depth >= 5 else [x for x in dirs if not x.startswith(".") and x not in ("node_modules", "__pycache__", "_test", "backup")]
            names = {nfc(f) for f in files}
            if WATCH in names and BUY in names:
                data.append((depth, [-int(x) for x in (results(d) or ["0-0-0.xlsx"])[-1][:-5].split("-")], d))
            if set(PROGRAM) <= names:
                prog.append((max(os.path.getmtime(os.path.join(d, f)) for f in PROGRAM), d))
            if "krx_login.txt" in names:
                login.append((os.path.getmtime(os.path.join(d, "krx_login.txt")), os.path.join(d, "krx_login.txt")))
    return (Path(min(data)[2]) if data else None), (Path(max(prog)[1]) if prog else None), (Path(max(login)[1]) if login else None)


def config(refresh=False):
    f = HERE / "config.json"
    try:
        c = {} if refresh else json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        c = {}
    if not (c.get("data") and Path(c["data"], WATCH).exists() and c.get("login") and Path(c["login"]).exists()):
        data, prog, login = discover()
        c = {"data": str(data or ""), "program": str(prog or ""), "login": str(login or "")}
        if data and login:
            f.write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")
    return c


def find_template(data):
    folder = Path(data) / "data"
    return next((folder / n for n in (os.listdir(folder) if folder.is_dir() else []) if nfc(n) == TEMPLATE), None)


# ─────────────────────────── 분석 프로그램을 맥에서 실행 (하위 프로세스) ───────────────────────────
def msvcrt_for_mac():
    """윈도우의 파일 잠금(msvcrt.locking)을 맥의 같은 기능으로. 경기지표 수집과 같은 잠금 파일을 쓰므로 KRX 차례도 지켜짐"""
    import fcntl
    m = types.ModuleType("msvcrt")
    m.LK_UNLCK, m.LK_NBLCK = 0, 2
    m.locking = lambda fd, mode, n: fcntl.flock(fd, fcntl.LOCK_UN if mode == m.LK_UNLCK else fcntl.LOCK_EX | fcntl.LOCK_NB)
    return m


def replace_for_mac(src, dst, tries=5):
    """완성된 임시 파일로 원본을 한 번에 교체. 바로 옮길 수 없으면 같은 폴더에 복사한 뒤 교체"""
    for i in range(tries):
        try:
            try:
                os.replace(src, dst)
            except OSError as e:
                if e.errno != 18:                      # 18: 다른 저장 공간
                    raise
                tmp = Path(dst).with_name(".tmp_" + Path(dst).name)
                shutil.copyfile(src, tmp)
                os.replace(tmp, dst)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(2)


NAVER_MAX = 3000                                       # 네이버가 2026-12-30 저녁부터 이보다 긴 일봉 요청을 거절함


def limit_naver_request():
    """시세 부품이 한 번에 6000일치를 요청하던 것을 3000일치로 줄임. 분석은 최근 약 550일만 쓰므로 계산 값은 같음"""
    import requests
    from FinanceDataReader.naver import data as fdr_naver
    from pykrx.website.naver import core as pykrx_naver

    def get(url, **kw):
        r = requests.get(url.replace("count=6000", f"count={NAVER_MAX}"), **{"timeout": 30, **kw})
        if "<item data=" not in r.text:
            print(f"네이버 응답 {r.status_code}: 시세가 들어 있지 않음 ({len(r.text)}자) {r.text[:80]!r}")
        return r

    fdr_naver.requests = types.SimpleNamespace(get=get)
    fetch = pykrx_naver.Sise.fetch
    pykrx_naver.Sise.fetch = lambda self, ticker, count, timeframe="day": fetch(self, ticker, min(count, NAVER_MAX), timeframe)


def load_program():
    os.environ["LOCALAPPDATA"] = str(HOME / "Library" / "Application Support")
    try:
        import certifi
        os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    except ImportError:
        pass
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(APP))
    web, daily = importlib.import_module("web_export"), importlib.import_module("daily_run")
    for name in ("analysis", "screening", "formatting", "xlsxwriter", "cryptography.hazmat.primitives.ciphers.aead"):
        importlib.import_module(name)
    if os.name != "nt":                                # 부품들이 윈도우로 착각하지 않게, 모두 불러온 뒤에 넣음
        sys.modules["msvcrt"] = msvcrt_for_mac()
    limit_naver_request()
    web.REPO_DIR = REPO
    daily.keep_awake = lambda on: None                 # 잠들기 방지는 이 실행기가 caffeinate 로 함
    daily.replace_with_retry = replace_for_mac
    return web, daily


def worker(args, publish):
    c = config()
    lines = [x.strip() for x in Path(c["login"]).read_text(encoding="utf-8-sig").splitlines() if x.strip()]
    if len(lines) >= 2:
        os.environ["KRX_ID"], os.environ["KRX_PW"] = lines[:2]
    os.environ.pop("STOCK_WEB_PW", None)
    if publish and PW_FILE.exists():
        os.environ["STOCK_WEB_PW"] = PW_FILE.read_text(encoding="utf-8").rstrip("\n")
    _, daily = load_program()
    return daily.main(args)


def child(args, publish=True, timeout=4 * 3600):
    """분석 프로그램 실행. 자세한 내용은 logs 폴더에, 중요한 줄만 화면·실행기록에"""
    cmd = [sys.executable, str(Path(__file__).resolve()), "--worker" if publish else "--worker-test", *map(str, args), "--console"]
    p = subprocess.Popen(cmd, env=dict(os.environ, PYTHONUTF8="1", PYTHONWARNINGS="ignore"), stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    end, out = time.time() + timeout, []
    for raw in p.stdout:
        line = raw.decode("utf-8", "replace").rstrip()
        out.append(line)
        if SHOW.search(line):
            say("    " + re.sub(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d+ ", "", line)[:300])
        if time.time() > end:
            p.kill()
            out.append(" ERROR 시간 초과로 중단")
    code = p.wait()
    if code and not any(" ERROR " in x for x in out):
        for x in out[-15:]:
            say("    " + x[:300])
    return code, out


# ─────────────────────────── 실행 순서 ───────────────────────────
def due_time(now):
    t = now.replace(hour=RUN_AT[0], minute=RUN_AT[1], second=0, microsecond=0)
    return t if now >= t else t - timedelta(days=1)


def last_success():
    try:
        return datetime.fromisoformat(STAMP.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return datetime.min


def login_mark(c):
    return f"{date.today()} {os.path.getmtime(c['login'])}"


def job(auto):
    if sys.platform == "darwin":
        subprocess.Popen(["/usr/bin/caffeinate", "-is", "-w", str(os.getpid())], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    c = config()
    if not c.get("data"):
        return f"원드라이브에서 {WATCH} 가 있는 폴더를 찾지 못했습니다. 원드라이브 앱이 켜져 있는지 확인하세요"
    if not c.get("login"):
        return "krx_login.txt 를 찾지 못했습니다"
    tpl = find_template(c["data"])
    if not tpl:
        return f"서식 파일({TEMPLATE})을 찾지 못했습니다"
    # KRX 로그인이 계속 거부되면 계정이 잠길 수 있으므로, 같은 날 자동으로 다시 시도하지 않음
    if auto and LOGIN_FAIL.exists() and LOGIN_FAIL.read_text(encoding="utf-8") == login_mark(c):
        return "오늘 KRX 로그인이 거부되어 자동으로 다시 시도하지 않습니다. krx_login.txt 를 확인하세요"
    code, out = child(["--root", c["data"], "--template", tpl, "--state-dir", APP, "--log-dir", HERE / "logs"])
    text = "\n".join(out)
    if "KRX 로그인에 계속 실패" in text:
        LOGIN_FAIL.write_text(login_mark(c), encoding="utf-8")
    if code:
        err = [x for x in out if " ERROR " in x]
        return "분석 실패: " + (err[-1].split("] ", 1)[-1] if err else f"코드 {code}")
    web = [x[x.index("웹 갱신"):] for x in out if "웹 갱신" in x]
    if not web or not web[-1].startswith(("웹 갱신 완료", "웹 갱신 건너뜀")) or "환경변수" in web[-1]:
        return web[-1] if web else "웹 갱신 결과를 알 수 없음"
    return None


def run(auto):
    now = datetime.now()
    if auto and last_success() >= due_time(now):
        return 0
    say("━━━━ 실행 시작 " + ("(자동)" if auto else "(수동)"))
    try:
        problem = job(auto)
    except PermissionError as e:
        problem = (f"원드라이브 폴더를 읽을 권한이 없습니다 ({e.filename}). 시스템 설정 → 개인정보 보호 및 보안 → 전체 디스크 접근 권한에 "
                   f"{os.path.realpath(sys.executable)} 를 추가하세요")
    except Exception as e:
        problem = f"{type(e).__name__}: {e}"
    if problem:
        say("결과: 실패 - " + problem)
        notify(problem[:150])
        return 1
    STAMP.write_text(now.isoformat(timespec="seconds"), encoding="utf-8")
    say("결과: 성공")
    return 0


# ─────────────────────────── 설치·점검 ───────────────────────────
def check():
    c = config(refresh=True)
    tpl = find_template(c["data"]) if c["data"] else None
    last = (results(c["data"]) or ["없음"])[-1] if c["data"] else "없음"
    print("엑셀 폴더      :", c["data"] or "찾지 못함", f"(가장 최근 결과: {last})")
    print("분석 프로그램  :", c["program"] or "찾지 못함")
    print("서식 파일      :", tpl or "찾지 못함")
    print("KRX 로그인     :", "krx_login.txt 있음" if c["login"] else "⚠ krx_login.txt 없음")
    print("웹 암호        :", "등록됨" if PW_FILE.exists() else "아직 등록 안 됨")
    return 0 if c["data"] and tpl and c["login"] and (c["program"] or (APP / PROGRAM[0]).exists()) else 1


def setup():
    if check():
        return 1
    c = config()
    APP.mkdir(exist_ok=True)
    mine = max((os.path.getmtime(APP / f) for f in PROGRAM if (APP / f).exists()), default=0) if all((APP / f).exists() for f in PROGRAM) else 0
    if c["program"] and max(os.path.getmtime(Path(c["program"], f)) for f in PROGRAM) > mine:
        for f in PROGRAM:
            shutil.copy2(Path(c["program"], f), APP / f)
        print("분석 프로그램을 맥으로 복사했습니다:", APP)
    web, _ = load_program()
    blob = json.loads((REPO / web.DATA_NAME).read_text(encoding="utf-8"))

    def opened(pw):
        try:
            return web.decrypt(blob, pw)
        except Exception:
            return None

    now = opened(PW_FILE.read_text(encoding="utf-8").rstrip("\n")) if PW_FILE.exists() else None
    for k in range(5):
        if now:
            break
        pw = getpass.getpass("관심종목 앱을 열 때 넣는 암호(화면에 안 보임): ")
        now = opened(pw)
        if now:
            with open(os.open(PW_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
                f.write(pw)
            print("암호가 맞습니다. 이 맥에만 저장했습니다(원드라이브·GitHub 에는 올리지 않음).")
        else:
            print("암호가 맞지 않습니다. 휴대폰 앱에서 쓰는 암호를 넣어 주세요.")
    if not now:
        print("⚠ 웹 암호를 확인하지 못했습니다")
        return 1
    if now.get("live") and not web.load_live():         # 실시간 시세 주소는 지금 앱 데이터에서 이어받음
        web.LIVE_JSON.parent.mkdir(exist_ok=True)
        with open(os.open(web.LIVE_JSON, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(now["live"], f)
    print("실시간 시세    :", "이어받음" if web.load_live() else "없음(엑셀 값만 표시)")

    last = (results(c["data"]) or [""])[-1][:-5]
    if not last:
        print("⚠ 엑셀 폴더에 결과 파일(YYYY-MM-DD.xlsx)이 없습니다")
        return 1
    if now["asof"] > last:
        print(f"⚠ 앱에는 {now['asof']} 결과까지 있는데 이 맥의 원드라이브에는 {last} 까지만 있습니다.")
        print(f"  윈도우 PC 파일을 가져올 수 없다면, 맥이 {last} 다음 거래일부터 새로 만들 수 있습니다.")
        print(f"  (먼저 이 맥의 {BUY} 에 지금 보유 종목이 맞게 들어 있는지 확인하세요)")
        if input("  맥에서 새로 만들까요? [y/N] ").strip().lower() not in ("y", "yes", "ㅛ"):
            print("  멈췄습니다. 확인한 뒤 같은 명령을 다시 실행하세요.")
            return 1
    state = APP / "last_run.txt"
    if not state.exists() or state.read_text(encoding="utf-8").strip() < last:
        state.write_text(last, encoding="utf-8")
    print("마지막 처리일  :", state.read_text(encoding="utf-8").strip())
    return 0


def same(a, b):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) < 1e-9
    return a == b


def test():
    """가장 최근 결과를 시험 폴더에서 다시 만들어 셀 단위로 비교"""
    c = config()
    data, last = Path(c["data"]), results(c["data"])[-1]
    box = HERE / "시험"
    (box / "data").mkdir(parents=True, exist_ok=True)
    for f in (WATCH, BUY):
        shutil.copyfile(data / f, box / f)
    state = box / "state"
    state.mkdir(exist_ok=True)
    say(f"맥 시험: {last} 를 시험 폴더에 다시 만들어 비교합니다 (몇 분 걸립니다)")
    code, _ = child(["--root", box, "--template", find_template(data), "--state-dir", state, "--log-dir", box / "logs", "--date", last[:-5]], publish=False)
    if code or not (box / last).exists():
        say("맥 시험 결과: 실패")
        return 1
    import openpyxl
    a, b = (openpyxl.load_workbook(x, data_only=True) for x in (data / last, box / last))
    total, diff, cols = 0, 0, {}
    for name in ("매수종목", "2개월이내"):
        x, y = ([r for r in w[name].iter_rows(values_only=True)] if name in w.sheetnames else [] for w in (a, b))
        if len(x) != len(y):
            say(f"    {name}: 줄 수가 다름 (기존 {len(x) - 1}, 맥 {len(y) - 1})")
            diff += abs(len(x) - len(y))
        for r, s in zip(x[1:], y[1:]):
            for h, p, q in zip(x[0], r, s):
                total += 1
                if not same(p, q):
                    diff += 1
                    cols[h] = cols.get(h, 0) + 1
    say(f"맥 시험 결과: 값 {total}개 중 다른 것 {diff}개" + (" → 기존 결과와 같음" if not diff else ""))
    if cols:
        say("    다른 열: " + ", ".join(f"{h}({n})" for h, n in sorted(cols.items(), key=lambda t: -t[1])[:15]))
    return 0


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] in (["--worker"], ["--worker-test"]):
        sys.exit(worker(a[1:], a[0] == "--worker"))
    sys.exit({"--check": check, "--setup": setup, "--test": test}.get((a or [""])[0], lambda: run("--auto" in a))())
