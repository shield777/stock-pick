# -*- coding: utf-8 -*-
"""
맥 실시간 시세 도우미: 앱이 물을 때 한국투자증권에서 현재가를 받아 중계 서버로 넘김

  live_agent.py --run      launchd 가 부름. 중계 서버와 연결을 유지
  live_agent.py --setup    (평소엔 필요 없음) 앱 키를 이 맥에 직접 등록. 등록하면 중계 서버의 키보다 먼저 씀
  live_agent.py --secrets  (설치할 때) 중계 서버에 넣을 열쇠를 표준 출력으로
  live_agent.py --test     중계 서버를 거쳐 삼성전자 시세 받아 보기

한국투자증권 앱 키는 중계 서버(Cloudflare 비밀값)가 요청과 함께 보내 주며, 이 맥에는 저장하지 않음
조회만 함. 주문·잔고 기능은 없음
"""
import getpass, hashlib, json, os, re, secrets, ssl, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import certifi, requests

HERE = Path(__file__).resolve().parent
LIVE = HERE / "app" / "live" / "web_live.json"        # 앱이 쓰는 중계 주소·열쇠
KEYS, TOKEN, AGENT = HERE / "kis_key.json", HERE / "kis_token.json", HERE / "agent_key.txt"
LOG = HERE / "실시간기록.txt"
KIS = os.environ.get("STOCK_KIS_URL", "https://openapi.koreainvestment.com:9443")
KST = timezone(timedelta(hours=9))
REUSE = 0.9                                            # 같은 종목 묶음은 이 시간(초) 동안 결과를 재사용


