#!/usr/bin/env python3
"""Run the vector workflow, retaining diagnostics outside the requested outputs."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

from verify_series import read, validate_contract

HERE = Path(__file__).resolve().parent


def save(path, value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2)+"\n",encoding="utf8")


def run(script, *args):
    p = subprocess.run([sys.executable,"-B",str(HERE/script),*map(str,args)],
                       capture_output=True,text=True,encoding="utf8")
    if p.returncode:
        raise ValueError((p.stderr or p.stdout)[:3200])
    return json.loads(p.stdout)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input-dir",type=Path,default=Path("/input"))
    ap.add_argument("--output-dir",type=Path,default=Path("/app/output"))
    ap.add_argument("--work-dir",type=Path,default=Path("/app/work"))
    ap.add_argument("--plan",type=Path,help="Case-specific paths and field names, see README")
    ap.add_argument("--reuse-config",type=Path)
    ap.add_argument("--assets-map",type=Path)
    ap.add_argument("--assets-dir",type=Path)
    ap.add_argument("--style",type=Path)
    ap.add_argument("--terms",type=Path)
    ap.add_argument("--replace-existing-icons",action="store_true")
    ap.add_argument("--check-only",action="store_true")
    a=ap.parse_args()
    src,out,work=[p.resolve() for p in (a.input_dir,a.output_dir,a.work_dir)]
    if out==work or out.is_relative_to(src) or work.is_relative_to(src):
        raise ValueError("Use separate input, work and output directories")
    work.mkdir(parents=True,exist_ok=True)
    plan=read(a.plan) if a.plan else {}
    case=read(src/"case.json")
    cid=case["case_id"]
    contract=case.get("output_contract") or {}
    inventory=work/"inventory.json"
    run("inspect_case.py","--input-dir",src,"--output-dir",out,"--work-dir",work,"--out",inventory)
    inv=read(inventory)
    inputs=[src/p for p in plan["inputs"]] if plan.get("inputs") else [Path(s["path"]) for s in inv["series_svgs"]]
    if not inputs or len({p.stem for p in inputs})!=len(inputs):
        raise ValueError("Check inventory.json. Provide unique series inputs in --plan, or use the image model workflow.")
    def one(seq):
        if len(seq)>1:
            raise ValueError(f"Choose the intended input explicitly: {seq}")
        return Path(seq[0]) if seq else None
    style=a.style or (None if a.reuse_config else one(inv["style_files"]))
    assets=a.assets_map or one(inv["asset_map_files"])
    terms=a.terms or one([t["path"] for t in inv["terms_files"]])
    if not isinstance(contract,dict):
        raise ValueError("Inspect nonstandard contract. Use individual scripts and map result manually.")
    required=contract.get("required_files",contract.get("files",[]))
    paths=[r.get("path",r.get("filename")) if isinstance(r,dict) else r for r in required]
    paths=[s for s in paths if isinstance(s,str)]
    def dest(name):
        p=(out/name).resolve()
        if not p.is_relative_to(out) or p==out:
            raise ValueError(f"Expected path under output: {name}")
        return p
    def pick(key, suffix, default):
        names=plan.get(key,[s for s in paths if s.lower().endswith(suffix)] or default)
        if names and len(names)!=len(inputs):
            raise ValueError(f"Specify one {key} name per input in --plan")
        if key not in plan and names:
            by_stem={Path(x).stem.lower():x for x in names}
            if len(by_stem)==len(inputs) and all(p.stem.lower() in by_stem for p in inputs):
                names=[by_stem[p.stem.lower()] for p in inputs]
        return [dest(x) for x in names]
    svg=pick("svg",".svg",[s.name for s in inputs])
    png=pick("png",".png",[str(p.relative_to(out).with_suffix(".png")) for p in svg])
    if not svg:
        raise ValueError("Editable SVGs are required for this workflow")
    def config_path(key,patterns,default):
        names=[p for p in paths if p.endswith(".json") and any(t in Path(p).stem.lower() for t in patterns)]
        return dest(plan.get(key, names[0] if names else default))
    sc=config_path("style",["style","theme"],"style_config.json")
    am=config_path("mapping",["asset","mapping","icon"],"asset_map.json")
    rp=out/"result.json"
    targets=svg+png+[sc,am,rp]
    if len(set(targets))!=len(targets):
        raise ValueError("Deliverable paths collide")
    stage=work/"candidate"
    stage.mkdir(exist_ok=True)
    candidate=[stage/p.name for p in inputs]
    opt=[]
    for flag,p in [("--reuse-config",a.reuse_config),("--style",style),("--assets-map",assets),
                   ("--assets-dir",a.assets_dir),("--terms",terms)]:
        if p:
            if not p.exists():
                raise ValueError(f"Missing {flag} {p}")
            opt.extend([flag,p])
    if a.replace_existing_icons:
        opt.append("--replace-existing-icons")
    if not a.check_only:
        info=run("unify_series.py","--case-id",cid,"--series",*inputs,"--out-dir",stage,
                 "--report-out",work/"changes.json",*opt)
        if info["warnings"]:
            raise ValueError(info["warnings"])
        config=read(stage/"style_config.json")
        amap=read(stage/"asset_map.json")
        # A mapped stage must resolve somewhere in the series. Reused maps may
        # legitimately contain bindings for stages absent from an added panel.
        placed={row["stage"] for fig in info["figures"] for row in fig["placements"]}
        if assets and not a.reuse_config:
            missing=[m["stage"] for m in amap["stage_mappings"] if m["count"] and m["stage"] not in placed]
            if missing:
                raise ValueError(f"Missing mapped stages: {missing}. Check input labels and match_keys.")
        for section in ("placements","figure_instances"):
            old=amap.get(section,{})
            amap[section]={**{k:v for k,v in old.items() if k not in [p.name for p in inputs]},
                           **{d.name:old.get(s.name,[]) for s,d in zip(inputs,svg)}}
        for d in targets:
            d.parent.mkdir(parents=True,exist_ok=True)
        for s,d in zip(candidate,svg):
            shutil.copyfile(s,d)
        save(sc,config)
        save(am,amap)
    backends=[]
    if png:
        rendered=run("render_previews.py","--svgs",*svg,"--out-dir",work/"previews","--style-config",sc,
                     "--scale",plan.get("scale",2),"--report-out",work/"render.json")
        for item,path in zip(rendered["rendered"],png):
            shutil.copyfile(item["png"],path)
            backends.append(item["backend"])
        issues=[x for r in rendered["rendered"] for x in r.get("layout_issues",[])]
        if issues:
            raise ValueError(f"Inspect output and repair layout, then --check-only: {issues}")
    qa=["--input-svgs",*inputs,"--output-svgs",*svg,"--style-config",sc,"--asset-map",am,
        "--case-json",src/"case.json","--output-dir",out,"--report-out",work/"verify.json"]
    if png:
        qa.extend(["--require-png","--png-files",*png])
    if terms:
        qa.extend(["--terms",terms])
    if assets and not a.reuse_config:
        qa.extend(["--source-map",assets])
    if not a.check_only:
        report=run("verify_series.py",*qa)
        def ref(p):
            return (p if plan.get("absolute") else p.relative_to(out)).as_posix()
        rows=[{"svg":ref(s),**({"png":ref(png[i])} if png else {})} for i,s in enumerate(svg)]
        available={"case_id":cid,"svg_files":list(map(ref,svg)),"png_files":list(map(ref,png)),
                   "style_config":ref(sc),"asset_mapping":ref(am),"figures":rows,
                   "renderer_backend":",".join(sorted(set(backends))),"status":"completed"}
        aliases={"style_config_path":"style_config","style_file":"style_config","asset_map":"asset_mapping",
                 "asset_map_path":"asset_mapping","asset_stage_map":"asset_mapping","preview_files":"png_files",
                 "unified_svgs":"svg_files","unified_figures":"figures","previews":"png_files"}
        spec=contract.get("result_schema",contract)
        req=spec.get("required_fields",spec.get("required",[]))
        fields={k.get("name") if isinstance(k,dict) else k for k in req}
        fields.update(plan.get("fields",{}))
        if spec.get("additionalProperties") is not False:
            fields.update(["svg_files","style_config","asset_mapping"])
            if png:
                fields.update(["png_files","renderer_backend"])
        result={"case_id":cid}
        for k in sorted(fields-{"case_id",None}):
            source=plan.get("fields",{}).get(k,aliases.get(k,k))
            if source in available:
                result[k]=available[source]
        result.update(plan.get("extra",{}))
        save(work/"result.draft.json",result)
        errors=[]
        def is_result_entry(item):
            p=item.get("path",item.get("filename")) if isinstance(item,dict) else item
            return isinstance(p,str) and (out/p).resolve()==rp
        pre_contract={**contract}
        for key in ("required_files","files"):
            if isinstance(pre_contract.get(key),list):
                pre_contract[key]=[item for item in pre_contract[key] if not is_result_entry(item)]
        validate_contract({**case,"output_contract":pre_contract},result,out,errors)
        if errors:
            raise ValueError(f"Complete result.draft.json according to output_contract, then save as {rp} and --check-only: {errors}")
        save(rp,result)
    report=run("verify_series.py",*qa,"--result-json",rp)
    print(json.dumps({"case_id":cid,"files":[str(p) for p in targets],"renderers":backends,
                      "warnings":report["warnings"],"verified":report["passed"]},ensure_ascii=False,indent=2))


if __name__=="__main__":
    try:
        main()
    except (OSError,ValueError,KeyError) as error:
        sys.exit(str(error))
