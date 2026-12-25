"""SEC EDGAR 只读抓取:限速、断点续传、公司编号(CIK)。

SEC 要求请求头写明联系方式:从环境变量 / backend/.env 的 SEC_USER_AGENT 读,没设就报错,不打印内容。
"""
from __future__ import annotations

import gzip
import json
import os
import threading
import time
from pathlib import Path
from typing import Optional

FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{:010d}.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{:010d}.json"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
BROWSE_URL = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={}&type=10-K&count=1&output=atom"
# 已退市、或代码被别家复用的公司 → SEC 编号。2026-12-25 用 SEC 季度申报总表(2016/2019/2022/2024 一季度)按公司名逐只对出来的。
CIK_BY_INSTRUMENT: dict[str, int] = {
    "AABA": 1011006, "ABMD": 815094, "ADT": 1546640, "AES": 874761, "AET": 1122304, "AGN": 1578845,
    "ALXN": 899866, "ANDV": 50104, "ANSS": 1013462, "APC": 773910, "ARG": 804212, "ATVI": 718877,
    "AVB": 915912, "BBBY": 886158, "BCR": 9892, "BRCM": 1054374, "BXLT": 1620546, "CA": 356028,
    "CAM": 941548, "CCE": 1491675, "CELG": 816284, "CERN": 804753, "CHK": 895126, "CMA": 28412,
    "COL": 1137411, "CPGX": 1629995, "CSRA": 1646383, "CTLT": 1596783, "CTRA": 858470, "CTXS": 877890,
    "CVC": 1053112, "CXO": 1358071, "DAY": 1725057, "DD@EIDP": 30554, "DFS": 1393612, "DISCK": 1437107,
    "DISH": 1001082, "DNB": 1115222, "DO": 949039, "DRE": 783280, "EA": 712515, "EMC": 790070,
    "ENDP": 1593034, "EQR": 906107, "ESRX": 1532063, "ESV": 314808, "ETFC": 1015780, "EVHC": 1578318,
    "FL": 850209, "FLIR": 354908, "FOX@21CF": 1308161, "FOXA@21CF": 1308161, "FTR": 20520, "GAS": 1004155, "GGP": 1496048,
    "GMCR": 909954, "HAR": 800459, "HBI": 1359841, "HES": 4447, "HOLX": 859737, "HOT": 316206,
    "INFO": 1598014, "IPG": 51644, "JNPR": 1043604, "JWN": 72333, "K": 55067, "KSU": 54480,
    "KVUE": 1944048, "LEG": 58492, "LLL": 1039101, "LLTC": 791907, "LM": 704051, "LVLT": 794323,
    "MJN": 1452575, "MNK": 1567892, "MON": 1110783, "MRO": 101778, "MXIM": 743316, "MYL": 1623613,
    "NBL": 72207, "NFX": 912750, "NLSN": 1492633, "PBCT": 1378946, "PCL": 849213, "PCP": 79958,
    "PDCO": 891024, "POM": 1135971, "PX": 884905, "PXD": 1038357, "QRVO": 1604778, "RAI": 1275283,
    "RHT": 1087423, "RTN": 1047122, "SATS": 1415404, "SCG": 754737, "SE": 1373835, "SEE": 1012100,
    "SIVB": 719739, "SNDK@2016": 1000180, "SNI": 1430602, "SPLS": 791519, "SRCL": 861878, "STI": 750556,
    "STJ": 203077, "SWN": 7332, "TE": 350563, "TECH": 842023, "TGNA": 39899, "TIF": 98246,
    "TNL": 1361658, "TSS": 721683, "TWC": 1377013, "TWTR": 1418091, "TWX": 1105705, "VAR": 203527,
    "VIAB": 1339947, "WBA": 1618921, "WBD": 1437107, "WCG": 1279363, "WFM": 865436, "WRK": 1732845,
    "XEC": 1168054, "XL": 875159, "XLNX": 743988,
}
# 换过申报主体(成立新控股公司、合并)的:前身的编号,两段财报要接起来
PREDECESSORS: dict[str, list[int]] = {
    "DIS": [1001039], "CI": [701221], "GOOGL": [1288776], "GOOG": [1288776], "BLK": [1364742], "XRX": [108772], "APA": [6769],
    "BKR": [808362], "FTI": [1135152], "AVGO": [1441634, 1649338], "STE": [1624899], "WRK": [1636023], "LLL": [1056239],
    "XOM": [34088], "SYY": [96021], "NAVI": [1593538], "BG": [1144519], "DD": [29915], "SKYD": [813828],
}
NOT_IN_SEC = {"FRC", "SBNY"}      # 银行本体直接上市,向 FDIC 申报
PER_SECOND = 5.0           # SEC 上限每秒 10 次,留一半


