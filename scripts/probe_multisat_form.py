#!/usr/bin/env python3
"""Compactly inspect the public MULTI-SAT form controls."""
from html.parser import HTMLParser
from urllib.request import Request, urlopen
import json

URL = "https://www.sai.msu.ru/neb/nss/html/multisat/nsso-c6e.htm"

class P(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms=[]; self.form=None; self.select=None; self.option=None; self.textarea=None
    def handle_starttag(self, tag, attrs):
        a=dict(attrs); t=tag.lower()
        if t=="form":
            self.form={"attrs":a,"inputs":[],"selects":[],"textareas":[]}
            self.forms.append(self.form)
        elif self.form is not None and t=="input":
            self.form["inputs"].append(a)
        elif self.form is not None and t=="select":
            self.select={"attrs":a,"options":[]}; self.form["selects"].append(self.select)
        elif self.form is not None and t=="option" and self.select is not None:
            self.option={"attrs":a,"label":""}; self.select["options"].append(self.option)
        elif self.form is not None and t=="textarea":
            self.textarea={"attrs":a,"text":""}; self.form["textareas"].append(self.textarea)
    def handle_data(self,data):
        if self.option is not None: self.option["label"]+=data
        if self.textarea is not None: self.textarea["text"]+=data
    def handle_endtag(self,tag):
        t=tag.lower()
        if t=="option": self.option=None
        elif t=="select": self.select=None
        elif t=="textarea": self.textarea=None
        elif t=="form": self.form=None

req=Request(URL,headers={"User-Agent":"Gravity-Simulator-3D ephemeris research"})
with urlopen(req,timeout=30) as resp:
    html=resp.read().decode(resp.headers.get_content_charset() or "cp1251",errors="replace")
p=P();p.feed(html)
for f in p.forms:
    compact={
      "form":f["attrs"],
      "inputs":f["inputs"],
      "selects":[{"name":s["attrs"].get("name"),"options":[{"value":o["attrs"].get("value"),"label":" ".join(o["label"].split())} for o in s["options"]]} for s in f["selects"]],
      "textareas":[{"attrs":t["attrs"],"text":t["text"]} for t in f["textareas"]],
    }
    print(json.dumps(compact,ensure_ascii=False))
