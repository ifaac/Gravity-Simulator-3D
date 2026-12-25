#!/usr/bin/env python3
"""Query Janus and Epimetheus from MULTI-SAT at the simulator's exact epoch."""
from html.parser import HTMLParser
from urllib.parse import urljoin, urlencode
from urllib.request import Request, urlopen
import re

FORM_URL = "https://www.sai.msu.ru/neb/nss/html/multisat/nssreq6e.htm"
EPOCH = "2026 12 24 14 24 55.000"
TARGETS = {"Janus": "6010", "Epimetheus": "6011"}

class Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts=[]
    def handle_data(self,data):
        t=" ".join(data.split())
        if t: self.parts.append(t)

with urlopen(Request(FORM_URL,headers={"User-Agent":"Gravity-Simulator-3D ephemeris research"}),timeout=30) as resp:
    page=resp.read().decode(resp.headers.get_content_charset() or "cp1251",errors="replace")
    action=urljoin(resp.geturl(),"../../cgi-bin/nss-eph3.cgi")

for name, satellite in TARGETS.items():
    fields=[
      ("langue","30"),
      ("observatory","500"),
      ("tscale","UTC"),
      ("satellite",satellite),
      ("relative","0"),
      ("nde","6"),
      ("epoch","J2000"),
      ("initform","1"),
      ("initmom",EPOCH),
      ("steptype","1"),
      ("timestep","1"),
      ("ntimes","1"),
      ("outputtype","25"),
      ("vangle","0"),
      ("plnvar","0"),
    ]
    req=Request(action,data=urlencode(fields).encode("ascii"),headers={
      "User-Agent":"Gravity-Simulator-3D ephemeris research",
      "Content-Type":"application/x-www-form-urlencoded",
      "Referer":FORM_URL,
    })
    with urlopen(req,timeout=60) as resp:
      raw=resp.read()
      charset=resp.headers.get_content_charset() or "cp1251"
      html=raw.decode(charset,errors="replace")
      print("\n=== "+name+" ===")
      print("HTTP",resp.status,"URL",resp.geturl(),"BYTES",len(raw),"CHARSET",charset)
    parser=Text();parser.feed(html)
    print("TEXT"," | ".join(parser.parts)[:12000])
    # Expose any machine-readable preformatted output or error text.
    for pattern in (r"<pre[^>]*>(.*?)</pre>",r"<textarea[^>]*>(.*?)</textarea>"):
      for match in re.findall(pattern,html,re.I|re.S):
        print("BLOCK",re.sub(r"\\s+"," ",re.sub(r"<[^>]+>"," ",match))[:6000])
