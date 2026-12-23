import os, re, subprocess, sys, json

URL = os.environ["EMBED_URL"]
UA = "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36"

def fetch(u, ref, ua=UA):
    r = subprocess.run(["curl","-sL","--compressed","-A",ua,"-e",ref,"--max-time","60","-w","\n__HTTP__%{http_code}",u],capture_output=True,text=True)
    out = r.stdout
    m = re.search(r"__HTTP__(\d+)", out)
    code = m.group(1) if m else "?"
    body = re.sub(r"\n__HTTP__\d+", "", out)
    return code, body

def unpack(body, a):
    res = []
    for m in re.finditer(r"eval\(function\(p,a,c,k,e,[dr]\)\{.*?\}\('(.*?)',(\d+),(\d+),'(.*?)'\.split\('\|'\)", body, re.S):
        p, aa, c, k = m.group(1), int(m.group(2)), int(m.group(3)), m.group(4).split('|')
        def repl(mm):
            try:
                idx = int(mm.group(0), aa)
                if idx < len(k) and k[idx]:
                    return k[idx]
            except Exception:
                pass
            return mm.group(0)
        dec = re.sub(r"\b\w+\b", repl, p)
        res.append(dec)
    return res

def report(u, ref):
    code, body = fetch(u, ref)
    print("FETCH", u, "HTTP", code, "SIZE", len(body))
    t = re.search(r"<title>(.*?)</title>", body)
    print("TITLE", t.group(1)[:120] if t else "")
    print("SNIP", body[:400].replace("\n"," "))
    urls = sorted(set(re.findall(r"https?://[^\"'\\\s<>]+", body)))
    for x in urls:
        if any(k in x.lower() for k in ("m3u8", ".mp4", "playlist", "manifest", "hls")):
            print("URL", x[:500])
    for kw in ("m3u8", ".mp4", "eval(function", "sources", "jwplayer", "file:"):
        print("KW", kw, body.count(kw))
    for dec in unpack(body, 36)[:3]:
        print("UNPACKED_HEAD", dec[:600].replace("\n"," "))
        for x in sorted(set(re.findall(r"https?://[^\"'\\\s<>]+", dec))):
            if any(k in x.lower() for k in ("m3u8", ".mp4", "hls", "cdn")):
                print("UNPACKED_URL", x[:500])
    return body

ref = "https://e.qamardrama.cc/"
if "ok.ru" in URL:
    report(URL, "https://ok.ru/")
    mid = URL.split("/")[-1].split("?")[0]
    report(f"https://m.ok.ru/dk?cmd=videoPlayerMetadata&mid={mid}", "https://m.ok.ru/")
else:
    report(URL, ref)
