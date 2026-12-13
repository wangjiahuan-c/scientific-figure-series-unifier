#!/usr/bin/env python3
"""Audit actual SVG instances, source semantics, previews and case-specific deliverables."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import struct
import xml.etree.ElementTree as ET
import zlib

from unify_series import (element_text, get_effective_prop as prop, get_shape_bbox,
    is_background_rect, load_terms_rules, local_tag, norm_key, parse_number,
    parse_viewbox, point, world_box, world_matrix, parse_assets_map)


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def diagram(root):
    def walk(parent):
        for el in parent:
            if local_tag(el.tag) in {"defs","marker","symbol","clipPath","mask","pattern","style"}:
                continue
            if (el.get("data-layer") == "unified-assets" or el.get("data-role") in ("asset","icon")
                    or "icon" in el.get("class","").lower()):
                continue
            yield el
            yield from walk(el)
    return list(walk(root))


def visible(el, parents):
    while el is not None:
        if prop(el,"display") == "none" or prop(el,"visibility") in ("hidden","collapse"):
            return False
        if parse_number(prop(el,"opacity")) == 0:
            return False
        el = parents.get(el)
    return True


def normalized(text, rules):
    # Independent text oracle. No substitutions on inserted text.
    repl = dict(rules.get("replacements", []))
    keys = sorted(set(repl) | set(rules.get("protected_terms", [])), key=len, reverse=True)
    if not keys:
        return text
    pattern = "|".join((r"\b" if re.match("[a-zA-Z0-9]", k) else "") + re.escape(k)
                       + (r"\b" if re.search("[a-zA-Z0-9]$",k) else "") for k in keys)
    return re.sub(pattern, lambda m: repl.get(m[0],m[0]), text)


def structure(elements, root):
    _,_,w,h = parse_viewbox(root)
    keys = ("id","data-stage","x","y","width","height","cx","cy","r","x1","x2","y1","y2",
            "points","d","transform","marker-start","marker-mid","marker-end","stroke-dasharray")
    result = []
    for e in elements:
        tag = local_tag(e.tag)
        if is_background_rect(e,w,h) or tag not in ("g","line","polyline","path","polygon","circle","rect","ellipse"):
            continue
        vals = tuple(e.get(k) for k in keys)
        result.append((tag, vals, e.get("rx") if tag=="ellipse" else None, e.get("ry") if tag=="ellipse" else None))
    return result


def includes(box, x, y, margin=2):
    a,b,w,h = box
    return a-margin <= x <= a+w+margin and b-margin <= y <= b+h+margin


def fingerprint(root):
    # Color may change, intrinsic source geometry must not.
    return [(local_tag(n.tag), tuple(n.get(k) for k in
             "d points x y x1 y1 x2 y2 cx cy r rx ry width height transform".split()))
            for n in root.iter() if local_tag(n.tag) in ("path","polygon","polyline","rect","circle","ellipse","line")]


def check_figure(src, dst, cfg, amap, terms, errors, warnings):
    source = ET.parse(src).getroot()
    root = ET.parse(dst).getroot()
    def fail(msg):
        errors.append(dst.name + ": " + msg)
    raw, output = diagram(source), diagram(root)
    parents = {child:p for p in root.iter() for child in p}
    vb = parse_viewbox(root)
    if vb != parse_viewbox(source):
        fail("canvas dimensions/orientation changed")
    if structure(raw, source) != structure(output, root):
        fail("node/edge geometry, flow or marker changed")
    ids = {e.get("id"):e for e in root.iter() if e.get("id")}
    if len(ids) != sum(bool(e.get("id")) for e in root.iter()):
        fail("duplicate SVG id")
    for e in root.iter():
        for key,value in e.attrib.items():
            refs = re.findall(r"url\(#([^)]*)\)", value)
            if key.endswith("href") and value.startswith("#"):
                refs.append(value[1:])
            if any(r not in ids for r in refs):
                fail("broken reference "+value)
    fonts = set()
    nodes, labs, texts = {}, {}, []
    geom = cfg["geometry"]
    pal = cfg["palette"]
    typ = cfg["typography"]
    con = cfg["connectors"]
    def expect(el, key, val):
        # Repeated inline styles must agree with the presentation attribute.
        for actual in {prop(el,key),el.get(key)}:
            if isinstance(val,(float,int)):
                ok = parse_number(actual) is not None and abs(parse_number(actual)-val)<0.001
            else:
                ok = actual == val
            if not ok:
                fail(f"{local_tag(el.tag)} {key}: {actual!r} != {val!r}")
    for e in output:
        tag = local_tag(e.tag)
        if tag == "text":
            texts.append(e)
            fonts.add(prop(e,"font-family") or "")
            role = e.get("data-series-role","label")
            expect(e,"font-family",typ["font_family"])
            expect(e,"font-size",typ[role+"_size"])
            expect(e,"font-weight",typ.get(role+"_weight","400"))
            if not visible(e,parents):
                fail("invisible text "+element_text(e))
            if e.get("data-series-node"):
                labs.setdefault(e.get("data-series-node"),[]).append(e)
        elif e.get("data-series-role")=="connector" or tag in ("line","polyline"):
            expect(e, "stroke", con["stroke"])
            expect(e, "stroke-width", con["stroke_width"])
            if not visible(e,parents):
                fail("hidden edge")
        elif e.get("data-series-key"):
            key = e.get("data-series-key")
            style = cfg["stage_styles"][key]
            expect(e,"fill",style["fill"])
            expect(e,"stroke",style["stroke"])
            expect(e,"stroke-width",geom["stroke_width"])
            if tag=="rect":
                expect(e,"rx",geom["corner_radius"])
            if not visible(e,parents):
                fail("hidden node "+key)
            nodes[e.get("data-series-node")] = (e,world_box(world_matrix(e,parents),get_shape_bbox(e)))
        elif tag in ("rect","circle","ellipse") and not is_background_rect(e,*vb[2:]):
            fail("unbound diagram node")
    original = [e for e in raw if local_tag(e.tag)=="text"]
    if len(texts)!=len(original):
        fail("text count changed")
    for i,(a,b) in enumerate(zip(original,texts)):
        expected = normalized(element_text(a),terms)
        if expected != element_text(b):
            fail(f"text {i+1}: expected {expected!r}, got {element_text(b)!r}")
        if any(a.get(k)!=b.get(k) for k in ("id","y","transform")):
            fail("text anchor or identity changed")
        nid = b.get("data-series-node")
        if nid in nodes:
            owner,box = nodes[nid]
            expect(b,"fill",cfg["stage_styles"][owner.get("data-series-key")]["text_color"])
            x,y = point(world_matrix(b,parents),parse_number(b.get("x")) or 0,parse_number(b.get("y")) or 0)
            if not includes(box,x,y,8):
                warnings.append(f"{dst.name}: check offset label {expected}")
    # Match requirements by node, never by a lower bound on per-file totals.
    rules = amap.get("stage_mappings",[])
    expected, actual = Counter(), Counter()
    for nid,(n,box) in nodes.items():
        parent = parents[n]
        keys = {norm_key(s) for s in (n.get("id"),parent.get("id"),n.get("data-stage"),parent.get("data-stage"),
                                       n.get("data-series-key")) if s}
        if labs.get(nid):
            title = min(labs[nid],key=lambda e: parse_number(e.get("y")) or 0)
            keys.add(norm_key(element_text(title)))
            if title in texts and texts.index(title)<len(original):
                keys.add(norm_key(element_text(original[texts.index(title)])))
        for rule in sorted(rules,key=lambda m:not m.get("figures")):
            figs = {Path(f).stem.lower() for f in rule.get("figures",[]) if f not in ("all","*")}
            if figs and src.stem.lower() not in figs:
                continue
            if keys.intersection(norm_key(k) for k in rule.get("match_keys",[rule["stage"]])):
                expected[nid,rule["asset_id"]] += int(rule.get("count",1))
                break
    rectangles = []
    for use in root.iter():
        if local_tag(use.tag)!="use":
            continue
        group = parents[use]
        aid = group.get("data-asset-id")
        refs = {v for k,v in use.attrib.items() if k.endswith("href")}
        if not aid:
            if any(h.startswith("#asset-") for h in refs):
                fail("unbound asset instance")
            continue
        nid = group.get("data-series-node")
        rec = amap.get("assets",{}).get(aid)
        if not rec or refs!={"#"+rec["symbol_id"]} or rec["symbol_id"] not in ids:
            fail("wrong asset reference "+str(refs))
            continue
        symbol = ids[rec["symbol_id"]]
        if not visible(use,parents) or not visible(symbol,parents) or not fingerprint(symbol):
            fail("invisible/empty asset "+aid)
        if rec.get("sha256") and symbol.get("data-source-sha256") != rec["sha256"]:
            fail("source binding changed "+aid)
        icon = src.parent/rec.get("filename","")
        if icon.is_file():
            if hashlib.sha256(icon.read_bytes()).hexdigest()!=rec.get("sha256") or fingerprint(ET.parse(icon).getroot())!=fingerprint(symbol):
                fail("geometry differs from source "+aid)
        actual[nid,aid]+=1
        box = world_box(world_matrix(use,parents), tuple(map(float,symbol.get("data-viewbox").split())))
        x,y,w,h = box
        if min(w,h)<=0 or not includes(vb,x,y,0.05) or not includes(vb,x+w,y+h,0.05):
            fail("asset outside canvas "+aid)
        if nid in nodes:
            bx,by,bw,bh=nodes[nid][1]
            if not includes((bx,by-h-6,bw,bh+h+6),x+w/2,y+h/2):
                fail("asset misplaced "+aid)
        if any(min(x+w,a+c)-max(x,a)>0.5 and min(y+h,b+d)-max(y,b)>0.5 for a,b,c,d in rectangles):
            fail("overlapping assets")
        rectangles.append(box)
    if actual!=expected:
        fail(f"asset instances expected {dict(expected)}, got {dict(actual)}")
    counts=Counter()
    for (_,aid),n in actual.items():
        counts[aid]+=n
    if amap and dict(counts)!=amap.get("figure_instances",{}).get(dst.name,{}):
        fail("figure_instances does not describe rendered SVG")
    return {"file":dst.name, "node_count":len(nodes), "text_count":len(texts),
            "fonts":sorted(fonts), "viewBox":vb, "asset_counts":dict(counts)}


def check_png(p, box):
    data = p.read_bytes()
    if data[:8]!=b"\x89PNG\r\n\x1a\n" or data[12:16]!=b"IHDR":
        raise ValueError("invalid PNG")
    w,h=struct.unpack(">II",data[16:24])
    if min(w,h)<1 or abs(w*box[3]-h*box[2])>max(box[2:]):
        raise ValueError("preview aspect mismatch")
    pos=8
    comp=bytearray()
    while pos<len(data):
        length=struct.unpack_from(">I",data,pos)[0]
        body=data[pos+4:pos+8+length]
        crc=struct.unpack_from(">I",data,pos+8+length)[0]
        if zlib.crc32(body)!=crc:
            raise ValueError("bad PNG CRC")
        if body[:4]==b"IDAT":
            comp.extend(body[4:])
        pos+=12+length
        if body[:4]==b"IEND":
            break
    if not data.endswith(b"IEND\xaeB\x60\x82") or not zlib.decompress(comp):
        raise ValueError("incomplete PNG")
    try:
        from PIL import Image
    except ImportError:
        return "CRC+zlib"
    import io
    with Image.open(io.BytesIO(data)) as image:
        image.load()
        if all(lo==hi for lo,hi in image.convert("RGB").getextrema()):
            raise ValueError("empty preview")
    return "decoded"


def validate_contract(case, result, folder, errors):
    if case.get("case_id",result.get("case_id")) != result.get("case_id") or not result.get("case_id"):
        errors.append("case_id missing or incorrect")
    contract = case.get("output_contract") or {}
    if not isinstance(contract,dict):
        errors.append("Read nonstandard output_contract and check it manually")
        return
    def check_file(path):
        p = (folder/path).resolve()
        if not p.is_relative_to(folder.resolve()) or not p.is_file() or p.stat().st_size==0:
            errors.append(f"missing, empty or external output: {path}")
    for item in contract.get("required_files",contract.get("files",[])):
        path = item.get("path",item.get("filename")) if isinstance(item,dict) else item
        if isinstance(path,str):
            check_file(path)
    def walk(obj, spec, loc):
        if not isinstance(spec,dict):
            spec={}
        types={"string":str,"array":list,"object":dict,"integer":int,"number":(float,int),"boolean":bool}
        kind=spec.get("type")
        if isinstance(kind,str) and kind in types and not isinstance(obj,types[kind]):
            errors.append(f"{loc}: expected {kind}")
        if isinstance(obj,dict):
            fields=spec.get("required_fields",spec.get("required",[]))
            for f in fields if isinstance(fields,(dict,list)) else []:
                k = f.get("name") if isinstance(f,dict) else f
                if k and (k not in obj or obj[k] is None or obj[k]==""):
                    errors.append(f"{loc}: missing {k}")
            props=spec.get("properties",{})
            for key,val in obj.items():
                if key in ("source_file","source_path","input","source_input"):
                    continue
                if spec.get("additionalProperties") is False and key not in props:
                    errors.append(f"{loc}: unexpected {key}")
                walk(val,props.get(key,{}),loc+"."+key)
        elif isinstance(obj,list):
            if len(obj)<spec.get("minItems",0):
                errors.append(loc+": missing array items")
            for val in obj:
                walk(val,spec.get("items",{}),loc+"[]")
        elif isinstance(obj,str) and re.fullmatch(r"[^\n\r]+\.(svg|png|json|ya?ml|csv)",obj,re.I):
            check_file(obj)
    walk(result,contract.get("result_schema",contract),"result")


def main():
    ap=argparse.ArgumentParser()
    for name in ("input-svgs","output-svgs"):
        ap.add_argument("--"+name, nargs="+",type=Path, required=True)
    for name in ("style-config","asset-map","terms","png-dir","case-json","result-json","report-out","source-map"):
        ap.add_argument("--"+name,type=Path,required=name=="style-config")
    ap.add_argument("--output-dir",type=Path,default=Path("/app/output"))
    ap.add_argument("--require-png",action="store_true")
    ap.add_argument("--png-files", type=Path,nargs="+")
    a=ap.parse_args()
    cfg=read(a.style_config)
    amap=read(a.asset_map) if a.asset_map else {}
    rules=load_terms_rules(a.terms) if a.terms else cfg.get("terms",{})
    errors,warnings,figs=[],[],[]
    pngs={}
    if a.source_map:
        original_map=parse_assets_map(read(a.source_map),[a.source_map.parent],cfg["case_id"])
        if original_map["stage_mappings"]!=amap.get("stage_mappings"):
            errors.append("bindings differ from supplied asset map")
    if len(a.input_svgs)!=len(a.output_svgs) or len(set(a.output_svgs))!=len(a.output_svgs):
        errors.append("each input requires a distinct output")
    for i,(src,dst) in enumerate(zip(a.input_svgs,a.output_svgs)):
        try:
            fig=check_figure(src,dst,cfg,amap,rules,errors,warnings)
            figs.append(fig)
            if a.require_png:
                p = a.png_files[i] if a.png_files else (a.png_dir or dst.parent)/(dst.stem+".png")
                pngs[p.name]=check_png(p,fig["viewBox"])
        except Exception as exc:
            errors.append(f"{dst.name}: {type(exc).__name__}: {exc}")
    if a.result_json:
        try:
            validate_contract(read(a.case_json) if a.case_json else {},read(a.result_json),a.output_dir,errors)
        except Exception as exc:
            errors.append(f"result.json: {exc}")
    report={"passed":not errors,"errors":errors,"error_count":len(errors),"warnings":warnings,
            "warning_count":len(warnings),"figures":figs,"png_checks":pngs,
            "series_summary":{"figures_checked":len(figs),"fonts_found":sorted({v for f in figs for v in f["fonts"]})}}
    data=json.dumps(report,ensure_ascii=False,indent=2)
    if a.report_out:
        a.report_out.write_text(data+"\n",encoding="utf-8")
    print(data)
    return int(bool(errors))


if __name__=="__main__":
    raise SystemExit(main())
