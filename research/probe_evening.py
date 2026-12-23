import re, time, urllib.request
print("START")
for p in ("", "open/", "crypto/", "ovtlyr/"):
    h = urllib.request.urlopen(f"https://txcoproducts-lang.github.io/Swing-Screener-/{p}?v={int(time.time())}", timeout=30).read().decode()
    print(p or "stocks", len(h), re.findall(r'name="open-day" content="[0-9-]+"', h), re.findall(r"Data checked [^<]{0,60}", h)[:1])
print("END")
