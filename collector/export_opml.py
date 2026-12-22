#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 config/sources.json 同源生成 config/opml.xml，避免两份手工维护。"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
cfg = json.loads((ROOT / "config" / "sources.json").read_text(encoding="utf-8"))

rss = ET.Element("rss", version="2.0")
channel = ET.SubElement(rss, "channel")
ET.SubElement(channel, "title").text = "朝拾 · Dawn Gleanings · 源清单"
ET.SubElement(channel, "description").text = "由 config/sources.json 同源生成，请勿手工编辑"
ET.SubElement(channel, "lastBuildDate").text = datetime.now().strftime("%a, %d %b %Y %H:%M:%S +0800")

opml = ET.Element("opml", version="2.0")
head = ET.SubElement(opml, "head")
ET.SubElement(head, "title").text = "朝拾 · Dawn Gleanings · 源清单"
ET.SubElement(head, "dateCreated").text = datetime.now().strftime("%Y-%m-%d")
ET.SubElement(head, "ownerName").text = "zhaoshi"
body = ET.SubElement(opml, "body")

for group in cfg["groups"]:
    column = group["column"]
    if column not in ("D1", "D2", "D3", "D4", "D5"):
        continue
    label = f"{column} · {group.get('group') or group.get('role') or ''}"
    outer = ET.SubElement(body, "outline", text=label.strip())
    for src in group["sources"]:
        if isinstance(src, str):
            ET.SubElement(outer, "outline", text=src, type="html", role=group.get("role", ""), tier="fragile")
            continue
        ET.SubElement(outer, "outline", {
            "text": src["display_name"],
            "type": src["type"],
            "xmlUrl": src["url"],
            "role": src["role"],
            "independence_group": src["independence_group"],
            "tier": src["tier"],
        })

ET.indent(opml, space="  ")
tree = ET.ElementTree(opml)
tree.write(ROOT / "config" / "opml.xml", encoding="utf-8", xml_declaration=True)
print("written config/opml.xml from config/sources.json")