def say(msg):
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    print(line, flush=True)
    try:
        if LOG.exists() and LOG.stat().st_size > 500_000:
            LOG.write_text("\n".join(LOG.read_text(encoding="utf-8").splitlines()[-500:]) + "\n", encoding="utf-8")
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def save(path, text):
    tmp = path.with_suffix(".tmp")
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def load(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def num(v):
    try:
        x = float(str(v if v is not None else "").replace(",", "") or 0)
    except ValueError:
        return None
    return int(x) if x.is_integer() else x


class Kis:
    def __init__(self, key, secret):
        self.key, self.secret = key, secret
        self.s = requests.Session()
        self.s.verify = os.environ.get("STOCK_CA", certifi.where())
        self.lock, self.memo = threading.Lock(), ("", 0.0, None)
        self.mark = hashlib.sha256(key.encode()).hexdigest()[:12]
        self.block, self.why = 0.0, ""                 # 토큰 발급이 거절되면 잠시 다시 묻지 않음 (한투는 1분 1회 제한)

    def token(self, bad=None):
        t = load(TOKEN)
        if t.get("mark") == self.mark and t.get("token") != bad and t.get("exp", 0) - time.time() > 600:
            return t["token"]
        if time.time() < self.block:
            raise RuntimeError(self.why)
        try:
            r = self.s.post(KIS + "/oauth2/tokenP", json={"grant_type": "client_credentials", "appkey": self.key, "appsecret": self.secret}, timeout=10)
        except requests.RequestException as e:
            raise RuntimeError(f"한국투자증권 접속 실패 ({type(e).__name__})")
        try:
            j = r.json()
        except ValueError:
            j = {}
        if not j.get("access_token"):
            limit = j.get("error_code") == "EGW00133"
            self.why = f"접근 토큰 발급 거절 {r.status_code}: " + str(j.get("error_description") or j.get("msg1") or "내용 없음")[:120]
            self.block = time.time() + (65 if limit or r.status_code >= 500 else 600)
            raise RuntimeError(self.why)
        m = re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", str(j.get("access_token_token_expired") or ""))
        exp = datetime.fromisoformat(m[0]).replace(tzinfo=KST).timestamp() if m else time.time() + int(j.get("expires_in") or 86400)
        save(TOKEN, json.dumps({"token": j["access_token"], "exp": exp, "mark": self.mark}))
        self.block = time.time() + 65                  # 방금 받은 토큰이 거절돼도 1분 안에는 다시 받지 않음
        self.why = "접근 토큰이 거절되었습니다. 1분 뒤 다시 시도합니다"
        return j["access_token"]

    def ask(self, codes, bad=None):
        q = {}
        for i, c in enumerate(codes, 1):
            q[f"FID_COND_MRKT_DIV_CODE_{i}"], q[f"FID_INPUT_ISCD_{i}"] = "J", c
        t = self.token(bad)
        try:
            r = self.s.get(KIS + "/uapi/domestic-stock/v1/quotations/intstock-multprice", params=q, timeout=8, headers={
                "content-type": "application/json; charset=utf-8", "authorization": "Bearer " + t, "appkey": self.key,
                "appsecret": self.secret, "tr_id": "FHKST11300006", "custtype": "P"})
        except requests.RequestException as e:
            raise RuntimeError(f"한국투자증권 접속 실패 ({type(e).__name__})")
        try:
            j = r.json()
        except ValueError:
            j = {}
        if bad is None and (r.status_code == 401 or re.fullmatch(r"EGW0012\d", str(j.get("msg_cd", "")))):
            return self.ask(codes, bad=t)              # 토큰 문제면 새로 받아 한 번만 더
        if r.status_code != 200 or j.get("rt_cd") != "0":
            raise RuntimeError(f"시세 요청 거절 {r.status_code}: {j.get('msg_cd', '')} {str(j.get('msg1', '')).strip()}"[:200])
        return j.get("output") or []

    def prices(self, codes):
        with self.lock:
            key = ",".join(codes)
            if self.memo[0] == key and time.time() - self.memo[1] < REUSE:
                return self.memo[2]
            items = {}
            for o in self.ask(codes):
                code = o.get("inter_shrn_iscd")
                if not code:
                    continue
                neg = str(o.get("prdy_vrss_sign", "")) in ("4", "5")          # 1 상한 2 상승 3 보합 4 하한 5 하락
                sign = lambda v: None if v is None else (-abs(v) if neg else abs(v))
                items[code] = {"name": o.get("inter_kor_isnm") or "", "price": num(o.get("inter2_prpr")),
                               "diff": sign(num(o.get("inter2_prdy_vrss"))), "rate": sign(num(o.get("prdy_ctrt"))),
                               "open": num(o.get("inter2_oprc")), "high": num(o.get("inter2_hgpr")), "low": num(o.get("inter2_lwpr")),
                               "vol": num(o.get("acml_vol")), "prev": num(o.get("inter2_prdy_clpr")), "hour": o.get("hour_cls_code") or ""}
            out = {"at": int(time.time() * 1000), "items": items}
            self.memo = (key, time.time(), out)
            return out


def run():
    from websockets.exceptions import InvalidStatus
    from websockets.sync.client import connect
    k, live = load(KEYS), load(LIVE)
    if not live or not AGENT.exists():
        say("설정이 없습니다. 설치 명령을 다시 실행하세요")
        time.sleep(60)
        return 1
    pool_kis, make, last = {}, threading.Lock(), {"err": None, "conn": None}
    url = re.sub(r"^http", "ws", live["url"].rstrip("/")) + "/agent"
    ctx = ssl.create_default_context(cafile=certifi.where()) if url.startswith("wss") else None

    def kis_for(q):
        key, secret = (k or q).get("appkey"), (k or q).get("appsecret")
        if not key or not secret:
            raise RuntimeError("중계 서버에 한국투자증권 앱 키가 없습니다")
        with make:
            if (key, secret) not in pool_kis:
                pool_kis.clear()
                pool_kis[(key, secret)] = Kis(key, secret)
            return pool_kis[(key, secret)]

    def answer(ws, msg):
        try:
            q = json.loads(msg)
            codes = [c for c in q["codes"] if re.fullmatch(r"[0-9A-Z]{6}", c)][:30]
            out, err = kis_for(q).prices(codes), None
        except Exception as e:
            out, err = {"error": str(e) if isinstance(e, RuntimeError) else type(e).__name__}, str(e)
        if err != last["err"]:                          # 같은 오류를 1초마다 적지 않게
            say(f"시세 오류: {err}" if err else "시세 정상")
            last["err"] = err
        try:
            ws.send(json.dumps({"id": q["id"], **out}, ensure_ascii=False))
        except Exception:
            pass

    wait = 2
    with ThreadPoolExecutor(4) as pool:
        while True:
            t0 = time.time()
            try:
                with connect(url, ssl=ctx, additional_headers={"Authorization": "Bearer " + AGENT.read_text().strip()},
                             open_timeout=15, ping_interval=20, ping_timeout=20, max_size=100_000) as ws:
                    if last["conn"] is not True:
                        say("중계 서버에 연결됨")
                        last["conn"] = True
                    for msg in ws:
                        pool.submit(answer, ws, msg)
                why = "연결이 닫힘"
            except InvalidStatus as e:
                why = f"거절 {e.response.status_code}"
            except Exception as e:
                why = type(e).__name__
            wait = 2 if time.time() - t0 > 60 else min(wait * 2, 60)
            if last["conn"] is not False and (last["conn"] is None or time.time() - t0 < 60):
                say(f"중계 서버와 끊어짐 ({why}). 자동으로 다시 연결합니다")
                last["conn"] = False
            time.sleep(wait)


def setup():
    if not LIVE.exists():
        print("⚠ 중계 주소가 없습니다. 관심종목 설치를 먼저 하세요")
        return 1
    k = load(KEYS)
    for n in range(4):
        if not k:
            k = {"appkey": getpass.getpass("한국투자증권 앱 키 App Key (화면에 안 보임): ").strip(),
                 "appsecret": getpass.getpass("한국투자증권 시크릿 App Secret (화면에 안 보임): ").strip()}
        try:
            got = Kis(k["appkey"], k["appsecret"]).prices(["005930"])["items"].get("005930") or {}
            if not got.get("price"):
                raise RuntimeError("시세가 비어 있습니다")
            save(KEYS, json.dumps(k))
            print(f"앱 키 확인됨: 삼성전자 {got['price']:,}원. 키는 이 맥에만 저장했습니다.")
            return 0
        except RuntimeError as e:
            print("⚠", e)
            k = {}
            if "접속 실패" in str(e) or "1분" in str(e):
                print("  키 문제가 아닐 수 있습니다. 1~2분 뒤 같은 명령을 다시 실행하세요.")
                return 1
            print("  두 값을 다시 복사해 넣어 주세요.")
    return 1


def test():
    live = load(LIVE)
    for n in range(12):
        try:
            r = requests.get(live["url"].rstrip("/") + "/prices?codes=005930", timeout=25,
                             headers={"X-Relay-Token": live["token"], "Origin": "https://shield777.github.io"})
            j = r.json()
        except (requests.RequestException, ValueError) as e:
            r, j = None, {"error": type(e).__name__}
        it = (j.get("items") or {}).get("005930") or {}
        if it.get("price"):
            print(f"실시간 확인: 삼성전자 {it['price']:,}원 ({it['rate']}%), {datetime.now():%H:%M:%S}")
            return 0
        print(f"  {n + 1}번째 시도: {r.status_code if r is not None else '-'} {j.get('error')}")
        time.sleep(5)
    return 1


if __name__ == "__main__":
    a = (sys.argv[1:] or [""])[0]
    if a == "--secrets":
        if not AGENT.exists():
            save(AGENT, secrets.token_urlsafe(32))
        print(json.dumps({"RELAY_TOKEN": load(LIVE)["token"], "AGENT_TOKEN": AGENT.read_text().strip()}))
    elif a == "--url":
        print(load(LIVE)["url"].rstrip("/"))
    else:
        sys.exit({"--run": run, "--setup": setup, "--test": test}.get(a, lambda: print(__doc__))())