def user_agent(env_file: Optional[Path] = None) -> str:
    ua = os.getenv("SEC_USER_AGENT") or ""
    if not ua and env_file and Path(env_file).exists():
        from dotenv import dotenv_values
        ua = dotenv_values(env_file).get("SEC_USER_AGENT") or ""
    ua = ua.strip()
    if "@" not in ua:
        raise RuntimeError("没有设置 SEC_USER_AGENT(要带联系邮箱),请在 backend/.env 里填好再跑")
    return ua


class Client:
    """多线程共用一个限速器。get 返回解压后的 bytes;404 返回 None;其他错误重试后抛出。
    到 SEC 的连接时快时慢(同样大小有的 3 秒、有的卡住),所以单次超过 deadline 秒就断开,换新连接重来。"""

    def __init__(self, ua: str, per_second: float = PER_SECOND, deadline: float = 12.0, fetch=None, sleep=time.sleep):
        self._ua, self._gap, self._deadline, self._sleep = ua, 1.0 / per_second, deadline, sleep
        self._fetch = fetch or self._http
        self._lock, self._next = threading.Lock(), 0.0

    def _wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            at = max(now, self._next)
            self._next = at + self._gap
        if at > now:
            self._sleep(at - now)

    def _http(self, url: str) -> tuple[int, bytes]:
        import requests

        t = time.monotonic()
        with requests.get(url, headers={"User-Agent": self._ua, "Accept-Encoding": "gzip"}, timeout=(6, 6), stream=True) as r:
            if r.status_code != 200:
                return r.status_code, b""
            b = bytearray()
            for c in r.iter_content(1 << 16):            # 已按 Content-Encoding 解压
                b += c
                if time.monotonic() - t > self._deadline:
                    raise TimeoutError("太慢")
            return 200, bytes(b)

    def get(self, url: str, tries: int = 8) -> Optional[bytes]:
        err = None
        for i in range(tries):
            self._wait()
            try:
                code, body = self._fetch(url)
            except Exception as e:  # 网络错误:只留类型,不带请求头内容
                err = type(e).__name__
                continue
            if code == 200:
                return body
            if code == 404:
                return None
            err = f"HTTP {code}"
            if code == 403:
                break                                    # 被拒绝就别再敲
            self._sleep(2.0 * (i + 1))
        raise RuntimeError(f"{url} 失败:{err}")


def cik_map(instruments, tickers_json: bytes) -> dict[str, list[int]]:
    """instrument → [现在的编号, 前身…]。手工表优先;其余按 SEC 当前代码表。带 @ 的历史公司只认手工表。"""
    cur: dict[str, int] = {}
    for v in json.loads(tickers_json).values():
        cur.setdefault(v["ticker"].upper(), int(v["cik_str"]))
    out = {}
    for i in instruments:
        c = CIK_BY_INSTRUMENT.get(i) or (None if "@" in i or i in NOT_IN_SEC else cur.get(i.replace(".", "-")))
        if c:
            out[i] = [c] + PREDECESSORS.get(i, [])
    return out


def save_gz(path: Path, raw: bytes) -> None:
    """先校验能解析再原子写入,断了不会留下半个文件。"""
    json.loads(raw)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(gzip.compress(raw, 6))
    os.replace(tmp, path)


def read_gz(path: Path) -> dict:
    return json.loads(gzip.decompress(Path(path).read_bytes()))
